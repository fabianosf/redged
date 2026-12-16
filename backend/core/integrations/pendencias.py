"""Calculo de pendencias documentais do DP (faltantes / vencidos / a vencer)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.db.models import Prefetch

from core.models import DepartmentDocument, DocumentType, SubjectFolder

# Janela padrao para "vencendo" (dias).
DEFAULT_VENCENDO_DIAS = 30


def _required_types(department_id: int) -> list[DocumentType]:
    tipos = list(
        DocumentType.objects.filter(
            department_id=department_id, ativo=True, obrigatorio=True
        ).order_by("ordem", "nome")
    )
    if tipos:
        return tipos
    return list(
        DocumentType.objects.filter(department_id=department_id, ativo=True).order_by(
            "ordem", "nome"
        )
    )


def build_pendencias(
    department_id: int,
    *,
    hoje: date | None = None,
    vencendo_dias: int = DEFAULT_VENCENDO_DIAS,
    empresa: str = "",
    tipo_ids: set[int] | None = None,
    gravidades: set[str] | None = None,
) -> dict[str, Any]:
    """Retorna lista de pendencias + contadores.

    gravidade:
      - critico: validade ja passou
      - vencendo: validade nos proximos N dias
      - incompleto: tipo obrigatorio sem documento no prontuario
    """
    hoje = hoje or date.today()
    limite_vencendo = hoje + timedelta(days=max(1, vencendo_dias))
    required = _required_types(department_id)
    required_ids = {t.id for t in required}
    if tipo_ids:
        required = [t for t in required if t.id in tipo_ids]
        required_ids = {t.id for t in required}

    folders_qs = (
        SubjectFolder.objects.filter(department_id=department_id, ativo=True)
        .exclude(situacao=SubjectFolder.Situacao.DESLIGADO)
        .prefetch_related(
            Prefetch(
                "documents",
                queryset=DepartmentDocument.objects.select_related(
                    "document_type", "lote"
                ).order_by("-id"),
            )
        )
        .order_by("nome")
    )
    if empresa.strip():
        folders_qs = folders_qs.filter(empresa__iexact=empresa.strip())

    items: list[dict[str, Any]] = []
    for folder in folders_qs:
        docs = list(folder.documents.all())
        # Ultimo doc por tipo (mais recente).
        by_type: dict[int, DepartmentDocument] = {}
        for doc in docs:
            if not doc.document_type_id:
                continue
            if doc.document_type_id not in by_type:
                by_type[doc.document_type_id] = doc

        for doc_type in required:
            doc = by_type.get(doc_type.id)
            if doc is None:
                row = {
                    "id": f"missing-{folder.id}-{doc_type.id}",
                    "gravidade": "incompleto",
                    "data_limite": None,
                    "data_emissao": None,
                    "colaborador_id": folder.id,
                    "colaborador_nome": folder.nome,
                    "matricula": folder.codigo_externo or "",
                    "empresa": folder.empresa or "",
                    "document_type_id": doc_type.id,
                    "document_type_nome": doc_type.nome,
                    "document_type_codigo": doc_type.codigo,
                    "department_document_id": None,
                    "lote_id": None,
                    "acao_sugerida": "novo_arquivo",
                    "acao_label": "Novo Arquivo",
                }
                items.append(row)
                continue

            validade = getattr(doc, "data_validade", None)
            emissao = getattr(doc, "data_emissao", None)
            if validade is None:
                # Sem validade cadastrada: nao gera critico/vencendo.
                continue
            if validade < hoje:
                gravidade = "critico"
                acao = "atualizar_validade"
                label = "Atualizar Validade"
            elif validade <= limite_vencendo:
                gravidade = "vencendo"
                acao = "atualizar_validade"
                label = "Atualizar Validade"
            else:
                continue
            items.append(
                {
                    "id": f"validade-{doc.id}",
                    "gravidade": gravidade,
                    "data_limite": validade.isoformat(),
                    "data_emissao": emissao.isoformat() if emissao else None,
                    "colaborador_id": folder.id,
                    "colaborador_nome": folder.nome,
                    "matricula": folder.codigo_externo or "",
                    "empresa": folder.empresa or "",
                    "document_type_id": doc_type.id,
                    "document_type_nome": doc_type.nome,
                    "document_type_codigo": doc_type.codigo,
                    "department_document_id": doc.id,
                    "lote_id": doc.lote_id,
                    "acao_sugerida": acao,
                    "acao_label": label,
                }
            )

        # Docs com tipo fora do checklist mas com validade critica (ex. ASO cadastrado).
        for tipo_id, doc in by_type.items():
            if tipo_id in required_ids:
                continue
            if tipo_ids and tipo_id not in tipo_ids:
                continue
            validade = getattr(doc, "data_validade", None)
            if validade is None:
                continue
            emissao = getattr(doc, "data_emissao", None)
            tipo = doc.document_type
            if validade < hoje:
                gravidade = "critico"
            elif validade <= limite_vencendo:
                gravidade = "vencendo"
            else:
                continue
            items.append(
                {
                    "id": f"validade-{doc.id}",
                    "gravidade": gravidade,
                    "data_limite": validade.isoformat(),
                    "data_emissao": emissao.isoformat() if emissao else None,
                    "colaborador_id": folder.id,
                    "colaborador_nome": folder.nome,
                    "matricula": folder.codigo_externo or "",
                    "empresa": folder.empresa or "",
                    "document_type_id": tipo.id if tipo else None,
                    "document_type_nome": tipo.nome if tipo else "Documento",
                    "document_type_codigo": tipo.codigo if tipo else "",
                    "department_document_id": doc.id,
                    "lote_id": doc.lote_id,
                    "acao_sugerida": "atualizar_validade",
                    "acao_label": "Atualizar Validade",
                }
            )

    # Ordena: critico, vencendo, incompleto; depois data; depois nome.
    order = {"critico": 0, "vencendo": 1, "incompleto": 2}
    items.sort(
        key=lambda row: (
            order.get(row["gravidade"], 9),
            row.get("data_limite") or "9999-99-99",
            row.get("colaborador_nome") or "",
        )
    )

    counts = {
        "todos": len(items),
        "critico": sum(1 for r in items if r["gravidade"] == "critico"),
        "vencendo": sum(1 for r in items if r["gravidade"] == "vencendo"),
        "incompleto": sum(1 for r in items if r["gravidade"] == "incompleto"),
    }
    if gravidades:
        items = [row for row in items if row["gravidade"] in gravidades]

    return {"results": items, "counts": counts}
