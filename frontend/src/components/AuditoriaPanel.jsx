import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ClipboardCheck, Download, Search, TriangleAlert } from "lucide-react";
import { Button } from "./ui/button.jsx";
import { Badge } from "./ui/badge.jsx";
import { Input, Select } from "./ui/input.jsx";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card.jsx";
import { EmptyState } from "./ui/empty-state.jsx";
import { Skeleton } from "./ui/skeleton.jsx";

function formatDate(value) {
  if (!value) return "—";
  try {
    return new Date(value).toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo" });
  } catch {
    return String(value);
  }
}

function levelVariant(level) {
  if (level === "error") return "danger";
  if (level === "warning") return "warning";
  return "neutral";
}

function actionVariant(action) {
  if (action === "delete" || action === "login_fail" || action === "deny") return "danger";
  if (action === "create" || action === "login" || action === "export") return "success";
  if (action === "logout") return "neutral";
  return "neutral";
}

function normalizePage(payload) {
  if (Array.isArray(payload)) {
    return { results: payload, count: payload.length, next: null };
  }
  if (payload && Array.isArray(payload.results)) {
    return {
      results: payload.results,
      count: typeof payload.count === "number" ? payload.count : payload.results.length,
      next: payload.next || null,
    };
  }
  return { results: [], count: 0, next: null };
}

const ENTITY_LABELS = {
  guia: "Guia",
  guia_lote: "Guia do lote",
  lote: "Lote",
  caixa: "Caixa",
  status: "Status",
  usuario: "Usuario",
  grupo: "Grupo",
  documento: "Documento",
  sessao: "Sessao",
  departamento: "Departamento",
  vinculo: "Vinculo",
  auditoria: "Auditoria",
  permissao: "Permissao",
  acesso: "Acesso",
  relatorio: "Relatorio",
};

const KIND_CHIPS = [
  { value: "all", label: "Tudo" },
  { value: "access", label: "Acesso" },
  { value: "crud", label: "CRUD" },
  { value: "error", label: "Erro" },
];

function todayIso() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Sao_Paulo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const get = (type) => parts.find((part) => part.type === type)?.value;
  return `${get("year")}-${get("month")}-${get("day")}`;
}

function daysAgoIso(days) {
  const base = new Date();
  base.setDate(base.getDate() - days);
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Sao_Paulo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(base);
  const get = (type) => parts.find((part) => part.type === type)?.value;
  return `${get("year")}-${get("month")}-${get("day")}`;
}

function defaultFieldFilters() {
  return {
    username: "",
    entityType: "",
    q: "",
    dataInicial: daysAgoIso(6),
    dataFinal: todayIso(),
  };
}

function validatePeriod(dataInicial, dataFinal) {
  if (!dataInicial || !dataFinal) {
    return "Informe as datas De e Ate.";
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dataInicial) || !/^\d{4}-\d{2}-\d{2}$/.test(dataFinal)) {
    return "Datas invalidas. Use o seletor de data.";
  }
  if (dataFinal < dataInicial) {
    return "A data final nao pode ser anterior a inicial.";
  }
  return "";
}

function buildBaseParams(filters, includeLogout, kind) {
  const { username, entityType, q, dataInicial, dataFinal } = filters;
  const params = new URLSearchParams();
  if (dataInicial) params.set("data_inicial", dataInicial);
  if (dataFinal) params.set("data_final", dataFinal);
  if (username.trim()) params.set("username", username.trim());
  if (includeLogout) params.set("include_logout", "1");
  if (kind === "access" || kind === "crud") params.set("kind", kind);
  if (entityType && kind !== "access") params.set("entity_type", entityType);
  if (q.trim()) params.set("q", q.trim());
  return params;
}

async function downloadAuditTxt(filters, includeLogout, kind) {
  const params = buildBaseParams(filters, includeLogout, kind);
  if (!params.get("data_inicial") && !params.get("data_final")) {
    params.set("data", todayIso());
  }
  const response = await fetch(`/api/activity-logs/export/?${params.toString()}`, {
    credentials: "same-origin",
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = typeof body.detail === "string"
      ? body.detail
      : body.data_final
        ? [].concat(body.data_final).join(" ")
        : body.data_inicial
          ? [].concat(body.data_inicial).join(" ")
          : body.data
            ? [].concat(body.data).join(" ")
            : "Nao foi possivel baixar o arquivo.";
    throw new Error(detail);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  const match = /filename="?([^"]+)"?/.exec(disposition);
  const filename = match?.[1] || `auditoria-${filters.dataInicial || todayIso()}.txt`;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export function AuditoriaPanel({ api }) {
  const [kind, setKind] = useState("all");
  const [includeLogout, setIncludeLogout] = useState(false);
  const [draft, setDraft] = useState(() => defaultFieldFilters());
  const [applied, setApplied] = useState(() => defaultFieldFilters());
  const [rows, setRows] = useState([]);
  const [errorRows, setErrorRows] = useState([]);
  const [activityTotal, setActivityTotal] = useState(0);
  const [errorTotal, setErrorTotal] = useState(0);
  const [activityNextPage, setActivityNextPage] = useState(null);
  const [errorNextPage, setErrorNextPage] = useState(null);
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [filterHint, setFilterHint] = useState("");
  const [busyExport, setBusyExport] = useState(false);
  const [exportMessage, setExportMessage] = useState("");
  const [expanded, setExpanded] = useState(() => new Set());
  const requestId = useRef(0);

  const loadWith = useCallback(async (filters, nextKind = kind, nextIncludeLogout = includeLogout, options = {}) => {
    const {
      appendActivity = false,
      appendErrors = false,
      activityPage = 1,
      errorPage = 1,
    } = options;
    const append = appendActivity || appendErrors;
    const periodError = validatePeriod(filters.dataInicial, filters.dataFinal);
    if (periodError) {
      setFilterHint(periodError);
      setError("");
      setLoading(false);
      setSummary(null);
      setRows([]);
      setErrorRows([]);
      return;
    }
    setFilterHint("");
    const req = ++requestId.current;
    if (append) setLoadingMore(true);
    else setLoading(true);
    setError("");
    try {
      const base = buildBaseParams(filters, nextIncludeLogout, nextKind);
      const wantsActivity = nextKind === "all" || nextKind === "access" || nextKind === "crud";
      const wantsErrors = nextKind === "all" || nextKind === "error";
      const fetchActivity = wantsActivity && (!append || appendActivity);
      const fetchErrors = wantsErrors && (!append || appendErrors);
      const fetchSummary = !append;

      const activityParams = new URLSearchParams(base);
      activityParams.set("page", String(activityPage));
      activityParams.set("page_size", "50");

      const errorParams = new URLSearchParams();
      if (filters.dataInicial) errorParams.set("data_inicial", filters.dataInicial);
      if (filters.dataFinal) errorParams.set("data_final", filters.dataFinal);
      if (filters.q.trim()) errorParams.set("q", filters.q.trim());
      if (filters.username.trim()) errorParams.set("username", filters.username.trim());
      errorParams.set("page", String(errorPage));
      errorParams.set("page_size", "50");

      const settled = await Promise.allSettled([
        fetchSummary ? api(`activity-logs/summary/?${base.toString()}`) : Promise.resolve(null),
        fetchActivity ? api(`activity-logs/?${activityParams.toString()}`) : Promise.resolve(null),
        fetchErrors ? api(`app-error-logs/?${errorParams.toString()}`) : Promise.resolve(null),
      ]);
      if (req !== requestId.current) return;

      const [summaryResult, activityResult, errorsResult] = settled;
      if (fetchSummary) {
        if (summaryResult.status === "fulfilled") setSummary(summaryResult.value || null);
        else setSummary(null);
      }

      const activityFailed = fetchActivity && activityResult.status === "rejected";
      const errorsFailed = fetchErrors && errorsResult.status === "rejected";
      if (activityFailed && (!fetchErrors || errorsFailed)) {
        throw activityResult.reason || new Error("Nao foi possivel carregar as atividades.");
      }
      if (errorsFailed && !fetchActivity) {
        throw errorsResult.reason || new Error("Nao foi possivel carregar os erros.");
      }

      if (fetchActivity && activityResult.status === "fulfilled") {
        const activityPageData = normalizePage(activityResult.value);
        setRows((current) => (appendActivity ? [...current, ...activityPageData.results] : activityPageData.results));
        setActivityTotal(activityPageData.count);
        setActivityNextPage(activityPageData.next ? activityPage + 1 : null);
      } else if (!append) {
        setRows([]);
        setActivityTotal(0);
        setActivityNextPage(null);
      }

      if (fetchErrors && errorsResult.status === "fulfilled") {
        const errorPageData = normalizePage(errorsResult.value);
        setErrorRows((current) => (appendErrors ? [...current, ...errorPageData.results] : errorPageData.results));
        setErrorTotal(errorPageData.count);
        setErrorNextPage(errorPageData.next ? errorPage + 1 : null);
      } else if (!append) {
        setErrorRows([]);
        setErrorTotal(0);
        setErrorNextPage(null);
      }

      if (activityFailed || errorsFailed) {
        const reason = (activityFailed ? activityResult.reason : errorsResult.reason);
        setError(reason?.message || "Parte da auditoria nao carregou; veja o que foi possivel listar.");
      }
    } catch (reason) {
      if (req !== requestId.current) return;
      setError(reason.message || "Falha ao consultar a auditoria.");
      if (!append) {
        setRows([]);
        setErrorRows([]);
        setSummary(null);
        setActivityTotal(0);
        setErrorTotal(0);
        setActivityNextPage(null);
        setErrorNextPage(null);
      }
    } finally {
      if (req === requestId.current) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [api, kind, includeLogout]);

  useEffect(() => {
    loadWith(applied, kind, includeLogout);
  }, [kind, includeLogout]); // eslint-disable-line react-hooks/exhaustive-deps -- Buscar chama loadWith; chips recarregam aqui

  function applySearch(event) {
    event?.preventDefault?.();
    const next = {
      username: draft.username,
      entityType: draft.entityType,
      q: draft.q,
      dataInicial: draft.dataInicial,
      dataFinal: draft.dataFinal,
    };
    const periodError = validatePeriod(next.dataInicial, next.dataFinal);
    if (periodError) {
      setFilterHint(periodError);
      return;
    }
    setApplied(next);
    setExpanded(new Set());
    loadWith(next, kind, includeLogout);
  }

  function clearFilters() {
    const next = defaultFieldFilters();
    setKind("all");
    setIncludeLogout(false);
    setDraft(next);
    setApplied(next);
    setFilterHint("");
    setExportMessage("");
    setExpanded(new Set());
    loadWith(next, "all", false);
  }

  function patchDraft(field, value) {
    setDraft((current) => ({ ...current, [field]: value }));
  }

  async function handleExport() {
    setExportMessage("");
    const periodError = validatePeriod(applied.dataInicial, applied.dataFinal);
    if (periodError) {
      setExportMessage(periodError);
      return;
    }
    setBusyExport(true);
    try {
      await downloadAuditTxt(applied, includeLogout, kind);
      setExportMessage("Download iniciado. A exportacao tambem entra na timeline.");
      loadWith(applied, kind, includeLogout);
    } catch (reason) {
      setExportMessage(reason.message || "Falha no download.");
    } finally {
      setBusyExport(false);
    }
  }

  function toggleExpand(key) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  const showActivity = kind === "all" || kind === "access" || kind === "crud";
  const showErrors = kind === "all" || kind === "error";
  const queryFailed = Boolean(error) && !rows.length && !errorRows.length && !loading;

  return (
    <div className="animate-fade-up space-y-6">
      <div>
        <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Administracao</p>
        <h1 className="text-2xl font-semibold text-foreground">Auditoria</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Acessos, CRUD e erros. Padrao: ultimos 7 dias (America/Sao_Paulo). Logout fora do total ate incluir.
          Qualquer intervalo e aceito — 7 dias nao e limite.
        </p>
      </div>

      {summary ? (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Card>
            <CardContent className="py-4">
              <p className="text-xs uppercase tracking-wide text-muted-foreground">Logins</p>
              <p className="text-2xl font-semibold text-foreground">{summary.logins ?? 0}</p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="py-4">
              <p className="text-xs uppercase tracking-wide text-muted-foreground">Falhas</p>
              <p className="text-2xl font-semibold text-danger">{summary.login_fails ?? 0}</p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="py-4">
              <p className="text-xs uppercase tracking-wide text-muted-foreground">Exclusoes</p>
              <p className="text-2xl font-semibold text-foreground">{summary.deletes ?? 0}</p>
            </CardContent>
          </Card>
          <Card>
            <CardContent className="py-4">
              <p className="text-xs uppercase tracking-wide text-muted-foreground">Total (filtro)</p>
              <p className="text-2xl font-semibold text-foreground">{summary.total ?? 0}</p>
            </CardContent>
          </Card>
        </div>
      ) : null}

      <Card>
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-3">
          <CardTitle>Filtros</CardTitle>
          <Button onClick={clearFilters} size="sm" type="button" variant="ghost">Limpar</Button>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2">
            {KIND_CHIPS.map((chip) => (
              <Button
                key={chip.value}
                onClick={() => setKind(chip.value)}
                size="sm"
                type="button"
                variant={kind === chip.value ? "default" : "outline"}
              >
                {chip.label}
              </Button>
            ))}
            <Button
              onClick={() => setIncludeLogout((current) => !current)}
              size="sm"
              type="button"
              variant={includeLogout ? "default" : "outline"}
            >
              Incluir logout
            </Button>
          </div>
          <form className="space-y-4" onSubmit={applySearch}>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <label className="block space-y-1 text-sm font-medium">
                De
                <Input
                  onChange={(event) => patchDraft("dataInicial", event.target.value)}
                  type="date"
                  value={draft.dataInicial}
                />
              </label>
              <label className="block space-y-1 text-sm font-medium">
                Ate
                <Input
                  onChange={(event) => patchDraft("dataFinal", event.target.value)}
                  type="date"
                  value={draft.dataFinal}
                />
              </label>
              <label className="block space-y-1 text-sm font-medium">
                Tipo
                <Select
                  onChange={(event) => patchDraft("entityType", event.target.value)}
                  value={draft.entityType}
                >
                  <option value="">Todos</option>
                  {Object.entries(ENTITY_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </Select>
              </label>
              <label className="block space-y-1 text-sm font-medium">
                Usuario
                <Input
                  onChange={(event) => patchDraft("username", event.target.value)}
                  placeholder="parte do login"
                  value={draft.username}
                />
              </label>
              <label className="block space-y-1 text-sm font-medium">
                Busca
                <Input
                  onChange={(event) => patchDraft("q", event.target.value)}
                  placeholder="Guia, lote, mensagem..."
                  value={draft.q}
                />
              </label>
            </div>
            {filterHint ? (
              <p className="text-sm text-danger" role="alert">{filterHint}</p>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" type="submit" variant="accent">
                <Search aria-hidden="true" size={14} /> Buscar
              </Button>
              <Button disabled={busyExport} onClick={handleExport} size="sm" type="button" variant="outline">
                <Download aria-hidden="true" size={14} />
                {busyExport ? "Gerando..." : "Baixar .txt do periodo"}
              </Button>
              {exportMessage ? <span className="text-sm text-muted-foreground">{exportMessage}</span> : null}
            </div>
          </form>
        </CardContent>
      </Card>

      {queryFailed ? (
        <EmptyState description="Verifique a conexao e tente novamente." icon={ClipboardCheck} title={error} tone="danger">
          <Button onClick={() => loadWith(applied, kind, includeLogout)} size="sm" type="button" variant="outline">
            Tentar novamente
          </Button>
        </EmptyState>
      ) : loading ? (
        <div aria-busy="true" className="space-y-3">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      ) : (
        <div className="space-y-4">
          {error ? (
            <p className="rounded-xl border border-warning-border bg-warning-soft px-3 py-2 text-sm text-warning" role="status">
              {error}
            </p>
          ) : null}
          {showActivity ? (
            <Card>
              <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
                <CardTitle>Timeline</CardTitle>
                <span className="text-xs text-muted-foreground">{activityTotal} evento(s)</span>
              </CardHeader>
              <CardContent>
                {rows.length === 0 ? (
                  <EmptyState
                    description="Nao ha registros para este filtro. Amplie o periodo ou limpe Usuario/Busca."
                    icon={ClipboardCheck}
                    title="Nenhum evento neste filtro"
                  />
                ) : (
                  <>
                    <ul className="divide-y divide-border rounded-xl border border-border">
                      {rows.map((row) => {
                        const key = `a-${row.id}`;
                        const open = expanded.has(key);
                        const hasDetail = Boolean(row.detail);
                        return (
                          <li className="px-3 py-2.5 text-sm" key={key}>
                            <button
                              className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 text-left"
                              onClick={() => hasDetail && toggleExpand(key)}
                              type="button"
                              disabled={!hasDetail}
                            >
                              <span className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(row.created_at)}</span>
                              <Badge variant={actionVariant(row.action)}>{row.action_label || row.action}</Badge>
                              <span className="text-xs text-muted-foreground">{ENTITY_LABELS[row.entity_type] || row.entity_type}</span>
                              <span className="font-medium text-foreground">{row.entity_label || row.entity_id || "—"}</span>
                              <span className="text-xs text-muted-foreground">· {row.actor_username || "sistema"}</span>
                              {hasDetail ? (
                                <ChevronDown
                                  aria-hidden="true"
                                  className={`ml-auto text-muted-foreground transition ${open ? "rotate-180" : ""}`}
                                  size={14}
                                />
                              ) : null}
                            </button>
                            {open && hasDetail ? (
                              <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-muted p-3 text-xs text-foreground/90">
                                {row.detail}
                              </pre>
                            ) : null}
                          </li>
                        );
                      })}
                    </ul>
                    {activityNextPage ? (
                      <div className="mt-3 flex justify-center">
                        <Button
                          disabled={loadingMore}
                          onClick={() => loadWith(applied, kind, includeLogout, { appendActivity: true, activityPage: activityNextPage })}
                          size="sm"
                          type="button"
                          variant="outline"
                        >
                          {loadingMore ? "Carregando..." : "Carregar mais eventos"}
                        </Button>
                      </div>
                    ) : null}
                  </>
                )}
              </CardContent>
            </Card>
          ) : null}

          {showErrors ? (
            <Card>
              <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-2">
                  <TriangleAlert aria-hidden="true" size={16} /> Erros
                </CardTitle>
                <span className="text-xs text-muted-foreground">{errorTotal} registro(s)</span>
              </CardHeader>
              <CardContent>
                {errorRows.length === 0 ? (
                  <EmptyState
                    description="Nenhum erro no periodo/filtro selecionado."
                    icon={TriangleAlert}
                    title="Nenhum erro registrado"
                  />
                ) : (
                  <>
                    <ul className="divide-y divide-border rounded-xl border border-border">
                      {errorRows.map((row) => {
                        const key = `e-${row.id}`;
                        const open = expanded.has(key);
                        return (
                          <li className="px-3 py-2.5" key={key}>
                            <button
                              className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 text-left"
                              onClick={() => toggleExpand(key)}
                              type="button"
                            >
                              <span className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(row.created_at)}</span>
                              <Badge variant={levelVariant(row.level)}>{row.level}</Badge>
                              <span className="text-xs text-muted-foreground">{row.source}</span>
                              {row.username ? <span className="text-xs text-muted-foreground">{row.username}</span> : null}
                              <span className="min-w-0 flex-1 text-sm font-medium text-foreground">{row.message}</span>
                              <ChevronDown
                                aria-hidden="true"
                                className={`text-muted-foreground transition ${open ? "rotate-180" : ""}`}
                                size={14}
                              />
                            </button>
                            {open && row.detail ? (
                              <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-muted p-3 text-xs text-foreground/90">
                                {row.detail}
                              </pre>
                            ) : null}
                          </li>
                        );
                      })}
                    </ul>
                    {errorNextPage ? (
                      <div className="mt-3 flex justify-center">
                        <Button
                          disabled={loadingMore}
                          onClick={() => loadWith(applied, kind, includeLogout, { appendErrors: true, errorPage: errorNextPage })}
                          size="sm"
                          type="button"
                          variant="outline"
                        >
                          {loadingMore ? "Carregando..." : "Carregar mais erros"}
                        </Button>
                      </div>
                    ) : null}
                  </>
                )}
              </CardContent>
            </Card>
          ) : null}
        </div>
      )}
    </div>
  );
}
