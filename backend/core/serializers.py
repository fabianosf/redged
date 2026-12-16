from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.models import Group
from rest_framework import serializers

from .guide_registration import describe_document_state
from .module_permissions import MODULE_LABELS, matrix_for_group, set_group_matrix
from .models import (
    ActivityLog,
    AppErrorLog,
    AccessLog,
    Caixa,
    Department,
    DepartmentDocument,
    DepartmentMembership,
    DocumentType,
    Guia,
    GuiaLegado,
    Lote,
    LoteDeGuia,
    ScanDocument,
    StationDevice,
    Status,
    SubjectFolder,
)


class DepartmentSerializer(serializers.ModelSerializer):
    slug = serializers.SlugField(required=False, max_length=64)
    members_count = serializers.SerializerMethodField()
    lotes_count = serializers.SerializerMethodField()

    class Meta:
        model = Department
        fields = [
            "id",
            "slug",
            "nome",
            "pode_guia",
            "ativo",
            "members_count",
            "lotes_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_members_count(self, instance):
        return instance.memberships.count()

    def get_lotes_count(self, instance):
        return instance.lotes.count()

    def validate_nome(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Informe o nome do departamento.")
        queryset = Department.objects.filter(nome__iexact=value)
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError("Ja existe um departamento com este nome.")
        return value

    def validate(self, attrs):
        if self.instance is None and not attrs.get("slug"):
            from django.utils.text import slugify

            base = slugify(attrs.get("nome", "")) or "departamento"
            slug = base
            counter = 2
            while Department.objects.filter(slug=slug).exists():
                slug = "%s-%s" % (base, counter)
                counter += 1
            attrs["slug"] = slug
        return attrs


class DepartmentMembershipSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    user_nome = serializers.SerializerMethodField()
    department_nome = serializers.CharField(source="department.nome", read_only=True)
    papel_label = serializers.CharField(source="get_papel_display", read_only=True)

    class Meta:
        model = DepartmentMembership
        fields = [
            "id",
            "user",
            "username",
            "user_nome",
            "department",
            "department_nome",
            "papel",
            "papel_label",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        validators = []

    def get_user_nome(self, instance):
        return instance.user.get_full_name() or instance.user.username

    def validate(self, attrs):
        user = attrs.get("user") or getattr(self.instance, "user", None)
        department = attrs.get("department") or getattr(self.instance, "department", None)
        queryset = DepartmentMembership.objects.filter(user=user, department=department)
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError(
                "Este usuario ja esta vinculado a este departamento."
            )
        return attrs


class AccessLogSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(
        source="actor.username", read_only=True, default=""
    )

    class Meta:
        model = AccessLog
        fields = ["id", "actor", "actor_username", "action", "detail", "created_at"]
        read_only_fields = fields


class AppErrorLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AppErrorLog
        fields = [
            "id",
            "created_at",
            "level",
            "source",
            "message",
            "username",
            "path",
            "status_code",
            "detail",
        ]
        read_only_fields = fields


class ActivityLogSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(
        source="actor.username", read_only=True, default=""
    )
    action_label = serializers.CharField(source="get_action_display", read_only=True)

    class Meta:
        model = ActivityLog
        fields = [
            "id",
            "created_at",
            "actor",
            "actor_username",
            "action",
            "action_label",
            "entity_type",
            "entity_id",
            "entity_label",
            "detail",
        ]
        read_only_fields = fields


class CaixaSerializer(serializers.ModelSerializer):
    department_nome = serializers.CharField(
        source="department.nome", read_only=True, default=""
    )

    class Meta:
        model = Caixa
        fields = "__all__"
        read_only_fields = ["created_by", "created_at", "updated_at"]

    def validate(self, attrs):
        legado = attrs.get("legado", getattr(self.instance, "legado", False))
        obsoleto = attrs.get("obsoleto", getattr(self.instance, "obsoleto", False))
        if legado and obsoleto:
            raise serializers.ValidationError("Escolha legado ou obsoleto, nao os dois.")
        return attrs


class LoteSerializer(serializers.ModelSerializer):
    caixa_nome = serializers.CharField(source="caixa.caixa", read_only=True, default="")
    department_nome = serializers.CharField(
        source="department.nome", read_only=True, default=""
    )
    default_subject_folder_nome = serializers.CharField(
        source="default_subject_folder.nome", read_only=True, default=""
    )
    documentos_count = serializers.IntegerField(read_only=True, required=False)

    class Meta:
        model = Lote
        fields = "__all__"
        read_only_fields = [
            "created_by",
            "created_at",
            "updated_at",
            "default_subject_folder_nome",
        ]

    def validate(self, attrs):
        caixa = attrs.get("caixa", getattr(self.instance, "caixa", None))
        department = attrs.get("department", getattr(self.instance, "department", None))
        if caixa and department and caixa.department_id and department.id:
            if caixa.department_id != department.id:
                raise serializers.ValidationError(
                    {"caixa": "A caixa pertence a outro departamento."}
                )
        if "default_subject_folder" in attrs:
            folder = attrs.get("default_subject_folder")
            if folder is not None and department is not None:
                dept_id = getattr(department, "id", department)
                if folder.department_id != dept_id:
                    raise serializers.ValidationError(
                        {
                            "default_subject_folder": (
                                "O colaborador padrao deve ser do mesmo departamento do lote."
                            )
                        }
                    )
        return attrs


class GuiaSerializer(serializers.ModelSerializer):
    caixa_nome = serializers.CharField(source="caixa.caixa", read_only=True, default="")

    class Meta:
        model = Guia
        fields = "__all__"
        read_only_fields = ["created_by", "created_at", "updated_at"]


class GuiaLegadoSerializer(serializers.ModelSerializer):
    class Meta:
        model = GuiaLegado
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]


class LoteDeGuiaSerializer(serializers.ModelSerializer):
    caixa_nome = serializers.CharField(source="caixa.caixa", read_only=True, default="")
    lote_nome = serializers.CharField(source="lote.nome_do_lote", read_only=True, default="")
    status_nome = serializers.CharField(source="status.name", read_only=True, default="")

    class Meta:
        model = LoteDeGuia
        fields = "__all__"
        read_only_fields = ["created_by", "created_at", "updated_at"]


class DocumentTypeSerializer(serializers.ModelSerializer):
    department_nome = serializers.CharField(source="department.nome", read_only=True, default="")
    codigo = serializers.SlugField(required=False, allow_blank=True, max_length=64)

    class Meta:
        model = DocumentType
        fields = [
            "id",
            "department",
            "department_nome",
            "codigo",
            "nome",
            "palavras_chave",
            "categoria",
            "validade_padrao",
            "ativo",
            "obrigatorio",
            "confidencial",
            "ordem",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at", "department_nome"]
        # UniqueConstraint (department, codigo) faria o UniqueTogetherValidator
        # exigir codigo no POST; geramos o slug e checamos unicidade em validate().
        validators = []

    def validate(self, attrs):
        from django.utils.text import slugify

        from core.models import DocumentType as DocumentTypeModel

        nome = attrs.get("nome", getattr(self.instance, "nome", ""))
        codigo = attrs.get("codigo", getattr(self.instance, "codigo", ""))
        if not str(codigo or "").strip():
            codigo = slugify(nome or "")[:64] or "tipo"
            attrs["codigo"] = codigo
        else:
            attrs["codigo"] = slugify(str(codigo))[:64] or "tipo"
        if not str(nome or "").strip():
            raise serializers.ValidationError({"nome": "Informe o nome do tipo."})
        # Se o usuario nao informou palavras-chave, usa o proprio nome para o OCR.
        if self.instance is None and "palavras_chave" in attrs:
            raw_keys = str(attrs.get("palavras_chave") or "").strip()
            if not raw_keys:
                attrs["palavras_chave"] = str(nome).strip()
        elif self.instance is None and "palavras_chave" not in attrs:
            attrs["palavras_chave"] = str(nome).strip()
        categoria = attrs.get("categoria", getattr(self.instance, "categoria", ""))
        if categoria and categoria not in DocumentTypeModel.Categoria.values:
            raise serializers.ValidationError({"categoria": "Categoria invalida."})
        validade = attrs.get(
            "validade_padrao", getattr(self.instance, "validade_padrao", "")
        )
        if validade and validade not in DocumentTypeModel.ValidadePadrao.values:
            raise serializers.ValidationError(
                {"validade_padrao": "Validade padrao invalida."}
            )
        department = attrs.get("department", getattr(self.instance, "department", None))
        department_id = getattr(department, "id", department)
        if department_id:
            dupes = DocumentType.objects.filter(
                department_id=department_id, codigo=attrs["codigo"]
            )
            if self.instance is not None:
                dupes = dupes.exclude(pk=self.instance.pk)
            if dupes.exists():
                raise serializers.ValidationError(
                    {"codigo": "Já existe um tipo com este código neste departamento."}
                )
        return attrs


class ProntuarioCtpsSerializer(serializers.Serializer):
    numero = serializers.RegexField(r"^[0-9]{5}$", error_messages={"invalid": "Informe os 5 dígitos da CTPS."})
    serie = serializers.CharField(max_length=30, trim_whitespace=True)
    data_emissao = serializers.DateField(required=False, allow_null=True, input_formats=["%Y-%m-%d", "%d/%m/%Y"])
    uf_emissao = serializers.ChoiceField(choices=[("", "---------")] + [(uf, uf) for uf in (
        "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG",
        "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
    )], required=False, allow_blank=True)
    nome = serializers.CharField(max_length=255, required=False, allow_blank=True)
    local_nascimento = serializers.CharField(max_length=255, required=False, allow_blank=True)
    uf_nascimento = serializers.ChoiceField(choices=uf_emissao.choices, required=False, allow_blank=True)
    data_nascimento = serializers.DateField(required=False, allow_null=True, input_formats=["%Y-%m-%d", "%d/%m/%Y"])
    filiacao = serializers.CharField(max_length=500, required=False, allow_blank=True)
    documento_identidade = serializers.CharField(max_length=255, required=False, allow_blank=True)
    chegada_brasil = serializers.DateField(required=False, allow_null=True, input_formats=["%Y-%m-%d", "%d/%m/%Y"])
    documento_estrangeiro = serializers.CharField(max_length=255, required=False, allow_blank=True)
    estrangeiro_expedido_em = serializers.DateField(required=False, allow_null=True, input_formats=["%Y-%m-%d", "%d/%m/%Y"])
    estrangeiro_uf = serializers.ChoiceField(choices=uf_emissao.choices, required=False, allow_blank=True)
    observacoes = serializers.CharField(max_length=2000, required=False, allow_blank=True)

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError("Informe os dados da CTPS como objeto.")
        unknown = set(data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError({key: "Campo desconhecido." for key in sorted(unknown)})
        data = {
            key: (None if value == "" and key in {
                "data_emissao", "data_nascimento", "chegada_brasil", "estrangeiro_expedido_em"
            } else value)
            for key, value in data.items()
        }
        result = super().to_internal_value(data)
        return {key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in result.items()}


class SubjectFolderSerializer(serializers.ModelSerializer):
    department_nome = serializers.CharField(source="department.nome", read_only=True, default="")
    documents_count = serializers.SerializerMethodField()
    matricula = serializers.CharField(source="codigo_externo", required=False, allow_blank=True)
    docs_required = serializers.SerializerMethodField()
    docs_ok = serializers.SerializerMethodField()
    docs_pendente = serializers.SerializerMethodField()
    status_prontuario = serializers.SerializerMethodField()
    dados_ctps = serializers.JSONField(required=False)

    class Meta:
        model = SubjectFolder
        fields = [
            "id",
            "department",
            "department_nome",
            "nome",
            "codigo_externo",
            "matricula",
            "cpf",
            "cargo",
            "empresa",
            "numero_rg",
            "numero_cnh",
            "data_emissao_cnh",
            "validade_cnh",
            "endereco",
            "numero_endereco",
            "apartamento",
            "bairro",
            "cidade",
            "cep",
            "dados_ctps",
            "situacao",
            "ativo",
            "documents_count",
            "docs_required",
            "docs_ok",
            "docs_pendente",
            "status_prontuario",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "created_by",
            "created_at",
            "updated_at",
            "department_nome",
            "documents_count",
            "docs_required",
            "docs_ok",
            "docs_pendente",
            "status_prontuario",
        ]

    def _required_ids(self, department_id: int) -> set[int]:
        cache = self.context.setdefault("_required_type_ids", {})
        if department_id not in cache:
            from core.models import DocumentType

            ids = set(
                DocumentType.objects.filter(
                    department_id=department_id, ativo=True, obrigatorio=True
                ).values_list("id", flat=True)
            )
            if not ids:
                # Fallback: todos os tipos ativos do departamento.
                ids = set(
                    DocumentType.objects.filter(
                        department_id=department_id, ativo=True
                    ).values_list("id", flat=True)
                )
            cache[department_id] = ids
        return cache[department_id]

    def _present_required_ids(self, instance) -> set[int]:
        required = self._required_ids(instance.department_id)
        if not required:
            return set()
        docs = getattr(instance, "_prefetched_objects_cache", {}).get("documents")
        if docs is not None:
            return {
                doc.document_type_id
                for doc in docs
                if doc.document_type_id and doc.document_type_id in required
            }
        return set(
            instance.documents.filter(document_type_id__in=required)
            .values_list("document_type_id", flat=True)
            .distinct()
        )

    def get_documents_count(self, instance):
        return getattr(instance, "documents_count", None) or instance.documents.count()

    def get_docs_required(self, instance):
        return len(self._required_ids(instance.department_id))

    def get_docs_ok(self, instance):
        return len(self._present_required_ids(instance))

    def get_docs_pendente(self, instance):
        required = len(self._required_ids(instance.department_id))
        if required == 0:
            return False
        return len(self._present_required_ids(instance)) < required

    def get_status_prontuario(self, instance):
        if instance.situacao == SubjectFolder.Situacao.DESLIGADO:
            return "desligado"
        if self.get_docs_pendente(instance):
            return "pendencia"
        return "ativo"

    @staticmethod
    def _format_cpf(value: str) -> str:
        from core.integrations.doc_hints import only_digits

        digits = only_digits(value or "")
        if len(digits) != 11:
            return digits
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["cpf"] = self._format_cpf(data.get("cpf") or "")
        return data

    def validate(self, attrs):
        from core.integrations.doc_hints import is_valid_cpf, only_digits

        if self.instance is None and getattr(attrs.get("department"), "slug", "") == "departamento-pessoal":
            if not attrs.get("dados_ctps"):
                raise serializers.ValidationError({"dados_ctps": "Informe o número e a série da CTPS."})
        cpf = attrs.get("cpf", getattr(self.instance, "cpf", ""))
        digits = only_digits(cpf or "")
        if digits and len(digits) == 11 and not is_valid_cpf(digits):
            raise serializers.ValidationError({"cpf": "CPF invalido."})
        if digits:
            attrs["cpf"] = self._format_cpf(digits)
        # matricula alias -> codigo_externo
        if "codigo_externo" not in attrs and "matricula" in self.initial_data:
            attrs["codigo_externo"] = str(self.initial_data.get("matricula") or "").strip()[:64]
        return attrs

    def validate_dados_ctps(self, value):
        if value == {}:
            return value
        serializer = ProntuarioCtpsSerializer(data=value)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class DepartmentDocumentSerializer(serializers.ModelSerializer):
    department_nome = serializers.CharField(source="department.nome", read_only=True, default="")
    folder_nome = serializers.CharField(source="folder.nome", read_only=True, default="")
    document_type_nome = serializers.CharField(
        source="document_type.nome", read_only=True, default=""
    )
    document_type_codigo = serializers.CharField(
        source="document_type.codigo", read_only=True, default=""
    )
    arquivo_url = serializers.SerializerMethodField()
    conferencia = serializers.SerializerMethodField()
    dados_confirmados_por_nome = serializers.SerializerMethodField()

    class Meta:
        model = DepartmentDocument
        fields = [
            "id",
            "department",
            "department_nome",
            "folder",
            "folder_nome",
            "document_type",
            "document_type_nome",
            "document_type_codigo",
            "titulo",
            "arquivo",
            "arquivo_url",
            "status",
            "verificado_em",
            "dados_extraidos",
            "dados_lidos_em",
            "dados_confirmados",
            "dados_confirmados_em",
            "dados_confirmados_por_nome",
            "conferencia",
            "data_emissao",
            "data_validade",
            "lote",
            "scan_document",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "department",
            "department_nome",
            "folder",
            "folder_nome",
            "document_type_nome",
            "document_type_codigo",
            "titulo",
            "arquivo",
            "arquivo_url",
            "status",
            "verificado_em",
            "dados_extraidos",
            "dados_lidos_em",
            "dados_confirmados",
            "dados_confirmados_em",
            "dados_confirmados_por_nome",
            "conferencia",
            "lote",
            "scan_document",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def get_arquivo_url(self, instance):
        return "/api/documentos-departamento/%s/pdf/" % instance.pk

    def get_dados_confirmados_por_nome(self, instance):
        user = instance.dados_confirmados_por
        if user is None:
            return ""
        return user.get_full_name() or user.get_username()

    def get_conferencia(self, instance):
        from .integrations.document_fields import conferir_ctps, is_ctps_document_type

        if not is_ctps_document_type(instance.document_type):
            return None
        # Prefere o dado confirmado por uma pessoa; senao usa a sugestao da IA.
        confirmados = instance.dados_confirmados or {}
        if isinstance(confirmados, dict) and any(str(v or "").strip() for v in confirmados.values()):
            campos = {chave: {"valor": valor} for chave, valor in confirmados.items()}
        else:
            dados = instance.dados_extraidos or {}
            campos = dados.get("campos") if isinstance(dados, dict) else None
        folder = instance.folder
        return conferir_ctps(
            campos=campos,
            prontuario_nome=folder.nome if folder else "",
            prontuario_cpf=folder.cpf if folder else "",
        )


class ScanDocumentSerializer(serializers.ModelSerializer):
    arquivo_url = serializers.SerializerMethodField()
    status_processamento_label = serializers.CharField(
        source="get_status_processamento_display", read_only=True
    )
    guia_vinculada_status = serializers.CharField(
        source="guia_vinculada.status.name", read_only=True, default=""
    )
    guia_vinculada_numero = serializers.CharField(
        source="guia_vinculada.guia", read_only=True, default=""
    )
    subject_folder_nome = serializers.CharField(
        source="subject_folder.nome", read_only=True, default=""
    )
    document_type_nome = serializers.CharField(
        source="document_type.nome", read_only=True, default=""
    )

    class Meta:
        model = ScanDocument
        fields = [
            "id",
            "lote",
            "arquivo_url",
            "nome_original",
            "texto_extraido",
            "codigo_detectado",
            "alerta_processamento",
            "status_processamento",
            "status_processamento_label",
            "erro_processamento",
            "guia_vinculada",
            "guia_vinculada_status",
            "guia_vinculada_numero",
            "subject_folder",
            "subject_folder_nome",
            "document_type",
            "document_type_nome",
            "suggested_folder_name",
            "suggested_document_type_codigo",
            "classification_confidence",
            "department_document",
            "created_by",
            "created_at",
            "processed_at",
        ]
        read_only_fields = fields

    def get_arquivo_url(self, instance):
        return "/api/documentos/%s/arquivo/" % instance.pk

    def to_representation(self, instance):
        data = super().to_representation(instance)
        state = describe_document_state(instance)
        data["situacao"] = state["situacao"]
        data["situacao_tom"] = state["tom"]
        data["situacao_titulo"] = state["titulo"]
        data["situacao_detalhe"] = state["detalhe"]
        data["proxima_acao"] = state["proxima_acao"]
        data["campos_faltando"] = state["campos_faltando"]
        data["sugestao_numero"] = state["sugestao_numero"]
        data["guia_resumo"] = state["resumo"]
        data["wasabi_chave"] = state.get("wasabi_chave", "")
        data["wasabi_no_bucket"] = state.get("wasabi_no_bucket", False)
        arquivo_ausente = True
        if instance.arquivo:
            try:
                from pathlib import Path

                arquivo_ausente = not Path(instance.arquivo.path).is_file()
            except (ValueError, OSError):
                arquivo_ausente = True
        data["arquivo_ausente"] = arquivo_ausente
        if arquivo_ausente and not (data.get("situacao_detalhe") or "").strip():
            data["situacao_detalhe"] = (
                "Arquivo ausente no servidor. Reenvie o PDF ou digitalize novamente."
            )
        return data


class StationDeviceSerializer(serializers.ModelSerializer):
    class Meta:
        model = StationDevice
        fields = [
            "id",
            "station_id",
            "station_name",
            "kind",
            "device_id",
            "agent_device",
            "label",
            "driver",
            "connection",
            "is_default",
            "dismissed",
            "last_seen",
            "created_at",
        ]
        read_only_fields = ["id", "last_seen", "created_at"]


class StatusSerializer(serializers.ModelSerializer):
    guias_em_uso = serializers.SerializerMethodField()
    sistema = serializers.SerializerMethodField()
    papel = serializers.SerializerMethodField()

    class Meta:
        model = Status
        fields = [
            "id",
            "name",
            "highlight_color",
            "guias_em_uso",
            "sistema",
            "papel",
        ]

    def get_guias_em_uso(self, obj):
        annotated = getattr(obj, "guias_em_uso", None)
        if annotated is not None:
            return int(annotated)
        return 0

    def get_sistema(self, obj):
        try:
            from .guide_registration import is_system_status
        except ImportError:
            return False
        if not callable(is_system_status):
            return False
        return is_system_status(getattr(obj, "name", ""))

    def get_papel(self, obj):
        try:
            from .guide_registration import SYSTEM_STATUS_ROLES
        except ImportError:
            return ""
        if not isinstance(SYSTEM_STATUS_ROLES, dict):
            return ""
        return SYSTEM_STATUS_ROLES.get(getattr(obj, "name", "") or "", "")

    def validate_name(self, value):
        from .guide_registration import is_system_status

        name = (value or "").strip()
        if not name:
            raise serializers.ValidationError("Informe o nome do status.")
        if self.instance is not None and is_system_status(self.instance.name):
            if name != self.instance.name:
                raise serializers.ValidationError(
                    "O nome de um status do sistema nao pode ser alterado."
                )
        qs = Status.objects.filter(name=name)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Ja existe um status com este nome.")
        return name


class GroupSerializer(serializers.ModelSerializer):
    members_count = serializers.IntegerField(source="user_set.count", read_only=True)
    module_permissions = serializers.SerializerMethodField()
    module_labels = serializers.SerializerMethodField()
    is_locked = serializers.SerializerMethodField()

    class Meta:
        model = Group
        fields = [
            "id",
            "name",
            "members_count",
            "module_permissions",
            "module_labels",
            "is_locked",
        ]

    def get_module_permissions(self, instance):
        from .module_permissions import UI_HIDDEN_MODULES

        matrix = matrix_for_group(instance)
        return [
            {
                "module": module,
                "label": MODULE_LABELS.get(module, module),
                **flags,
            }
            for module, flags in matrix.items()
            if module not in UI_HIDDEN_MODULES
        ]

    def get_module_labels(self, instance):
        from .module_permissions import MODULE_LABELS, UI_HIDDEN_MODULES

        return {
            key: label for key, label in MODULE_LABELS.items() if key not in UI_HIDDEN_MODULES
        }

    def get_is_locked(self, instance):
        return instance.name == "Administradores"

    def create(self, validated_data):
        modules = self.initial_data.get("module_permissions")
        group = Group.objects.create(**validated_data)
        if modules is not None:
            set_group_matrix(group, modules)
        elif group.name in ("Administradores", "Digitalizadores", "Somente Consulta"):
            from .module_permissions import seed_default_group_permissions

            seed_default_group_permissions()
        else:
            set_group_matrix(group, [])
        return group

    def update(self, instance, validated_data):
        if instance.name == "Administradores" and validated_data.get("name"):
            validated_data["name"] = "Administradores"
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if "module_permissions" in self.initial_data:
            set_group_matrix(instance, self.initial_data.get("module_permissions"))
        elif instance.name == "Administradores":
            set_group_matrix(instance, [])
        return instance


class ManagedUserSerializer(serializers.ModelSerializer):
    groups = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Group.objects.all(), required=False
    )
    groups_names = serializers.SlugRelatedField(
        source="groups", many=True, read_only=True, slug_field="name"
    )
    departamentos = serializers.SerializerMethodField()
    password = serializers.CharField(
        write_only=True, required=False, allow_blank=False, trim_whitespace=False
    )

    class Meta:
        model = get_user_model()
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "groups",
            "groups_names",
            "departamentos",
            "password",
        ]
        read_only_fields = ["id"]

    def get_departamentos(self, instance):
        return [
            {
                "id": item.department_id,
                "nome": item.department.nome,
                "papel": item.papel,
                "papel_label": item.get_papel_display(),
            }
            for item in instance.department_memberships.select_related("department")
        ]

    def validate(self, attrs):
        password = attrs.get("password")
        if self.instance is None and not password:
            raise serializers.ValidationError({"password": "Informe uma senha."})
        if password:
            user = self.instance or get_user_model()(
                username=attrs.get("username", "")
            )
            password_validation.validate_password(
                password, user=user
            )
        request_user = getattr(self.context.get("request"), "user", None)
        if self.instance and request_user and self.instance.pk == request_user.pk:
            if attrs.get("is_active") is False:
                raise serializers.ValidationError(
                    {"is_active": "Nao e permitido desativar a propria conta."}
                )
            groups = attrs.get("groups")
            if groups is not None and not any(
                group.name == "Administradores" for group in groups
            ):
                raise serializers.ValidationError(
                    {"groups": "Nao e permitido remover o proprio acesso administrativo."}
                )
        return attrs

    def create(self, validated_data):
        groups = validated_data.pop("groups", [])
        password = validated_data.pop("password")
        user = get_user_model().objects.create_user(
            password=password,
            is_active=validated_data.pop("is_active", True),
            **validated_data
        )
        user.groups.set(groups)
        return user

    def update(self, instance, validated_data):
        groups = validated_data.pop("groups", None)
        password = validated_data.pop("password", None)
        for attribute, value in validated_data.items():
            setattr(instance, attribute, value)
        instance._audit_password_changed = False
        instance._audit_groups_changed = False
        if password:
            instance.set_password(password)
            instance._audit_password_changed = True
        instance.save()
        if groups is not None:
            instance.groups.set(groups)
            instance._audit_groups_changed = True
        return instance


class UserSerializer(serializers.ModelSerializer):
    groups = serializers.SlugRelatedField(many=True, read_only=True, slug_field="name")

    class Meta:
        model = get_user_model()
        fields = ["id", "username", "first_name", "last_name", "email", "groups"]
