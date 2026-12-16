from django.conf import settings
from django.db import models
from django.db.models.signals import pre_delete
from django.utils import timezone
from django.dispatch import receiver
import uuid


def scan_document_upload_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return "lotes/%s/%s.%s" % (instance.lote_id, uuid.uuid4().hex, extension)


def department_document_upload_path(instance, filename):
    extension = (filename.rsplit(".", 1)[-1] if "." in filename else "pdf").lower()
    return "acervo/pendentes/%s.%s" % (uuid.uuid4().hex, extension)


class IntegrationConfig(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    oracle_enabled = models.BooleanField(default=False)
    oracle_host = models.CharField(max_length=255, blank=True)
    oracle_port = models.PositiveIntegerField(default=1521)
    oracle_service = models.CharField(max_length=255, blank=True)
    oracle_user = models.CharField(max_length=255, blank=True)
    oracle_use_tcps = models.BooleanField(default=False)
    oracle_wallet_dir = models.CharField(max_length=1024, blank=True)
    oracle_config_dir = models.CharField(max_length=1024, blank=True)
    secrets_ciphertext = models.BinaryField(blank=True, null=True)
    default_scanner_device = models.CharField(max_length=512, blank=True)
    scanimage_bin = models.CharField(max_length=1024, blank=True)
    scanner_backend = models.CharField(max_length=16, blank=True)
    naps2_console_path = models.CharField(max_length=1024, blank=True)
    escl_manual_urls = models.TextField(blank=True)
    escl_network_hosts = models.TextField(blank=True)
    ldap_enabled = models.BooleanField(default=False)
    ldap_name = models.CharField(max_length=255, blank=True)
    ldap_host = models.CharField(max_length=255, blank=True)
    ldap_port = models.PositiveIntegerField(default=389)
    ldap_base_dn = models.CharField(max_length=512, blank=True)
    ldap_bind_dn = models.CharField(max_length=512, blank=True)
    ldap_use_bind = models.BooleanField(default=False)
    ldap_user_filter = models.CharField(max_length=512, blank=True, default="")
    ldap_login_attr = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "configuracao de integracao"
        verbose_name_plural = "configuracoes de integracao"

    def __str__(self):
        return "Integracao RedGED"


class Status(models.Model):
    name = models.CharField(max_length=255)
    highlight_color = models.CharField(max_length=32, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "status"
        constraints = [
            models.UniqueConstraint(fields=["name"], name="uniq_status_name"),
        ]

    def __str__(self):
        return self.name


class Caixa(models.Model):
    caixa = models.CharField(max_length=255, blank=True)
    localidade = models.CharField(max_length=255, blank=True)
    prateleira = models.CharField(max_length=255, blank=True)
    # Nulo = legado anterior ao multi-depto; tratado como Operacional na leitura.
    department = models.ForeignKey(
        "Department",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="caixas",
    )
    legado = models.BooleanField(default=False)
    obsoleto = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="caixas_criadas",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["caixa", "id"]
        verbose_name = "caixa"
        verbose_name_plural = "caixas"
        indexes = [
            models.Index(fields=["department", "caixa"], name="caixa_dept_codigo_idx"),
        ]

    def __str__(self):
        return self.caixa or "Caixa %s" % self.pk


class Department(models.Model):
    """Departamento (setor). Cada setor tem a sua area de lotes e documentos."""

    slug = models.SlugField(max_length=64, unique=True)
    nome = models.CharField(max_length=120)
    # Somente departamentos com esta capacidade podem digitalizar/imprimir guias.
    pode_guia = models.BooleanField(default=False)
    ativo = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nome"]
        verbose_name = "departamento"
        verbose_name_plural = "departamentos"

    def __str__(self):
        return self.nome


class DepartmentMembership(models.Model):
    class Papel(models.TextChoices):
        LEITOR = "leitor", "Leitor"
        EDITOR = "editor", "Editor"
        GESTOR = "gestor", "Gestor"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="department_memberships",
    )
    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name="memberships"
    )
    papel = models.CharField(
        max_length=16, choices=Papel.choices, default=Papel.LEITOR
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["department__nome", "user__username"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "department"], name="uniq_user_department"
            )
        ]
        verbose_name = "vinculo com departamento"
        verbose_name_plural = "vinculos com departamentos"

    def __str__(self):
        return "%s @ %s (%s)" % (self.user_id, self.department_id, self.papel)


class DocumentType(models.Model):
    """Tipos de documento por departamento (ex.: CTPS, RG no Departamento Pessoal)."""

    class Categoria(models.TextChoices):
        ADMISSAO = "admissao", "Admissão"
        SST = "sst", "Saúde e Segurança (SST)"
        BENEFICIOS = "beneficios", "Benefícios"
        JURIDICO = "juridico", "Jurídico"
        OUTROS = "outros", "Outros"

    class ValidadePadrao(models.TextChoices):
        NA = "na", "N/A"
        INDETERMINADO = "indeterminado", "Indeterminado"
        VARIAVEL = "variavel", "Variável"
        DIAS_90 = "90_dias", "90 Dias"
        MESES_12 = "12_meses", "12 Meses"
        MESES_24 = "24_meses", "24 Meses"

    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name="document_types"
    )
    codigo = models.SlugField(max_length=64)
    nome = models.CharField(max_length=120)
    palavras_chave = models.TextField(
        blank=True,
        help_text="Palavras/frases separadas por virgula ou linha para classificacao OCR.",
    )
    categoria = models.CharField(
        max_length=32,
        choices=Categoria.choices,
        default=Categoria.ADMISSAO,
        db_index=True,
    )
    validade_padrao = models.CharField(
        max_length=32,
        choices=ValidadePadrao.choices,
        default=ValidadePadrao.NA,
    )
    ativo = models.BooleanField(default=True)
    obrigatorio = models.BooleanField(
        default=False,
        help_text="Se marcado, entra no checklist do prontuario (ex.: 11/14).",
    )
    confidencial = models.BooleanField(default=False)
    ordem = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["ordem", "nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "codigo"], name="uniq_dept_document_type"
            )
        ]
        verbose_name = "tipo de documento"
        verbose_name_plural = "tipos de documento"

    def __str__(self):
        return "%s (%s)" % (self.nome, self.department_id)

    def keyword_list(self) -> list[str]:
        raw = (self.palavras_chave or "").replace("\n", ",")
        return [part.strip().lower() for part in raw.split(",") if part.strip()]


class SubjectFolder(models.Model):
    """Prontuario/pasta do colaborador no departamento (ex.: Jose Silva Lucas)."""

    class Situacao(models.TextChoices):
        ATIVO = "ativo", "Ativo"
        DESLIGADO = "desligado", "Desligado"

    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name="subject_folders"
    )
    nome = models.CharField(max_length=255)
    codigo_externo = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Matricula ou codigo externo do colaborador.",
    )
    cpf = models.CharField(max_length=14, blank=True, default="")
    cargo = models.CharField(max_length=120, blank=True, default="")
    empresa = models.CharField(max_length=120, blank=True, default="")
    numero_rg = models.CharField(max_length=30, blank=True, default="")
    numero_cnh = models.CharField(max_length=30, blank=True, default="")
    data_emissao_cnh = models.DateField(null=True, blank=True)
    validade_cnh = models.DateField(null=True, blank=True)
    endereco = models.CharField(max_length=255, blank=True, default="")
    numero_endereco = models.CharField(max_length=30, blank=True, default="")
    apartamento = models.CharField(max_length=100, blank=True, default="")
    bairro = models.CharField(max_length=120, blank=True, default="")
    cidade = models.CharField(max_length=120, blank=True, default="")
    cep = models.CharField(max_length=9, blank=True, default="")
    dados_ctps = models.JSONField(default=dict, blank=True)
    situacao = models.CharField(
        max_length=16,
        choices=Situacao.choices,
        default=Situacao.ATIVO,
        db_index=True,
    )
    ativo = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="subject_folders_criadas",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "core_dados_funcionario"
        ordering = ["nome"]
        indexes = [
            models.Index(fields=["department", "nome"], name="subjfolder_dept_nome_idx"),
            models.Index(
                fields=["department", "codigo_externo"], name="subjfolder_dept_codigo_idx"
            ),
            models.Index(fields=["department", "empresa"], name="subjfolder_dept_empresa_idx"),
            models.Index(fields=["department", "situacao"], name="subjfolder_dept_sit_idx"),
        ]
        verbose_name = "pasta do departamento"
        verbose_name_plural = "pastas do departamento"

    def __str__(self):
        return self.nome

    @property
    def matricula(self) -> str:
        return self.codigo_externo or ""


class DepartmentDocument(models.Model):
    """Documento definitivo do departamento (nao-guia), PDF no Wasabi.

    ``pendente``: arquivo guardado localmente em ``arquivo_local`` (ainda nao verificado).
    ``verificado``: aceito pelo usuario; ``arquivo`` guarda a chave no Wasabi.
    """

    class Verificacao(models.TextChoices):
        PENDENTE = "pendente", "Pendente (local)"
        VERIFICADO = "verificado", "Verificado (Wasabi)"

    department = models.ForeignKey(
        Department, on_delete=models.PROTECT, related_name="documents"
    )
    folder = models.ForeignKey(
        SubjectFolder, on_delete=models.PROTECT, related_name="documents"
    )
    document_type = models.ForeignKey(
        DocumentType,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="documents",
    )
    titulo = models.CharField(max_length=255, blank=True, default="")
    arquivo = models.CharField(max_length=1024, blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=Verificacao.choices,
        default=Verificacao.VERIFICADO,
        db_index=True,
    )
    arquivo_local = models.FileField(
        upload_to=department_document_upload_path,
        null=True,
        blank=True,
        max_length=255,
    )
    verificado_em = models.DateTimeField(null=True, blank=True)
    verificado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="department_documents_verificados",
    )
    texto_ocr = models.TextField(blank=True, default="")
    # Ficha de dados lida do documento (ex.: CTPS). Somente conferencia; nao altera o prontuario.
    dados_extraidos = models.JSONField(default=dict, blank=True)
    dados_lidos_em = models.DateTimeField(null=True, blank=True)
    # Dados digitados e confirmados por uma pessoa: so estes entram na busca de documentos.
    dados_confirmados = models.JSONField(default=dict, blank=True)
    dados_confirmados_em = models.DateTimeField(null=True, blank=True)
    dados_confirmados_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="department_documents_dados_confirmados",
    )
    data_emissao = models.DateField(null=True, blank=True)
    data_validade = models.DateField(
        null=True,
        blank=True,
        help_text="Se preenchida, entra nas pendencias Critico/Vencendo.",
        db_index=True,
    )
    lote = models.ForeignKey(
        "Lote",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="department_documents",
    )
    scan_document = models.ForeignKey(
        "ScanDocument",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="department_documents_enviados",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="department_documents_criados",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["department", "-created_at"], name="deptdoc_dept_created_idx"),
            models.Index(fields=["folder", "-created_at"], name="deptdoc_folder_created_idx"),
        ]
        verbose_name = "documento do departamento"
        verbose_name_plural = "documentos do departamento"

    def __str__(self):
        return self.titulo or "Doc %s" % self.pk


class AccessLog(models.Model):
    """Auditoria das alteracoes de departamentos e de vinculos."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="access_logs",
    )
    action = models.CharField(max_length=64)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "log de acesso"
        verbose_name_plural = "logs de acesso"

    def __str__(self):
        return "%s: %s" % (self.action, self.detail[:60])


class AppErrorLog(models.Model):
    """Erros e avisos do aplicativo para diagnostico (admin)."""

    class Level(models.TextChoices):
        ERROR = "error", "Erro"
        WARNING = "warning", "Aviso"
        INFO = "info", "Info"

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    level = models.CharField(max_length=16, choices=Level.choices, default=Level.ERROR, db_index=True)
    source = models.CharField(max_length=64, db_index=True)
    message = models.CharField(max_length=512)
    username = models.CharField(max_length=150, blank=True, db_index=True)
    path = models.CharField(max_length=512, blank=True)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    detail = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "log de erro"
        verbose_name_plural = "logs de erro"

    def __str__(self):
        return "[%s] %s: %s" % (self.level, self.source, self.message[:60])


class ActivityLog(models.Model):
    """Rastro de criar/editar/apagar no sistema (auditoria operacional)."""

    class Action(models.TextChoices):
        CREATE = "create", "Criou"
        UPDATE = "update", "Alterou"
        DELETE = "delete", "Apagou"
        LOGIN = "login", "Login"
        LOGIN_FAIL = "login_fail", "Falha login"
        LOGOUT = "logout", "Logout"
        EXPORT = "export", "Exportou"
        DENY = "deny", "Acesso negado"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="activity_logs",
    )
    action = models.CharField(max_length=16, choices=Action.choices, db_index=True)
    entity_type = models.CharField(max_length=32, db_index=True)
    entity_id = models.CharField(max_length=64, blank=True, db_index=True)
    entity_label = models.CharField(max_length=255, blank=True)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "atividade"
        verbose_name_plural = "atividades"
        indexes = [
            models.Index(fields=["-created_at", "action"], name="actlog_created_action_idx"),
            models.Index(fields=["action", "entity_type"], name="actlog_action_entity_idx"),
            models.Index(fields=["entity_type", "-created_at"], name="actlog_entity_created_idx"),
        ]

    def __str__(self):
        return "%s %s %s" % (self.action, self.entity_type, self.entity_label or self.entity_id)


class GroupModulePermission(models.Model):
    """Matriz por grupo: o que o grupo pode fazer em cada modulo.

    Departamento (vinculo + papel) continua definindo *em quais setores*.
    """

    class Module(models.TextChoices):
        GUIAS = "guias", "Guias"
        GUIAS_LOTE = "guias_lote", "Guia do lote"
        GUIAS_LEGADO = "guias_legado", "Guias legado"
        GUIAS_NAO_DIGITALIZADAS = "guias_nao_digitalizadas", "Guias não digitalizadas"
        LOTES = "lotes", "Lotes"
        CAIXAS = "caixas", "Caixas"
        DIGITALIZACAO = "digitalizacao", "Digitalização"
        CONFIGURACOES = "configuracoes", "Configurações"
        CONFERENCIA = "conferencia", "Conferência"
        ACERVO = "acervo", "Acervo do departamento"
        RELATORIOS = "relatorios", "Relatórios"
        ADMIN = "admin", "Administração"

    group = models.ForeignKey(
        "auth.Group",
        on_delete=models.CASCADE,
        related_name="module_permissions",
    )
    module = models.CharField(max_length=32, choices=Module.choices)
    can_read = models.BooleanField(default=False)
    can_write = models.BooleanField(default=False)
    can_execute = models.BooleanField(default=False)

    class Meta:
        ordering = ["group__name", "module"]
        constraints = [
            models.UniqueConstraint(
                fields=["group", "module"], name="uniq_group_module_permission"
            )
        ]
        verbose_name = "permissao de modulo do grupo"
        verbose_name_plural = "permissoes de modulo dos grupos"

    def __str__(self):
        return "%s @ %s (r=%s w=%s x=%s)" % (
            self.group_id,
            self.module,
            self.can_read,
            self.can_write,
            self.can_execute,
        )


class DepartmentGroupModulePermission(models.Model):
    """Matriz por grupo *neste* departamento (restringe o teto global do grupo).

    Sem linhas para o par dept+grupo = herda a matriz global do grupo.
    """

    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name="group_module_permissions",
    )
    group = models.ForeignKey(
        "auth.Group",
        on_delete=models.CASCADE,
        related_name="department_module_permissions",
    )
    module = models.CharField(max_length=32, choices=GroupModulePermission.Module.choices)
    can_read = models.BooleanField(default=False)
    can_write = models.BooleanField(default=False)
    can_execute = models.BooleanField(default=False)

    class Meta:
        ordering = ["department__nome", "group__name", "module"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "group", "module"],
                name="uniq_dept_group_module_permission",
            )
        ]
        verbose_name = "permissao de modulo do grupo no departamento"
        verbose_name_plural = "permissoes de modulo dos grupos no departamento"

    def __str__(self):
        return "%s @ %s / %s (r=%s w=%s x=%s)" % (
            self.group_id,
            self.department_id,
            self.module,
            self.can_read,
            self.can_write,
            self.can_execute,
        )


class Lote(models.Model):
    class Tipo(models.TextChoices):
        GUIA_1 = "Guia_1", "Guia 1"
        GUIA_2 = "Guia_2", "Guia 2"
        DOCUMENTO = "Documento", "Documento"

    tipo_de_lote = models.CharField(max_length=16, choices=Tipo.choices)
    nome_do_lote = models.CharField(max_length=255, blank=True)
    # Nulo = lote antigo, tratado como pertencente ao Operacional.
    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="lotes",
    )
    caixa = models.ForeignKey(
        Caixa, null=True, blank=True, on_delete=models.SET_NULL, related_name="lotes"
    )
    # Lotes Documento: colaborador padrao aplicado aos anexos sem pasta definida.
    default_subject_folder = models.ForeignKey(
        "SubjectFolder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="lotes_padrao",
    )
    # Coluna ja existente em DB_REDGED (migracao 0047). Sem este campo no model o
    # INSERT omite a coluna e o MariaDB (modo estrito) recusa: erro 1364
    # "Field 'verificar_globus' doesn't have a default value".
    verificar_globus = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="lotes_criados",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "lote"
        verbose_name_plural = "lotes"

    def __str__(self):
        return self.nome_do_lote or "Lote %s" % self.pk


class Guia(models.Model):
    guia = models.CharField(max_length=255)
    arquivo = models.CharField(max_length=1024, blank=True)
    data_guia = models.DateField(null=True, blank=True)
    empresa = models.CharField(max_length=255, blank=True)
    linha = models.CharField(max_length=255, blank=True)
    carro = models.CharField(max_length=255, blank=True)
    placa = models.CharField(max_length=32, blank=True)
    matricula_motorista = models.CharField(max_length=255, blank=True)
    nome_motorista = models.CharField(max_length=255, blank=True)
    caixa = models.ForeignKey(
        Caixa, null=True, blank=True, on_delete=models.SET_NULL, related_name="guias"
    )
    # The legacy guia table stores lote_id and status as plain integers.
    lote_id = models.IntegerField(null=True, blank=True)
    status_id = models.IntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="guias_criadas",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "guia"
        verbose_name_plural = "guias"
        indexes = [
            models.Index(fields=["-created_at"], name="guia_created_at_idx"),
            models.Index(
                fields=["created_by", "-created_at"], name="guia_created_by_at_idx"
            ),
            models.Index(fields=["data_guia"], name="guia_data_idx"),
            models.Index(fields=["guia"], name="guia_numero_idx"),
            models.Index(fields=["matricula_motorista"], name="guia_matricula_idx"),
            models.Index(fields=["nome_motorista"], name="guia_motorista_idx"),
            models.Index(fields=["carro"], name="guia_carro_idx"),
        ]

    def __str__(self):
        return self.guia


class GuiaLegado(models.Model):
    """Metadados da consulta LEGADO > GUIAS (GED antigo), PDF no Wasabi legado/."""

    guia = models.CharField(max_length=255, db_index=True)
    pag_ini = models.CharField(max_length=32, blank=True, default="")
    pag_fim = models.CharField(max_length=32, blank=True, default="")
    empresa = models.CharField(max_length=255, blank=True, default="")
    data_viagem = models.DateField(null=True, blank=True, db_index=True)
    linha = models.CharField(max_length=255, blank=True, default="")
    carro = models.CharField(max_length=255, blank=True, default="")
    placa = models.CharField(max_length=32, blank=True, default="")
    matricula_motorista = models.CharField(max_length=255, blank=True, default="")
    nome_motorista = models.CharField(max_length=255, blank=True, default="")
    matricula_cobrador = models.CharField(max_length=255, blank=True, default="")
    nome_cobrador = models.CharField(max_length=255, blank=True, default="")
    caixa = models.CharField(max_length=64, blank=True, default="", db_index=True)
    arquivo = models.CharField(max_length=1024, blank=True, default="")
    ano = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Prefere linhas com data (metadado de Guia); orfaos Wasabi sem data ficam no fim
        ordering = ["-data_viagem", "-id"]
        verbose_name = "guia legado"
        verbose_name_plural = "guias legado"
        indexes = [
            models.Index(fields=["guia"], name="guialegado_guia_idx"),
            models.Index(fields=["arquivo"], name="guialegado_arquivo_idx"),
            models.Index(fields=["ano", "caixa"], name="guialegado_ano_caixa_idx"),
        ]

    def __str__(self):
        return self.guia or str(self.pk)


class LoteDeGuia(models.Model):
    guia = models.CharField(max_length=255)
    arquivo = models.CharField(max_length=1024, blank=True)
    data_guia = models.DateField(null=True, blank=True)
    empresa = models.CharField(max_length=255, blank=True)
    linha = models.CharField(max_length=255, blank=True)
    carro = models.CharField(max_length=255, blank=True)
    placa = models.CharField(max_length=32, blank=True)
    matricula_motorista = models.CharField(max_length=255, blank=True)
    nome_motorista = models.CharField(max_length=255, blank=True)
    # Resultado da ultima consulta ao Oracle: found, not_found, unavailable, disabled, error:...
    oracle_status = models.CharField(max_length=255, blank=True, default="")
    # Colunas ja existentes em DB_REDGED (migracao 0045). Sem estes campos no model o
    # INSERT omite a coluna e o MariaDB (modo estrito) recusa: erro 1364
    # "Field 'globus_pendente' doesn't have a default value".
    globus_pendente = models.BooleanField(default=False)
    globus_tentativas = models.PositiveSmallIntegerField(default=0)
    globus_ultima_tentativa = models.DateTimeField(null=True, blank=True)
    caixa = models.ForeignKey(
        Caixa, null=True, blank=True, on_delete=models.SET_NULL, related_name="guias_de_lote"
    )
    lote = models.ForeignKey(
        Lote, null=True, blank=True, on_delete=models.SET_NULL, related_name="guias"
    )
    status = models.ForeignKey(
        Status, null=True, blank=True, on_delete=models.SET_NULL, related_name="guias"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="guias_de_lote_criadas",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "guia do lote"
        verbose_name_plural = "guias do lote"
        indexes = [
            models.Index(fields=["-created_at"], name="loteguia_created_at_idx"),
            models.Index(fields=["data_guia"], name="loteguia_data_guia_idx"),
        ]

    def __str__(self):
        return self.guia


class StationDevice(models.Model):
    class Kind(models.TextChoices):
        SCANNER = "scanner", "Scanner"
        PRINTER = "printer", "Impressora"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="station_devices",
    )
    station_id = models.CharField(max_length=64)
    station_name = models.CharField(max_length=255, blank=True)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    device_id = models.CharField(max_length=64)
    agent_device = models.CharField(max_length=512, blank=True)
    label = models.CharField(max_length=512)
    driver = models.CharField(max_length=64, blank=True)
    connection = models.CharField(max_length=16, blank=True)
    is_default = models.BooleanField(default=False)
    dismissed = models.BooleanField(default=False)
    last_seen = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "-is_default", "label"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "station_id", "kind", "device_id"],
                name="uniq_station_device_per_user",
            )
        ]
        verbose_name = "dispositivo da estacao"
        verbose_name_plural = "dispositivos da estacao"

    def __str__(self):
        return "%s (%s)" % (self.label, self.station_name or self.station_id)


class ScanDocument(models.Model):
    class ProcessingStatus(models.TextChoices):
        PENDING = "pending", "Aguardando OCR"
        PROCESSED = "processed", "OCR concluido"
        REVIEW = "review", "Revisao manual"
        FAILED = "failed", "Falha no processamento"

    lote = models.ForeignKey(
        Lote, on_delete=models.CASCADE, related_name="documentos_digitalizados"
    )
    arquivo = models.FileField(upload_to=scan_document_upload_path)
    nome_original = models.CharField(max_length=255)
    texto_extraido = models.TextField(blank=True)
    codigo_detectado = models.CharField(max_length=255, blank=True)
    alerta_processamento = models.CharField(max_length=512, blank=True)
    status_processamento = models.CharField(
        max_length=16,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
    )
    erro_processamento = models.TextField(blank=True)
    guia_vinculada = models.ForeignKey(
        LoteDeGuia,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="documentos",
    )
    subject_folder = models.ForeignKey(
        SubjectFolder,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="scan_documents",
    )
    document_type = models.ForeignKey(
        DocumentType,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="scan_documents",
    )
    suggested_folder_name = models.CharField(max_length=255, blank=True, default="")
    suggested_document_type_codigo = models.CharField(max_length=64, blank=True, default="")
    classification_confidence = models.FloatField(null=True, blank=True)
    department_document = models.ForeignKey(
        DepartmentDocument,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="scan_sources",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="documentos_digitalizados",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["-created_at"], name="scandoc_created_at_idx"),
        ]

    def mark_processing_result(
        self, *, text="", guide_code="", barcode="", error="", warning=""
    ):
        resolved_code = (guide_code or barcode or "").strip()
        self.texto_extraido = text[:100000]
        self.codigo_detectado = resolved_code[:255]
        self.erro_processamento = error[:2000]
        self.alerta_processamento = warning[:512]
        self.processed_at = timezone.now()
        has_text = bool(str(text or "").strip())
        if error:
            self.status_processamento = self.ProcessingStatus.FAILED
        elif resolved_code:
            self.status_processamento = self.ProcessingStatus.PROCESSED
        elif has_text:
            self.status_processamento = self.ProcessingStatus.REVIEW
        else:
            self.status_processamento = self.ProcessingStatus.REVIEW
        self.save(
            update_fields=[
                "texto_extraido",
                "codigo_detectado",
                "erro_processamento",
                "alerta_processamento",
                "processed_at",
                "status_processamento",
            ]
        )


@receiver(pre_delete, sender=DepartmentDocument)
def delete_department_document_local_file(sender, instance, **kwargs):
    if instance.arquivo_local:
        instance.arquivo_local.delete(save=False)


@receiver(pre_delete, sender=ScanDocument)
def delete_scan_document_file(sender, instance, **kwargs):
    if instance.arquivo:
        instance.arquivo.delete(save=False)
