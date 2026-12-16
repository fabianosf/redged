import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  BarChart3,
  Building2,
  Boxes,
  CheckCircle2,
  ClipboardCheck,
  CircleDot,
  Clock,
  TriangleAlert,
  XCircle,
  FileText,
  FileUp,
  Eye,
  EyeOff,
  LayoutDashboard,
  LogOut,
  Package,
  Pencil,
  Search,
  ShieldCheck,
  Plug,
  Moon,
  Sun,
  Trash2,
  Users,
  Printer,
  Settings,
  Download,
  Files,
  TrendingUp,
  TrendingDown,
  ScanLine,
  AlertTriangle,
  Lock,
} from "lucide-react";
import { Button, buttonVariants } from "./components/ui/button.jsx";
import { Badge, statusVariant } from "./components/ui/badge.jsx";
import { Input, Select, Textarea, fieldClass as baseFieldClass } from "./components/ui/input.jsx";
import { Label } from "./components/ui/label.jsx";
import { Skeleton } from "./components/ui/skeleton.jsx";
import { EmptyState } from "./components/ui/empty-state.jsx";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./components/ui/table.jsx";
import { NumberTicker } from "./components/magicui/number-ticker.jsx";
import { MiniHorizontalBarChart } from "./components/ui/mini-bar-chart.jsx";
import { ReportAreaChart } from "./components/ui/report-area-chart.jsx";
import { useConfirm } from "./lib/confirm.jsx";
import {
  AGENT_DEVICE_PREFIX,
  agentScan,
  agentScanBatch,
  agentPrint,
  checkAgent,
  ensureAgentAuthorized,
  fetchPdfAsBase64,
  getAgentToken,
  listAgentDevices,
  listAgentPrinters,
  pageToFile,
  pickAgentPrinter,
  readCachedAgentDevices,
  resolveAgentUrl,
  setAgentToken,
  writeCachedAgentDevices,
  stripAgentPrefix,
  toUnifiedAgentDevices,
} from "./lib/scanAgent.js";
import { printPdfUrl } from "./lib/localPrint.js";
import { StationDevicePrompt } from "./components/LocalStationOnboarding.jsx";
import { SettingsPanel } from "./components/SettingsPanel.jsx";
import { DepartmentsPanel } from "./components/DepartmentsPanel.jsx";
import { AuditoriaPanel } from "./components/AuditoriaPanel.jsx";
import { fetchAgentServerConfig } from "./lib/stationDevices.js";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "./components/ui/card.jsx";

const inputClass = baseFieldClass;

/** Guia operacional (servido pelo nginx em producao). */
const ZERO_INSTALL_GUIDE_HREF = "/docs/CONFIGURAR_IMPRESSORA_ESTACAO.md";
const ORACLE_WASABI_FLOW_HREF = "/docs/FLUXO_ORACLE_WASABI.md";

const sections = {
  lotes: { label: "Lotes", endpoint: "lotes", icon: Package, description: "Organize e acompanhe os lotes do acervo." },
  digitalizacao: { label: "Digitalizacao e arquivos", endpoint: "documentos", icon: FileUp, description: "Digitalize, envie documentos e revise os dados reconhecidos." },
  configuracoes: { label: "Configuracoes", endpoint: null, icon: Settings, description: "Agente local neste posto e visao do sistema." },
  relatorios: { label: "Relatorios", endpoint: "relatorios", icon: BarChart3, description: "Acompanhe indicadores e exporte os registros locais." },
  "guias-do-lote": { label: "Guias", endpoint: "guias-do-lote", icon: ClipboardCheck, description: "Pesquise por guia ou por lote, confira e atualize o status." },
  caixas: { label: "Caixas", endpoint: "caixas", icon: Boxes, description: "Consulte a localizacao fisica do acervo." },
  guias: { label: "Guias", endpoint: "guias", icon: FileText, description: "Pesquise por guia ou por lote e mantenha os dados." },
  "guias-oracle": {
    label: "Guias",
    endpoint: "guias/buscar",
    icon: FileText,
    description: "Consulte guias no RedGED (DB_REDGED) e abra o PDF no Wasabi.",
  },
  "guia-legado": {
    label: "Guias legado",
    endpoint: "guias-legado",
    icon: Archive,
    description: "Consulte as guias legadas (PDF no Wasabi) por numero, caixa ou arquivo.",
    path: "/guia_legado",
  },
  status: { label: "Status", endpoint: "status", icon: CircleDot, adminOnly: true, description: "Governanca dos status da conferencia em lote: cores, uso e fluxo ate o envio." },
  departamentos: { label: "Departamentos", endpoint: "departments", icon: Building2, adminOnly: true, description: "Setores, quem pertence a cada um e o papel de cada pessoa." },
  usuarios: { label: "Usuários", endpoint: "usuarios", icon: Users, adminOnly: true, description: "Gerencie contas e permissoes de acesso." },
  grupos: { label: "Grupos", endpoint: "grupos", icon: ShieldCheck, adminOnly: true, description: "Organize os grupos de permissao." },
  integracao: { label: "Integracao", endpoint: "integracao", icon: Plug, adminOnly: true, description: "Status das conexoes e scanner padrao." },
  auditoria: { label: "Auditoria", endpoint: null, icon: ClipboardCheck, adminOnly: true, description: "Atividades (criar/editar/apagar) e logs de erro do aplicativo." },
};

/** Agrupamento visual da navegacao (nao altera as secoes nem as rotas). */
const navGroups = [
  { label: "Operação", keys: ["lotes", "digitalizacao", "configuracoes", "caixas", "guias" /* "guia-legado" */] },
  { label: "Análise", keys: ["relatorios"] },
  { label: "Administração", keys: ["status", "departamentos", "usuarios", "grupos", "integracao", "auditoria"] },
];

const MODULE_PERM_DEFAULTS = [
  { module: "guias", label: "Guias", can_read: false, can_write: false, can_execute: false },
  { module: "guias_lote", label: "Guia do lote", can_read: false, can_write: false, can_execute: false },
  { module: "guias_legado", label: "Guias legado", can_read: false, can_write: false, can_execute: false },
  { module: "lotes", label: "Lotes", can_read: false, can_write: false, can_execute: false },
  { module: "caixas", label: "Caixas", can_read: false, can_write: false, can_execute: false },
  { module: "digitalizacao", label: "Digitalizacao", can_read: false, can_write: false, can_execute: false },
  { module: "conferencia", label: "Conferencia", can_read: false, can_write: false, can_execute: false },
  { module: "relatorios", label: "Relatorios", can_read: false, can_write: false, can_execute: false },
  { module: "admin", label: "Administracao", can_read: false, can_write: false, can_execute: false },
];

function sectionFromPathname(pathname = window.location.pathname) {
  const clean = String(pathname || "").replace(/\/+$/, "") || "/";
  if (clean === "/guia_legado") return "guia-legado";
  return null;
}

function pathForSection(sectionKey) {
  return sections[sectionKey]?.path || "/";
}

function normalizeModulePermissions(list, locked = false) {
  const byModule = Object.fromEntries((list || []).map((item) => [item.module, item]));
  return MODULE_PERM_DEFAULTS.map((base) => {
    const row = byModule[base.module] || base;
    if (locked) {
      return { ...base, label: row.label || base.label, can_read: true, can_write: true, can_execute: true };
    }
    return {
      module: base.module,
      label: row.label || base.label,
      can_read: Boolean(row.can_read),
      can_write: Boolean(row.can_write),
      can_execute: Boolean(row.can_execute),
    };
  });
}

/** Matriz de checkboxes: modulo x Ler / Modificar / Executar. */
function GroupPermissionMatrix({ value, onChange, locked }) {
  const rows = value?.length ? value : normalizeModulePermissions([], locked);

  function toggle(module, field) {
    if (locked) return;
    onChange(
      rows.map((row) => {
        if (row.module !== module) return row;
        const next = { ...row, [field]: !row[field] };
        if ((field === "can_write" || field === "can_execute") && next[field]) {
          next.can_read = true;
        }
        if (field === "can_read" && !next.can_read) {
          next.can_write = false;
          next.can_execute = false;
        }
        return next;
      }),
    );
  }

  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-foreground">Permissoes por modulo</legend>
      <p className="text-xs text-muted-foreground">
        Ler = ver; Modificar = criar/editar/apagar; Executar = digitalizar, enviar PDF, conferir.
        {locked ? " Grupo Administradores tem acesso total (travado)." : ""}
      </p>
      <div className="overflow-x-auto rounded-xl border border-border">
        <table className="min-w-full text-sm">
          <thead className="bg-muted/60 text-left text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Modulo</th>
              <th className="px-3 py-2 font-medium">Ler</th>
              <th className="px-3 py-2 font-medium">Modificar</th>
              <th className="px-3 py-2 font-medium">Executar</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row) => (
              <tr key={row.module}>
                <td className="px-3 py-2 font-medium text-foreground">{row.label}</td>
                {["can_read", "can_write", "can_execute"].map((field) => (
                  <td className="px-3 py-2" key={field}>
                    <input
                      checked={Boolean(row[field])}
                      className="h-4 w-4 accent-primary-strong"
                      disabled={locked}
                      onChange={() => toggle(row.module, field)}
                      type="checkbox"
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </fieldset>
  );
}

function ThemeToggle({ theme, onToggle, className = "", onDarkSurface = false }) {
  const Icon = theme === "dark" ? Sun : Moon;
  const label = theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro";
  return (
    <Button
      aria-label={label}
      className={`h-9 w-9 ${onDarkSurface ? "border-white/20 bg-white/10 text-white hover:bg-white/15 hover:text-white" : "text-muted-foreground"} ${className}`}
      onClick={onToggle}
      size="icon"
      title={label}
      type="button"
      variant="outline"
    >
      <Icon aria-hidden="true" size={17} />
    </Button>
  );
}

function PageHeader({ eyebrow, title, description, icon: Icon, actions, className = "" }) {
  return (
    <header className={`editorial-page-header flex flex-col justify-between gap-4 sm:flex-row sm:items-end ${className}`}>
      <div className="flex min-w-0 items-start gap-3">
        {Icon ? (
          <span className="editorial-icon-mark mt-0.5">
            <Icon aria-hidden="true" size={14} strokeWidth={2} />
          </span>
        ) : null}
        <div className="min-w-0">
          {eyebrow ? <p className="editorial-eyebrow">{eyebrow}</p> : null}
          <h2 className="mt-0.5 font-display text-xl font-semibold tracking-tight text-foreground sm:text-[1.4rem]">{title}</h2>
          {description ? <p className="mt-1 max-w-xl text-pretty text-sm leading-relaxed text-muted-foreground">{description}</p> : null}
        </div>
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

const SCANNER_DEVICE_STORAGE_KEY = "redged.scannerDevice";
const SCANNER_LOCAL_TIMEOUT_MS = 45000;

function scannerInterfaceLabel(scanner) {
  const driver = (scanner.interface || scanner.driver || "").toLowerCase();
  if (driver === "twain") return " (TWAIN)";
  if (driver === "wia") return " (WIA)";
  const iface = (scanner.interface || scanner.driver || "").toUpperCase();
  return iface ? ` (${iface})` : "";
}

function isLocalPrinterScanner(scanner) {
  if (!scanner) return false;
  if (scanner.source === "network" || scanner.location === "network") return false;
  const driver = (scanner.interface || scanner.driver || "").toLowerCase();
  return driver !== "escl";
}

// Ordem de exibicao: scanner deste computador, depois o ligado ao servidor.
const SCANNER_LOCATION_ORDER = ["workstation", "server_usb"];

const SCANNER_LOCATIONS = {
  workstation: {
    label: "Neste computador",
    group: "Scanner local da impressora",
    variant: "brand",
    hint: "Digitalizacao pelo scanner local deste computador.",
  },
  server_usb: {
    label: "Servidor",
    group: "Scanner local no servidor",
    variant: "info",
    hint: "Scanner USB ligado a maquina do servidor.",
  },
};

function scannerLocation(scanner) {
  if (scanner.location && SCANNER_LOCATIONS[scanner.location]) return scanner.location;
  return "server_usb";
}

function scannerCapabilityHint(scanner) {
  const caps = scanner.capabilities;
  if (!caps) return "";
  const parts = [];
  if (caps.adf === true) parts.push(caps.duplex ? "ADF duplex" : "ADF");
  if (caps.adf === false) parts.push("sem ADF");
  if (caps.resolutions?.length) parts.push(`${caps.resolutions[0]}-${caps.resolutions[caps.resolutions.length - 1]} dpi`);
  return parts.join(" · ");
}

function groupScannersByLocation(scanners) {
  return SCANNER_LOCATION_ORDER
    .map((key) => ({ key, items: scanners.filter((item) => scannerLocation(item) === key) }))
    .filter((group) => group.items.length);
}

function scannerModelKey(scanner) {
  return String(scanner.model || scanner.description || "")
    .toLowerCase()
    .replace(/\([^)]*\)/g, " ")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

// TWAIN costuma ser o mais completo (ADF/duplex); WIA e o fallback.
function scannerInterfaceRank(scanner) {
  const driver = (scanner.interface || scanner.driver || "").toLowerCase();
  if (driver === "twain") return 0;
  if (driver === "wia") return 1;
  return 2;
}

/** Colapsa o mesmo equipamento exposto por mais de um driver (ex.: TWAIN + WIA). */
function dedupeScanners(scanners) {
  const chosen = new Map();
  for (const item of scanners) {
    const key = scannerModelKey(item);
    if (!key) {
      chosen.set(item.device, item);
      continue;
    }
    const mapKey = `${scannerLocation(item)}|${key}`;
    const current = chosen.get(mapKey);
    if (!current || scannerInterfaceRank(item) < scannerInterfaceRank(current)) {
      chosen.set(mapKey, item);
    }
  }
  const collapsed = scanners.filter((item) => [...chosen.values()].includes(item));
  const workstationKeys = new Set(
    collapsed
      .filter((item) => scannerLocation(item) === "workstation")
      .map((item) => scannerModelKey(item))
      .filter(Boolean),
  );
  return collapsed.filter((item) => {
    if (scannerLocation(item) !== "server_usb") return true;
    const key = scannerModelKey(item);
    return !key || !workstationKeys.has(key);
  });
}

function pickScannerDevice(devices, preferred, current) {
  let stored = "";
  try {
    stored = localStorage.getItem(SCANNER_DEVICE_STORAGE_KEY) || "";
  } catch {
    stored = "";
  }
  // Escolha atual/salva > scanner deste computador (agente online) > padrao do servidor > primeiro.
  const workstation = devices.find((item) => scannerLocation(item) === "workstation")?.device;
  const candidates = [current, stored, workstation, preferred].filter(Boolean);
  for (const id of candidates) {
    if (devices.some((item) => item.device === id)) return id;
  }
  return devices[0]?.device || "";
}

/** Lista exibida ao operador: somente o scanner local da impressora. */
function visibleScannerList(scanners) {
  const local = scanners.filter(isLocalPrinterScanner);
  return groupScannersByLocation(dedupeScanners(local)).flatMap((group) => group.items);
}

function scannerCountMessage(count) {
  if (!count) return "";
  const noun = count === 1 ? "dispositivo encontrado" : "dispositivos encontrados";
  return `${count} ${noun} — escolha qual usar para digitalizar.`;
}

function OracleWasabiFlowNote({ wasabi, className = "" }) {
  const wasabiOn = wasabi?.enabled && wasabi?.configured;
  return (
    <p className={`text-pretty text-xs text-muted-foreground ${className}`.trim()} role="note">
      Fluxo: digitalizar ou enviar PDF → <strong>Processar</strong> / registrar guia (Oracle/Globus preenche os
      dados) → guia <strong>Registrada</strong> → <strong>Enviar lote</strong>
      {wasabiOn ? (
        <>
          {" "}
          (envia o PDF ao Wasabi e grava na base definitiva)
        </>
      ) : (
        <> (grava na base definitiva)</>
      )}
      .{" "}
      <a
        className="font-medium text-primary-strong underline hover:text-primary-hover"
        href={ORACLE_WASABI_FLOW_HREF}
        rel="noopener noreferrer"
        target="_blank"
      >
        Ver fluxo completo
      </a>
      .
    </p>
  );
}

function ZeroInstallDeviceNote({ className = "" }) {
  return (
    <p className={`text-pretty text-xs text-muted-foreground ${className}`.trim()} role="note">
      Modo web sem instalacao neste PC: ao clicar <strong>Imprimir</strong>, o Windows ou Linux lista as impressoras
      desta maquina no dialogo do sistema — como no LibreOffice. Scanner USB neste PC: digitalize com o app da
      fabricante (ou Windows Scan) e use <strong>Enviar arquivo</strong> abaixo.{" "}
      <a
        className="font-medium text-primary-strong underline hover:text-primary-hover"
        href={ZERO_INSTALL_GUIDE_HREF}
        rel="noopener noreferrer"
        target="_blank"
      >
        Guia de impressora e estacao
      </a>
      .
    </p>
  );
}

function ScannerInstallHelp({ zeroInstall = false }) {
  if (zeroInstall) {
    return (
      <details className="text-sm text-muted-foreground">
        <summary className="cursor-pointer text-xs font-medium text-foreground/80">Scanner USB neste PC?</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-relaxed">
          <li>Sem agente local, o navegador nao acessa o scanner USB — envie PDF ou imagem abaixo.</li>
          <li>Ou use scanner no servidor ou na rede, se o administrador configurou.</li>
          <li>
            Para digitalizar direto no site neste PC, o administrador pode ativar o agente (
            <code className="text-[0.7rem]">REDGED_AGENT_ENABLED=1</code>
            ).{" "}
            <a
              className="font-medium text-primary-strong underline hover:text-primary-hover"
              href={ZERO_INSTALL_GUIDE_HREF}
              rel="noopener noreferrer"
              target="_blank"
            >
              Detalhes no guia
            </a>
            .
          </li>
        </ul>
      </details>
    );
  }
  return (
    <details className="text-sm text-muted-foreground">
      <summary className="cursor-pointer text-xs font-medium text-foreground/80">Scanner nao aparece?</summary>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-relaxed">
        <li>
          Driver TWAIN ou WIA e o{" "}
          <a className="font-medium text-primary-strong underline hover:text-primary-hover" href="https://www.naps2.com/" rel="noreferrer" target="_blank">
            NAPS2
          </a>
          . A impressora precisa aparecer no NAPS2.
        </li>
        <li>Impressora neste PC e servidor em outra maquina: instale o agente local.</li>
        <li>Sem scanner, envie o PDF ou a imagem abaixo.</li>
      </ul>
    </details>
  );
}

function AgentBanner({ status, info, serverAgent, agentUrl, deviceCount, tokenDraft, onTokenDraft, onSaveToken, onRetry, busy }) {
  if (serverAgent?.enabled === false) return null;
  if (status === "online") {
    return (
      <p className="flex flex-wrap items-center gap-2 text-xs text-success" role="status">
        <Badge variant="success">Neste computador</Badge>
        <span>
          {deviceCount} scanner{deviceCount === 1 ? "" : "s"} · {info?.station_name || "estacao"} · agente v
          {info?.version || "?"}
        </span>
      </p>
    );
  }
  if (status === "unauthorized") {
    return (
      <form className="space-y-2 rounded-xl border border-warning-border bg-warning-soft px-3 py-2.5 text-sm text-warning" onSubmit={onSaveToken}>
        <p className="font-medium">
          Agente local em {agentUrl}. Clique em parear ou informe o token manualmente.
        </p>
        <div className="flex flex-col gap-2 sm:flex-row">
          <Input autoComplete="off" onChange={(event) => onTokenDraft(event.target.value)} placeholder="Token (opcional)" type="password" value={tokenDraft} />
          <Button disabled={busy} onClick={onRetry} type="button" variant="outline">Parear automaticamente</Button>
          <Button disabled={!tokenDraft.trim() || busy} type="submit">Salvar token</Button>
        </div>
      </form>
    );
  }
  if (status === "checking") return null;
  const installHref = serverAgent?.install_windows_url || serverAgent?.download_url;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-muted-foreground" role="status">
      <span>Agente deste computador nao detectado.</span>
      {installHref ? (
        <a className="font-medium text-primary-strong underline" href={installHref} rel="noreferrer" target="_blank">
          Instalar agente
        </a>
      ) : null}
      <Button disabled={busy} onClick={onRetry} size="sm" type="button" variant="ghost">Verificar</Button>
    </div>
  );
}

function formatCheckTime(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** Explica, fonte por fonte, o que a verificacao encontrou neste computador e no servidor. */
function scannerCheckDetails(check) {
  const details = [];
  const agent = check?.agent;
  const server = check?.server;
  if (agent) {
    if (agent.state === "online") {
      details.push(
        agent.deviceCount
          ? `Este computador: ${agent.deviceCount} scanner${agent.deviceCount === 1 ? "" : "es"} conectado${agent.deviceCount === 1 ? "" : "s"}.`
          : "Este computador: agente ativo, mas nenhum scanner USB ou dispositivo de digitalizacao foi detectado.",
      );
      if (agent.error) details.push(`Este computador: ${agent.error}`);
    } else if (agent.state === "unauthorized") {
      details.push("Este computador: agente encontrado, mas ainda nao pareado com este navegador.");
    } else if (agent.state === "origin_blocked") {
      details.push("Este computador: agente encontrado, mas bloqueou a origem deste navegador.");
    } else if (agent.state === "disabled") {
      details.push("Este computador: agente local desativado pelo administrador.");
    } else {
      details.push(
        "Este computador: agente local nao esta em execucao, entao nao foi possivel verificar scanners USB ligados a este PC.",
      );
    }
  }
  if (server) {
    if (!server.ok) {
      details.push(`Servidor: nao foi possivel consultar os scanners (${server.error || "indisponivel"}).`);
    } else {
      details.push(
        server.deviceCount
          ? `Servidor: ${server.deviceCount} scanner${server.deviceCount === 1 ? "" : "es"} ligado${server.deviceCount === 1 ? "" : "s"} a maquina do servidor.`
          : "Servidor: nenhum scanner ligado a maquina do servidor.",
      );
    }
  }
  const warnings = [...(agent?.warnings || []), ...(server?.warnings || [])]
    .map((item) => String(item || "").trim())
    .filter(Boolean);
  return { details, warnings: [...new Set(warnings)] };
}

function ScannerDetectionStatus({ check, deviceCount, searching }) {
  if (!check || searching) return null;
  const time = formatCheckTime(check.checkedAt);
  const { details, warnings } = scannerCheckDetails(check);
  if (deviceCount > 0) {
    return (
      <p className="text-xs text-muted-foreground" role="status">
        {scannerCountMessage(deviceCount)}
        {time ? ` Verificado as ${time}.` : ""}
      </p>
    );
  }
  return (
    <div
      className="space-y-2 rounded-xl border border-warning-border bg-warning-soft px-3 py-2.5 text-pretty break-words text-sm text-warning"
      role="alert"
    >
      <p className="font-semibold">
        Nenhum scanner ou dispositivo de digitalizacao foi encontrado
        {time ? ` (verificado as ${time})` : ""}.
      </p>
      {details.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-xs leading-relaxed">
          {details.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : null}
      {warnings.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-xs leading-relaxed">
          {warnings.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : null}
      <p className="text-xs">
        Confira se o scanner esta ligado e conectado por USB a este computador, instale o driver do fabricante e
        clique em <strong>Atualizar scanner</strong>. Sem scanner, use <strong>Enviar</strong> para anexar um PDF ou imagem.
      </p>
    </div>
  );
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers ?? {});
  const multipart = options.body instanceof FormData;
  if (options.body && !multipart && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const method = (options.method || "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS"].includes(method) && !headers.has("X-CSRFToken")) {
    const csrfResponse = await fetch("/api/auth/csrf/", { credentials: "same-origin" });
    const csrfBody = await csrfResponse.json().catch(() => ({}));
    if (!csrfResponse.ok || !csrfBody.csrfToken) {
      throw new Error("Nao foi possivel validar a sessao para esta operacao.");
    }
    headers.set("X-CSRFToken", csrfBody.csrfToken);
  }
  const response = await fetch(`/api/${path}`, {
    credentials: "same-origin",
    ...options,
    headers,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body.detail;
    let message = typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : "";
    if (!message && body && typeof body === "object") {
      // Erros de validacao do DRF vem por campo: {"nome": ["..."]}.
      message = Object.values(body)
        .flat()
        .filter((item) => typeof item === "string")
        .join(" ");
    }
    throw new Error(message && message !== "undefined" ? message : "Nao foi possivel concluir a solicitacao.");
  }
  return body;
}

async function streamSendLote(loteId, onEvent) {
  const headers = new Headers();
  if (!headers.has("X-CSRFToken")) {
    const csrfResponse = await fetch("/api/auth/csrf/", { credentials: "same-origin" });
    const csrfBody = await csrfResponse.json().catch(() => ({}));
    if (!csrfResponse.ok || !csrfBody.csrfToken) {
      throw new Error("Nao foi possivel validar a sessao para esta operacao.");
    }
    headers.set("X-CSRFToken", csrfBody.csrfToken);
  }
  const response = await fetch(`/api/lotes/${loteId}/enviar-lote/?stream=1`, {
    method: "POST",
    credentials: "same-origin",
    headers,
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = body.detail;
    const message = typeof detail === "string" ? detail : JSON.stringify(detail);
    throw new Error(message && message !== "undefined" ? message : "Nao foi possivel concluir o envio.");
  }
  const reader = response.body?.getReader();
  if (!reader) {
    throw new Error("Resposta de envio sem stream de progresso.");
  }
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      const trimmed = line.trim();
      if (trimmed) onEvent(JSON.parse(trimmed));
    }
  }
  const tail = buffer.trim();
  if (tail) onEvent(JSON.parse(tail));
}

const SEND_LOTE_PHASE_LABELS = {
  wasabi: "Wasabi",
  banco: "Banco",
  concluida: "Concluida",
  duplicada: "Duplicada",
  pendente: "Pendente",
  ignorada: "Ignorada",
  erro: "Erro",
};

function normalizeDocumentList(data) {
  if (Array.isArray(data)) return data;
  if (data?.results && Array.isArray(data.results)) return data.results;
  return [];
}

function mergeDocumentLists(current, incoming) {
  const byId = new Map();
  for (const item of current || []) {
    if (item?.id != null) byId.set(item.id, item);
  }
  for (const item of normalizeDocumentList(incoming)) {
    if (item?.id != null) byId.set(item.id, item);
  }
  return [...byId.values()].sort((a, b) => b.id - a.id);
}

function formatDateInput(value) {
  if (value == null || value === "") return "";
  return String(value).slice(0, 10);
}

function friendlyScanError(message) {
  const text = String(message || "");
  if (/out of documents|no docs|nenhuma pagina/i.test(text)) {
    return "Nenhuma folha no alimentador. Coloque o documento e clique em Digitalizar lote novamente.";
  }
  if (/busy|ocupad|em andamento/i.test(text)) {
    return "O scanner ainda esta ocupado. Aguarde alguns segundos e tente de novo.";
  }
  return text;
}

function scanDocumentFileUrl(document) {
  if (!document?.id) return document?.arquivo_url || "";
  const relative = `/api/documentos/${document.id}/arquivo/`;
  const url = document.arquivo_url || "";
  if (!url || url.startsWith("/api/")) return relative;
  if (url.includes(":8000") || url.includes("127.0.0.1:8000")) return relative;
  return url;
}

function documentIsImage(document) {
  return /\.(png|jpe?g|tiff?|gif|webp)$/i.test(document?.nome_original || "");
}

function mergeOracleRowIntoForm(current, row) {
  if (!row) return current;
  return {
    ...current,
    guia: row.guia || current.guia,
    data_guia: row.data_guia ? formatDateInput(row.data_guia) : current.data_guia,
    empresa: row.empresa || current.empresa,
    linha: row.linha || current.linha,
    carro: row.carro || current.carro,
    placa: row.placa || current.placa,
    matricula_motorista: row.matricula_motorista || current.matricula_motorista,
    nome_motorista: row.nome_motorista || current.nome_motorista,
  };
}

function guideFormMainFieldsEmpty(form) {
  if (!form) return true;
  return !(
    form.empresa?.trim() ||
    form.linha?.trim() ||
    form.placa?.trim() ||
    form.nome_motorista?.trim() ||
    form.data_guia?.trim()
  );
}

function Login({ onLogin, theme, onToggleTheme }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const loginId = username.trim();
      const loginPassword = password;
      if (!loginId || !loginPassword) {
        setError("Informe o usuário e a senha.");
        setBusy(false);
        return;
      }
      const { csrfToken } = await api("auth/csrf/");
      const user = await api("auth/login/", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
        body: JSON.stringify({ username: loginId, password: loginPassword }),
      });
      onLogin(user);
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-shell relative grid min-h-screen w-full min-w-0 place-items-center overflow-hidden px-4 py-16 sm:px-6">
      <div className="absolute right-4 top-4 z-20 sm:right-7 sm:top-7">
        <ThemeToggle onToggle={onToggleTheme} theme={theme} />
      </div>
      <div className="relative z-10 w-full max-w-6xl animate-fade-up">
        <div className="login-card relative grid w-full overflow-hidden rounded-lg border bg-card md:min-h-[560px] md:grid-cols-[1.05fr_0.95fr]">
          <section className="login-brand-panel relative hidden flex-col justify-between gap-10 overflow-hidden p-8 md:flex lg:p-12">
            <div className="relative z-10">
              <img
                alt="Emblema do Grupo Redentor"
                className="brand-logo brand-logo-dark h-36 w-36 shrink-0 rounded-full object-cover ring-2 ring-white/25 lg:h-48 lg:w-48"
                src="/brand/grupo-redentor-azul.jpg"
              />
              <p className="mt-6 text-[11px] font-bold uppercase tracking-[0.24em] text-white/75">Grupo Redentor</p>
              <h1 className="mt-2 font-display text-5xl font-bold leading-[1.05] tracking-tight lg:text-[3.25rem]">RedGED</h1>
              <p className="mt-6 max-w-md text-base leading-7 text-white/88 lg:text-lg lg:leading-8">
                Gestão documental do acervo: lotes, guias e digitalização com a identidade do Grupo Redentor.
              </p>
            </div>
            <div className="relative z-10 border-t border-white/15 pt-6">
              <a
                className="inline-flex items-center gap-2 text-sm font-semibold text-white underline decoration-primary/60 underline-offset-4 transition hover:decoration-primary"
                href="https://www.gruporedentor.com.br/"
                rel="noreferrer"
                target="_blank"
              >
                Conheça o Grupo Redentor
              </a>
            </div>
          </section>
          <section className="login-form-panel flex flex-col justify-center p-6 sm:p-10 lg:p-14">
            <div className="mb-8 flex flex-col items-center gap-3 text-center md:hidden">
              <img
                alt="Emblema do Grupo Redentor"
                className={`brand-logo h-32 w-32 rounded-full object-cover ring-2 ring-border sm:h-36 sm:w-36 ${theme === "dark" ? "brand-logo-dark" : "brand-logo-light"}`}
                src={theme === "dark" ? "/brand/grupo-redentor-azul.jpg" : "/brand/grupo-redentor-claro.jpg"}
              />
              <div>
                <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-primary-strong">Grupo Redentor</p>
                <strong className="block font-display text-lg leading-tight text-foreground">RedGED</strong>
              </div>
            </div>
            <p className="editorial-eyebrow">Acesso ao acervo digital</p>
            <h2 className="mt-2 font-display text-3xl font-semibold tracking-tight text-foreground">Entrar no RedGED</h2>
            <p className="mt-2 max-w-sm text-sm leading-6 text-muted-foreground">Use suas credenciais corporativas para consultar e operar o acervo.</p>
            <form className="mt-8 space-y-5" onSubmit={submit}>
              <Label className="space-y-2">
                Usuário
                <Input
                  autoComplete="username"
                  className="h-12 px-3.5"
                  onChange={(event) => setUsername(event.target.value)}
                  required
                  spellCheck={false}
                  type="text"
                  value={username}
                />
              </Label>
              <Label className="space-y-2">
                Senha
                <span className="relative block">
                  <Input
                    autoComplete="current-password"
                    className="h-12 rounded-md pl-3.5 pr-12"
                    onChange={(event) => setPassword(event.target.value)}
                    required
                    type={showPassword ? "text" : "password"}
                    value={password}
                  />
                  <button
                    aria-label={showPassword ? "Ocultar senha" : "Mostrar senha"}
                    className="absolute right-1.5 top-1/2 grid h-9 w-9 -translate-y-1/2 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
                    onClick={() => setShowPassword((current) => !current)}
                    type="button"
                  >
                    {showPassword ? <EyeOff aria-hidden="true" size={17} /> : <Eye aria-hidden="true" size={17} />}
                  </button>
                </span>
              </Label>
              {error && <p className="alert-editorial border-danger-border bg-danger-soft text-danger" role="alert">{error}</p>}
              <Button className="h-12 w-full text-base" disabled={busy} type="submit" variant="accent">
                {busy ? "Entrando..." : "Acessar o RedGED"}
              </Button>
            </form>
            <div className="mt-7 flex items-center gap-3">
              <span className="h-px flex-1 bg-border" />
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Ambiente corporativo</span>
              <span className="h-px flex-1 bg-border" />
            </div>
            <a className="mt-4 text-center text-xs text-muted-foreground transition hover:text-primary-strong" href="https://www.gruporedentor.com.br/" rel="noreferrer" target="_blank">
              Conheça o Grupo Redentor
            </a>
          </section>
        </div>
        <p className="mt-5 text-center text-[11px] text-muted-foreground">RedGED · Gestão documental do Grupo Redentor</p>
      </div>
    </main>
  );
}

/** Departamento + tipo do lote: guias so aparecem para departamentos que tratam guias. */
function LoteDepartmentFields({ departments, editing }) {
  const initialDepartment = editing?.department
    ? String(editing.department)
    : departments.length === 1 ? String(departments[0].id) : "";
  const [departmentId, setDepartmentId] = useState(initialDepartment);
  const department = departments.find((item) => String(item.id) === departmentId);
  const allowGuides = !department || department.pode_guia;
  return (
    <>
      <Label>
        Departamento
        <Select
          name="department"
          onChange={(event) => setDepartmentId(event.target.value)}
          required={departments.length > 0}
          value={departmentId}
        >
          <option value="">Selecione...</option>
          {departments.map((item) => <option key={item.id} value={item.id}>{item.nome}</option>)}
        </Select>
      </Label>
      <Label>
        Tipo de lote
        <Select defaultValue={editing?.tipo_de_lote ?? ""} key={allowGuides ? "guia" : "doc"} name="tipo_de_lote" required>
          <option value="">Selecione...</option>
          {allowGuides ? <option value="Guia_1">Guia 1</option> : null}
          {allowGuides ? <option value="Guia_2">Guia 2</option> : null}
          <option value="Documento">Documento</option>
        </Select>
      </Label>
      {!allowGuides ? (
        <p className="text-xs text-muted-foreground">
          Guias so podem ser digitalizadas e impressas pelo setor Operacional.
        </p>
      ) : null}
    </>
  );
}

const ORACLE_GUIDE_SITUATIONS = {
  digitalizada: { label: "Digitalizada", variant: "success" },
  legado: { label: "Legado", variant: "neutral" },
  em_conferencia: { label: "Em conferencia", variant: "warning" },
  nao_digitalizada: { label: "Nao digitalizada", variant: "neutral" },
};

function formatIsoDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ""));
  return match ? `${match[3]}/${match[2]}/${match[1]}` : value || "—";
}

function OracleGuideSituation({ row }) {
  const situation = ORACLE_GUIDE_SITUATIONS[row.situacao] || ORACLE_GUIDE_SITUATIONS.nao_digitalizada;
  // Caixa ja tem coluna propria; o arquivo fica no tooltip para a linha nao crescer.
  const detail = row.situacao === "digitalizada" || row.situacao === "legado"
    ? row.arquivo || ""
    : row.situacao === "em_conferencia"
      ? [row.lote_nome || (row.lote_id && `Lote ${row.lote_id}`), row.status_nome].filter(Boolean).join(" · ")
      : "";
  return (
    <span className="flex min-w-0 flex-col items-start gap-1" title={detail || undefined}>
      <Badge dot variant={situation.variant}>{situation.label}</Badge>
      {row.situacao === "em_conferencia" && detail ? <small className="max-w-[12rem] truncate text-[11px] text-muted-foreground">{detail}</small> : null}
    </span>
  );
}

const STATUS_COLOR_NAMES = {
  "#10b981": "Verde",
  "#22c55e": "Verde",
  "#2563eb": "Azul",
  "#3b82f6": "Azul",
  "#f59e0b": "Ambar",
  "#f97316": "Laranja",
  "#dc2626": "Vermelho",
  "#ef4444": "Vermelho",
  "#64748b": "Cinza",
  "#94a3b8": "Cinza",
  "#8b5cf6": "Roxo",
  "#a855f7": "Roxo",
  "#06b6d4": "Ciano",
  "#eab308": "Amarelo",
};

function colorNameFromHex(value) {
  const hex = String(value || "").trim().toLowerCase();
  if (!hex) return "—";
  return STATUS_COLOR_NAMES[hex] || "Personalizada";
}

const STATUS_FLOW_ORDER = [
  "Aguardando conferencia",
  "Registrada",
  "Concluida",
  "Duplicada",
];

function StatusBadgePreview({ row }) {
  const color = row.highlight_color || "#64748b";
  return (
    <Badge
      className="border-transparent text-white"
      style={{ backgroundColor: color }}
      variant="neutral"
    >
      {row.name}
    </Badge>
  );
}

function StatusFlowStrip({ statuses }) {
  const byName = Object.fromEntries((statuses || []).map((row) => [row.name, row]));
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {STATUS_FLOW_ORDER.map((name, index) => {
        const row = byName[name];
        const papel = row?.papel || "Cadastre este status ou aguarde a primeira guia no fluxo.";
        return (
          <Card className="border-border/80" key={name}>
            <div className="flex items-start justify-between gap-2 p-4">
              <div>
                <p className="text-xs font-medium text-muted-foreground">Etapa {index + 1}</p>
                <p className="mt-1 font-medium text-foreground">{name}</p>
              </div>
              {row?.sistema ? <Lock className="size-4 shrink-0 text-muted-foreground" aria-hidden title="Status do sistema" /> : null}
            </div>
            <div className="border-t border-border px-4 py-3">
              {row ? <StatusBadgePreview row={row} /> : <Badge variant="neutral">Nao cadastrado</Badge>}
              <p className="mt-2 text-xs text-muted-foreground">{papel}</p>
              {row ? (
                <p className="mt-2 text-xs tabular-nums text-foreground">
                  {Number(row.guias_em_uso || 0).toLocaleString("pt-BR")} guia(s) agora
                </p>
              ) : null}
            </div>
          </Card>
        );
      })}
    </div>
  );
}

function StatusColorField({ defaultValue = "#64748b" }) {
  const [color, setColor] = useState(defaultValue || "#64748b");
  return (
    <Label>
      Cor de destaque
      <div className="flex items-center gap-3">
        <Input
          className="h-10 w-16 p-1"
          name="highlight_color"
          onChange={(event) => setColor(event.target.value)}
          type="color"
          value={color}
        />
        <span className="text-sm text-foreground/85">{colorNameFromHex(color)}</span>
      </div>
    </Label>
  );
}

const GUIDE_DETAIL_FIELDS = [
  ["guia", "Numero da guia"],
  ["data_guia", "Data da guia"],
  ["empresa", "Empresa"],
  ["linha", "Linha"],
  ["carro", "Carro"],
  ["placa", "Placa"],
  ["matricula_motorista", "Matricula"],
  ["nome_motorista", "Motorista"],
  ["caixa_nome", "Caixa"],
  ["arquivo", "Arquivo"],
];

const GUIDE_FILE_ORIGINS = {
  local: "Arquivo digitalizado no RedGED",
  wasabi: "Wasabi",
  swift: "Armazenamento antigo (Swift / ged-openrio)",
};

const GUIDE_EDITABLE_FIELDS = [
  ["guia", "Numero da guia", "text"],
  ["data_guia", "Data da guia", "date"],
  ["empresa", "Empresa", "text"],
  ["linha", "Linha", "text"],
  ["carro", "Carro", "text"],
  ["placa", "Placa", "text"],
  ["matricula_motorista", "Matricula", "text"],
  ["nome_motorista", "Motorista", "text"],
];

function resolveGuideLocalId(guide) {
  if (!guide) return null;
  const localId = guide.guia_id ?? guide.id;
  if (localId == null || localId === "") return null;
  // Oracle search uses synthetic ids like "4726734596-0"; only numeric (or numeric string) pk is patchable.
  if (typeof localId === "string" && localId.includes("-") && !/^\d+$/.test(localId)) return null;
  return localId;
}

function guideFormFromRecord(record) {
  return {
    guia: record?.guia ?? "",
    data_guia: record?.data_guia ? String(record.data_guia).slice(0, 10) : "",
    empresa: record?.empresa ?? "",
    linha: record?.linha ?? "",
    carro: record?.carro ?? "",
    placa: record?.placa ?? "",
    matricula_motorista: record?.matricula_motorista ?? "",
    nome_motorista: record?.nome_motorista ?? "",
    caixa: record?.caixa ?? "",
    arquivo: record?.arquivo ?? "",
    caixa_nome: record?.caixa_nome ?? "",
  };
}

/** Visualizador de PDF de guia (uma guia ou varias juntadas), como o Visualizar/Enviar do GED antigo. */
function GuideFileViewer({ viewer, onClose, canEdit = false, caixas = [], onSaved }) {
  const [state, setState] = useState({ loading: true, error: "", url: "", isImage: false, origin: "", skipped: 0 });
  const [title, setTitle] = useState(viewer.title);
  const [subtitle, setSubtitle] = useState(viewer.subtitle || "");
  const localId = resolveGuideLocalId(viewer.guide);
  const editable = Boolean(canEdit && localId);
  const [detail, setDetail] = useState(() => guideFormFromRecord(viewer.guide));
  const [detailLoading, setDetailLoading] = useState(Boolean(localId));
  const [detailError, setDetailError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [saveOk, setSaveOk] = useState("");

  useEffect(() => {
    let objectUrl = "";
    let cancelled = false;
    setState({ loading: true, error: "", url: "", isImage: false, origin: "", skipped: 0 });
    (async () => {
      try {
        const response = await fetch(`/api/${viewer.path}`, { credentials: "same-origin" });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          const detailMsg = typeof body.detail === "string" ? body.detail : Object.values(body).flat().join(" ");
          throw new Error(detailMsg || "Nao foi possivel abrir o arquivo.");
        }
        const blob = await response.blob();
        objectUrl = URL.createObjectURL(blob);
        if (cancelled) return;
        setState({
          loading: false,
          error: "",
          url: objectUrl,
          isImage: blob.type.startsWith("image/"),
          origin: response.headers.get("X-RedGED-Origem") || "",
          skipped: Number(response.headers.get("X-RedGED-Ignoradas") || 0),
        });
      } catch (reason) {
        if (!cancelled) setState((current) => ({ ...current, loading: false, error: reason.message }));
      }
    })();
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [viewer.path]);

  useEffect(() => {
    if (!localId) {
      setDetail(guideFormFromRecord(viewer.guide));
      setDetailLoading(false);
      setDetailError("");
      return undefined;
    }
    let cancelled = false;
    setDetailLoading(true);
    setDetailError("");
    setSaveError("");
    setSaveOk("");
    const fallbackGuide = viewer.guide;
    const fallbackSubtitle = viewer.subtitle || "";
    api(`guias/${localId}/`)
      .then((record) => {
        if (cancelled) return;
        setDetail(guideFormFromRecord(record));
        setTitle(`Guia ${record.guia || localId}`);
        setSubtitle(record.arquivo || fallbackSubtitle);
      })
      .catch((reason) => {
        if (cancelled) return;
        setDetail(guideFormFromRecord(fallbackGuide));
        setDetailError(reason.message || "Nao foi possivel carregar os dados da guia.");
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // Carrega uma vez por id local; pos-salvar nao deve rebuscar e apagar o feedback.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional: only localId
  }, [localId]);

  useEffect(() => {
    const onKey = (event) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function saveGuide(event) {
    event.preventDefault();
    if (!editable || !localId) return;
    setSaving(true);
    setSaveError("");
    setSaveOk("");
    try {
      const payload = {
        guia: detail.guia.trim(),
        data_guia: detail.data_guia || null,
        empresa: detail.empresa,
        linha: detail.linha,
        carro: detail.carro,
        placa: detail.placa,
        matricula_motorista: detail.matricula_motorista,
        nome_motorista: detail.nome_motorista,
        caixa: detail.caixa === "" || detail.caixa == null ? null : Number(detail.caixa),
      };
      if (!payload.guia) throw new Error("Informe o numero da guia.");
      const saved = await api(`guias/${localId}/`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      const next = guideFormFromRecord(saved);
      setDetail(next);
      setTitle(`Guia ${saved.guia || localId}`);
      setSubtitle(saved.arquivo || "");
      setSaveOk("Dados da guia salvos.");
      onSaved?.(saved, localId);
    } catch (reason) {
      setSaveError(reason.message || "Nao foi possivel salvar a guia.");
    } finally {
      setSaving(false);
    }
  }

  const guide = viewer.guide;
  const displayGuide = {
    ...guide,
    ...detail,
    caixa_nome:
      detail.caixa_nome
      || caixas.find((caixa) => String(caixa.id) === String(detail.caixa))?.caixa
      || guide?.caixa_nome
      || "",
  };

  return (
    <div
      className="fixed inset-0 z-50 grid animate-fade-in place-items-center bg-navy/55 p-4 backdrop-blur-sm"
      onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <Card aria-modal="true" className="flex max-h-[94vh] w-full max-w-6xl animate-dialog-in flex-col overflow-hidden shadow-elevated" role="dialog">
        <CardHeader className="flex-row items-start justify-between gap-4 border-b border-border">
          <div className="flex min-w-0 items-start gap-3">
            <span className="editorial-icon-mark"><FileText aria-hidden="true" size={15} /></span>
            <div className="min-w-0">
              <CardTitle>{title}</CardTitle>
              {subtitle ? <p className="mt-1 truncate text-sm text-muted-foreground">{subtitle}</p> : null}
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
            {state.url ? (
              <>
                <a className={buttonVariants({ size: "sm", variant: "outline" })} download={viewer.filename} href={state.url}>
                  <Download aria-hidden="true" size={14} /> Baixar documento
                </a>
                <a className={buttonVariants({ size: "sm", variant: "outline" })} href={state.url} rel="noreferrer" target="_blank">
                  Abrir em nova aba
                </a>
              </>
            ) : null}
            <Button onClick={onClose} size="sm" type="button" variant="outline">Fechar</Button>
          </div>
        </CardHeader>
        <CardContent className={`grid min-h-0 flex-1 gap-4 overflow-y-auto pt-5 sm:pt-5 lg:overflow-hidden ${guide ? "lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]" : ""}`}>
          <div className="flex min-h-[460px] flex-col overflow-hidden rounded-xl border border-border bg-muted lg:h-[72vh] lg:min-h-0">
            {state.loading ? (
              <p className="m-auto p-4 text-sm text-muted-foreground" role="status">Carregando documento...</p>
            ) : state.error ? (
              <p className="m-auto max-w-md p-4 text-center text-sm text-danger" role="alert">{state.error}</p>
            ) : state.isImage ? (
              <div className="min-h-0 flex-1 overflow-auto bg-card">
                <img alt="Documento da guia" className="mx-auto h-auto max-w-full object-contain" src={state.url} />
              </div>
            ) : (
              <iframe className="min-h-0 w-full flex-1 bg-card" src={`${state.url}#view=FitH`} title={title} />
            )}
          </div>
          {guide ? (
            <div className="min-h-0 space-y-3 lg:overflow-y-auto lg:pr-1">
              <h3 className="text-sm font-semibold text-foreground">Dados da guia</h3>
              {detailLoading ? (
                <p className="text-sm text-muted-foreground" role="status">Carregando dados...</p>
              ) : editable ? (
                <form className="space-y-3" onSubmit={saveGuide}>
                  <div className="space-y-2 rounded-xl border border-border p-3">
                    {GUIDE_EDITABLE_FIELDS.map(([key, label, type]) => (
                      <Label className="grid grid-cols-[8.5rem_minmax(0,1fr)] items-center gap-2 space-y-0 text-sm font-normal" key={key}>
                        <span className="text-muted-foreground">{label}</span>
                        <Input
                          name={key}
                          onChange={(event) => {
                            setSaveOk("");
                            setDetail((current) => ({ ...current, [key]: event.target.value }));
                          }}
                          required={key === "guia"}
                          type={type}
                          value={detail[key] ?? ""}
                        />
                      </Label>
                    ))}
                    <Label className="grid grid-cols-[8.5rem_minmax(0,1fr)] items-center gap-2 space-y-0 text-sm font-normal">
                      <span className="text-muted-foreground">Caixa</span>
                      <Select
                        name="caixa"
                        onChange={(event) => {
                          setSaveOk("");
                          setDetail((current) => ({ ...current, caixa: event.target.value }));
                        }}
                        value={detail.caixa ?? ""}
                      >
                        <option value="">Sem caixa</option>
                        {caixas.map((caixa) => (
                          <option key={caixa.id} value={caixa.id}>{caixa.caixa || `Caixa ${caixa.id}`}</option>
                        ))}
                      </Select>
                    </Label>
                    <div className="grid grid-cols-[8.5rem_minmax(0,1fr)] items-center gap-2 px-0 py-1 text-sm">
                      <span className="text-muted-foreground">Arquivo</span>
                      <span className="break-words text-foreground">{detail.arquivo || "—"}</span>
                    </div>
                  </div>
                  {detailError ? <p className="text-xs text-warning" role="status">{detailError}</p> : null}
                  {saveError ? <p className="text-sm text-danger" role="alert">{saveError}</p> : null}
                  {saveOk ? <p className="text-sm text-success" role="status">{saveOk}</p> : null}
                  <Button disabled={saving} size="sm" type="submit">
                    {saving ? "Salvando..." : "Salvar alteracoes"}
                  </Button>
                </form>
              ) : (
                <dl className="divide-y divide-border rounded-xl border border-border text-sm">
                  {GUIDE_DETAIL_FIELDS.map(([key, label]) => (
                    <div className="grid grid-cols-[8.5rem_minmax(0,1fr)] gap-2 px-3 py-2" key={key}>
                      <dt className="text-muted-foreground">{label}</dt>
                      <dd className="break-words text-foreground">{key === "data_guia" ? formatIsoDate(displayGuide[key]) : displayGuide[key] || "—"}</dd>
                    </div>
                  ))}
                </dl>
              )}
              {state.origin ? (
                <p className="text-xs text-muted-foreground">Origem do arquivo: {GUIDE_FILE_ORIGINS[state.origin] || state.origin}</p>
              ) : null}
            </div>
          ) : null}
        </CardContent>
        {state.skipped > 0 ? (
          <p className="border-t border-warning-border bg-warning-soft px-4 py-2 text-sm text-warning" role="status">
            {state.skipped} guia(s) selecionada(s) sem PDF disponivel foram ignoradas.
          </p>
        ) : null}
      </Card>
    </div>
  );
}

function ColumnMarkCheckbox({ label, ariaLabel, checked, indeterminate, disabled, onChange }) {
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = Boolean(indeterminate) && !checked;
  }, [checked, indeterminate]);
  return (
    <input
      ref={ref}
      aria-checked={indeterminate ? "mixed" : checked}
      aria-label={ariaLabel || `Marcar ${label} em todas as caixas desta pagina`}
      checked={checked}
      className="h-4 w-4 cursor-pointer accent-primary disabled:cursor-not-allowed"
      disabled={disabled}
      onChange={onChange}
      type="checkbox"
    />
  );
}

function DataTable({ section, rows, loading, error, search, canWrite, canEditGuide, onEdit, onDelete, onCreate, onRetry, emptyTitle, emptyDescription, onView, selection, marks, onToggleMark, onSetMark, onToggleMarkColumn }) {
  const sectionLabel = sections[section]?.label ?? section;
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);
  useEffect(() => {
    setConfirmDeleteId(null);
  }, [rows]);
  const columns =
    section === "guias-oracle"
      ? [["guia", "Numero da Guia"], ["data_guia", "Data Guia"], ["empresa", "Empresa"], ["linha", "Linha"], ["carro", "Carro"], ["placa", "Placa"], ["matricula_motorista", "Matricula"], ["nome_motorista", "Motorista"], ["caixa_nome", "Caixa"], ["caixa_obsoleta", "Obsoleta"], ["situacao", "No RedGED"]]
      : section === "guia-legado"
      ? [
          ["guia", "Guia"],
          ["pag_ini", "Pag ini"],
          ["pag_fim", "Pag fim"],
          ["empresa", "Empresa"],
          ["data_viagem", "Data Viagem"],
          ["linha", "Linha"],
          ["carro", "Carro"],
          ["placa", "Placa"],
          ["matricula_motorista", "Matricula"],
          ["nome_motorista", "Motorista"],
          ["matricula_cobrador", "Matric_C"],
          ["nome_cobrador", "Cobrador"],
          ["caixa", "Caixa"],
          ["arquivo", "Arquivo"],
          ["ano", "Ano"],
        ]
      : section === "guias"
      ? [["guia", "Numero da Guia"], ["arquivo", "Arquivo"], ["data_guia", "Data Guia"], ["empresa", "Empresa"], ["linha", "Linha"], ["carro", "Carro"], ["placa", "Placa"], ["matricula_motorista", "Matricula"], ["nome_motorista", "Motorista"], ["caixa_nome", "Caixa"]]
      : section === "caixas"
      ? [["caixa", "Caixa"], ["localidade", "Localidade"], ["prateleira", "Prateleira"], ["marca", "Legado/Obsoleto"]]
      : section === "lotes"
        ? [["nome_do_lote", "Lote"], ["tipo_de_lote", "Tipo"], ["department_nome", "Departamento"], ["caixa_nome", "Caixa"]]
        : section === "guias-do-lote"
          ? [["guia", "Guia"], ["status_nome", "Status"], ["empresa", "Empresa"], ["nome_motorista", "Motorista"], ["lote_nome", "Lote"]]
            : section === "status"
              ? [["name", "Status"], ["status_preview", "Previa"], ["guias_em_uso", "Guias em uso"], ["sistema", "Tipo"], ["highlight_color", "Cor"]]
              : section === "usuarios"
                ? [["username", "Usuário"], ["first_name", "Nome"], ["groups_names", "Grupos"], ["departamentos", "Departamentos"], ["is_active", "Ativo"]]
                : section === "grupos"
                  ? [["name", "Grupo"], ["members_count", "Usuários"], ["perms_summary", "Permissoes"]]
                  : [["guia", "Guia"], ["data_guia", "Data"], ["empresa", "Empresa"], ["nome_motorista", "Motorista"]];

  function value(row, key) {
    if (key === "groups_names") return row.groups_names?.join(", ") || "—";
    if (key === "departamentos") {
      return row.departamentos?.map((item) => `${item.nome} (${item.papel_label})`).join(", ") || "—";
    }
    if (key === "is_active") return row.is_active ? "Sim" : "Nao";
    if (key === "perms_summary") {
      const list = row.module_permissions || [];
      const enabled = list.filter((item) => item.can_read || item.can_write || item.can_execute);
      if (!enabled.length) return "Nenhuma";
      return enabled
        .map((item) => {
          const flags = [
            item.can_read ? "L" : "",
            item.can_write ? "M" : "",
            item.can_execute ? "E" : "",
          ].filter(Boolean).join("");
          return `${item.label || item.module}(${flags})`;
        })
        .join(", ");
    }
    return row[key] || "—";
  }

  function renderCell(row, key, index) {
    const text = value(row, key);
    if (section === "guias-oracle" && key === "situacao") {
      return <OracleGuideSituation row={row} />;
    }
    if ((section === "guias-oracle" || section === "guias") && key === "data_guia") {
      return <span className="whitespace-nowrap text-foreground/85">{formatIsoDate(row.data_guia)}</span>;
    }
    if (section === "guia-legado" && key === "data_viagem") {
      return <span className="whitespace-nowrap text-foreground/85">{formatIsoDate(row.data_viagem)}</span>;
    }
    if ((section === "guias" || section === "guias-oracle" || section === "guia-legado") && (key === "arquivo" || key === "nome_motorista" || key === "nome_cobrador")) {
      return <span className="block max-w-[12rem] truncate text-foreground/85" title={text}>{text}</span>;
    }
    if (section === "caixas" && key === "marca") {
      const current = marks?.[row.id] ?? row;
      const legado = Boolean(current.legado);
      const obsoleto = Boolean(current.obsoleto);
      const marked = legado || obsoleto;
      const choiceClass = (active) => `rounded px-1.5 py-0.5 ${active ? "bg-primary/15 text-foreground" : "text-muted-foreground hover:text-foreground"}`;
      return (
        <span className="inline-flex items-center justify-center gap-2">
          <input
            aria-label={`Legado ou obsoleto - caixa ${row.caixa || row.id}`}
            checked={marked}
            className="h-4 w-4 cursor-pointer accent-primary disabled:cursor-not-allowed"
            disabled={!canWrite}
            onChange={() => onToggleMark(row)}
            type="checkbox"
          />
          {marked ? (
            <span className="inline-flex rounded-md border border-border p-0.5 text-xs">
              <button
                aria-pressed={legado}
                className={choiceClass(legado)}
                disabled={!canWrite}
                onClick={() => onSetMark(row, "legado")}
                type="button"
              >
                Legado
              </button>
              <button
                aria-pressed={obsoleto}
                className={choiceClass(obsoleto)}
                disabled={!canWrite}
                onClick={() => onSetMark(row, "obsoleto")}
                type="button"
              >
                Obsoleto
              </button>
            </span>
          ) : null}
        </span>
      );
    }
    if (section === "guias-oracle" && key === "caixa_nome") {
      return (
        <span className="inline-flex items-center gap-1.5">
          {text}
          {row.caixa_legado ? <Badge title="Caixa marcada como legado" variant="neutral">Legado</Badge> : null}
        </span>
      );
    }
    if (section === "guias-oracle" && key === "caixa_obsoleta") {
      return row.caixa_obsoleta
        ? <Badge dot title="Caixa marcada como obsoleta em Caixas" variant="warning">Obsoleta</Badge>
        : <span className="text-muted-foreground">Nao</span>;
    }
    if (section === "status" && key === "status_preview") {
      return <StatusBadgePreview row={row} />;
    }
    if (section === "status" && key === "guias_em_uso") {
      return <span className="tabular-nums text-foreground">{Number(row.guias_em_uso || 0).toLocaleString("pt-BR")}</span>;
    }
    if (section === "status" && key === "sistema") {
      return row.sistema ? (
        <span className="inline-flex items-center gap-1 text-xs font-medium text-foreground">
          <Lock className="size-3.5" aria-hidden /> Sistema
        </span>
      ) : (
        <span className="text-xs text-muted-foreground">Personalizado</span>
      );
    }
    if (key === "status_nome" && row.status_nome) {
      return <Badge dot variant={statusVariant(row.status_nome)}>{row.status_nome}</Badge>;
    }
    if (key === "is_active") {
      return <Badge dot variant={row.is_active ? "success" : "neutral"}>{text}</Badge>;
    }
    if (key === "tipo_de_lote" && row.tipo_de_lote) {
      return <Badge variant="brand">{String(row.tipo_de_lote).replace("_", " ")}</Badge>;
    }
    if (key === "highlight_color" && row.highlight_color) {
      return (
        <span className="inline-flex items-center gap-2">
          <span aria-hidden="true" className="h-4 w-4 rounded-full border border-border" style={{ background: row.highlight_color }} />
          <span className="text-sm text-foreground/85">{colorNameFromHex(row.highlight_color)}</span>
        </span>
      );
    }
    if (index === 0) return <span className="font-medium text-foreground">{text}</span>;
    return <span className="text-foreground/85">{text}</span>;
  }

  const normalizedSearch = search.trim().toLocaleLowerCase("pt-BR");
  const visibleRows = normalizedSearch
    ? rows.filter((row) =>
        Object.values(row).some((value) =>
          String(value ?? "").toLocaleLowerCase("pt-BR").includes(normalizedSearch),
        ),
      )
    : rows;

  const showActions = Boolean(canWrite || canEditGuide || onView);
  const stickyActions =
    "sticky right-0 z-20 border-l border-border bg-card";
  const caixaActions = section === "caixas";

  function markColumnState() {
    if (!visibleRows.length) return { checked: false, indeterminate: false };
    let legado = 0;
    let any = 0;
    for (const row of visibleRows) {
      const current = marks?.[row.id] ?? row;
      if (current.legado) legado += 1;
      if (current.legado || current.obsoleto) any += 1;
    }
    return {
      checked: legado === visibleRows.length,
      indeterminate: any > 0 && legado < visibleRows.length,
    };
  }
  const compactGuides = section === "guias-oracle";
  const tableMinWidth = section === "guia-legado"
    ? "min-w-[1100px]"
    : compactGuides
      ? "min-w-[880px] [&_td]:whitespace-nowrap [&_td]:px-3 [&_td]:py-2 [&_th]:whitespace-nowrap [&_th]:px-3"
      : undefined;

  return (
    <Card className="min-w-0 overflow-hidden">
      <CardContent className="max-w-full overflow-x-auto p-0 sm:p-0">
        {error ? (
          <EmptyState description="Verifique a conexão e tente novamente." icon={Archive} title={error} tone="danger">
            <Button onClick={onRetry} size="sm" type="button" variant="outline">Tentar novamente</Button>
          </EmptyState>
        ) : loading ? (
          <div aria-busy="true" className="space-y-3 p-5">
            <span className="sr-only">Carregando registros...</span>
            <Skeleton className="h-9 w-full" />
            {[0, 1, 2, 3, 4].map((item) => <Skeleton className="h-11 w-full" key={item} />)}
          </div>
        ) : visibleRows.length === 0 ? (
          <EmptyState
            description={normalizedSearch ? "Tente outro termo ou limpe a busca." : emptyDescription || `Ainda nao ha registros de ${sectionLabel.toLowerCase()}.`}
            icon={Archive}
            title={normalizedSearch ? "Nenhum resultado para esta busca" : emptyTitle || "Nenhum registro encontrado"}
          >
            {!normalizedSearch && canWrite && (
              <Button onClick={onCreate} size="sm" type="button">
                <span className="text-base leading-none">+</span> Criar primeiro registro
              </Button>
            )}
          </EmptyState>
        ) : (
          <Table className={tableMinWidth}>
            <TableHeader>
              <tr>
                {selection && (
                  <TableHead className="w-10">
                    <ColumnMarkCheckbox
                      ariaLabel={caixaActions ? "Selecionar todas as caixas desta pagina" : "Selecionar todas as guias desta pagina"}
                      checked={visibleRows.length > 0 && visibleRows.every((row) => selection.selected.has(row.id))}
                      indeterminate={visibleRows.some((row) => selection.selected.has(row.id)) && !visibleRows.every((row) => selection.selected.has(row.id))}
                      label={caixaActions ? "caixas" : "guias"}
                      onChange={(event) => selection.onToggleAll(visibleRows.map((row) => row.id), event.target.checked)}
                    />
                  </TableHead>
                )}
                {columns.map(([key, label]) => {
                  if (caixaActions && onToggleMarkColumn && key === "marca") {
                    const state = markColumnState();
                    return (
                      <TableHead className="text-center" key={label}>
                        <span className="inline-flex items-center justify-center gap-2">
                          <ColumnMarkCheckbox
                            checked={state.checked}
                            disabled={!canWrite}
                            indeterminate={state.indeterminate}
                            label={label}
                            onChange={(event) => onToggleMarkColumn(key, event.target.checked, visibleRows)}
                          />
                          {label}
                        </span>
                      </TableHead>
                    );
                  }
                  return <TableHead key={label}>{label}</TableHead>;
                })}
                {showActions && (
                  <TableHead className={`z-30 whitespace-nowrap ${caixaActions ? "text-center" : "text-right"} ${stickyActions}`}>
                    Ações
                  </TableHead>
                )}
              </tr>
            </TableHeader>
            <TableBody>
              {visibleRows.map((row) => {
                const showOracleGuideEdit = Boolean(canEditGuide && onEdit && section === "guias-oracle" && row.guia_id);
                const showOracleGuideDelete = Boolean(canEditGuide && onDelete && section === "guias-oracle" && row.guia_id);
                const showOracleGuideView = section === "guias-oracle" && Boolean((row.guia_id && row.arquivo) || row.legado_id);
                const showLocalGuideEdit = Boolean(canEditGuide && onEdit && section === "guias");
                const showStandardEdit = Boolean(canWrite && onEdit && section !== "guias" && section !== "guias-oracle");
                return (
                <TableRow className={selection?.selected.has(row.id) || marks?.[row.id] ? "bg-primary/5" : undefined} key={row.id}>
                  {selection && (
                    <TableCell>
                      <input
                        aria-label={caixaActions ? `Selecionar caixa ${row.caixa || row.id}` : `Selecionar guia ${row.guia}`}
                        checked={selection.selected.has(row.id)}
                        className="h-4 w-4 cursor-pointer accent-primary"
                        onChange={() => selection.onToggle(row.id)}
                        type="checkbox"
                      />
                    </TableCell>
                  )}
                  {columns.map(([key], index) => (
                    <TableCell className={caixaActions && key === "marca" ? "text-center" : undefined} key={key}>
                      {renderCell(row, key, index)}
                    </TableCell>
                  ))}
                  {showActions && (
                    <TableCell className={`${compactGuides ? "" : "space-x-1 "}whitespace-nowrap ${caixaActions ? "text-center" : "text-right"} ${stickyActions} group-hover:bg-muted/40 ${selection?.selected.has(row.id) ? "bg-primary/5" : ""}`}>
                      {caixaActions && confirmDeleteId === row.id ? (
                        <span className="inline-flex items-center gap-2 text-sm">
                          <span>Excluir esta caixa?</span>
                          <button
                            className="font-medium text-danger hover:underline"
                            onClick={() => {
                              setConfirmDeleteId(null);
                              onDelete(row);
                            }}
                            type="button"
                          >
                            Confirmar
                          </button>
                          <button
                            className="text-muted-foreground hover:text-foreground hover:underline"
                            onClick={() => setConfirmDeleteId(null)}
                            type="button"
                          >
                            Cancelar
                          </button>
                        </span>
                      ) : null}
                      {!(caixaActions && confirmDeleteId === row.id) && onView && (section !== "guias-oracle" || showOracleGuideView) && (
                        <Button
                          aria-label={compactGuides ? "Visualizar PDF" : undefined}
                          className={section === "guia-legado" ? "min-w-[8.5rem] font-semibold" : compactGuides ? "mr-1 h-8 w-8 p-0" : undefined}
                          disabled={!row.arquivo && !row.legado_id}
                          onClick={() => onView(row)}
                          size="sm"
                          title={row.arquivo || row.legado_id ? "Ver o PDF da guia" : "Guia sem arquivo"}
                          type="button"
                          variant={section === "guia-legado" ? "accent" : "outline"}
                        >
                          <Eye aria-hidden="true" size={14} />{compactGuides ? null : <> {section === "guia-legado" ? "VER ARQUIVO" : "Visualizar"}</>}
                        </Button>
                      )}
                      {!(caixaActions && confirmDeleteId === row.id) && (showStandardEdit || showLocalGuideEdit || showOracleGuideEdit) && (
                        <Button
                          aria-label={compactGuides ? "Editar guia" : undefined}
                          className={compactGuides ? "mr-1 h-8 w-8 p-0" : undefined}
                          onClick={() => onEdit(row)}
                          size="sm"
                          title={compactGuides ? "Editar guia" : undefined}
                          type="button"
                          variant="warning"
                        >
                          {compactGuides ? <Pencil aria-hidden="true" size={14} /> : "Editar"}
                        </Button>
                      )}
                      {!(caixaActions && confirmDeleteId === row.id) && (canWrite || showOracleGuideDelete) && (
                        (() => {
                          const statusBlocked = section === "status" && (row.sistema || Number(row.guias_em_uso) > 0);
                          const blockTitle = row.sistema
                            ? "Status do sistema nao pode ser excluido"
                            : "Status em uso por guias de lote";
                          return (
                            <Button
                              aria-label={compactGuides ? "Excluir guia" : undefined}
                              className={compactGuides ? "h-8 w-8 p-0" : undefined}
                              disabled={statusBlocked}
                              onClick={() => (caixaActions ? setConfirmDeleteId(row.id) : onDelete(row))}
                              size="sm"
                              title={statusBlocked ? blockTitle : (compactGuides ? "Excluir guia" : undefined)}
                              type="button"
                              variant="destructive"
                            >
                              {compactGuides ? <Trash2 aria-hidden="true" size={14} /> : "Excluir"}
                            </Button>
                          );
                        })()
                      )}
                    </TableCell>
                  )}
                </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

const GUIDE_FIELD_LABELS = {
  guia: "Numero da guia",
  data_guia: "Data da guia",
  nome_motorista: "Nome do motorista",
  placa: "Placa",
  linha: "Linha",
};

const GUIDE_STATUS_OK = ["Registrada", "Concluida"];

function guideStatusIsOk(status) {
  return GUIDE_STATUS_OK.includes(status);
}

const SITUATION_STYLES = {
  success: {
    card: "border-success-border",
    banner: "border-success-border bg-success-soft text-success",
    Icon: CheckCircle2,
  },
  info: {
    card: "border-info-border",
    banner: "border-info-border bg-info-soft text-info",
    Icon: CheckCircle2,
  },
  warning: {
    card: "border-warning-border bg-warning-soft/40",
    banner: "border-warning-border bg-warning-soft text-warning",
    Icon: TriangleAlert,
  },
  danger: {
    card: "border-danger-border",
    banner: "border-danger-border bg-danger-soft text-danger",
    Icon: XCircle,
  },
  neutral: {
    card: "border-border",
    banner: "border-border bg-muted text-muted-foreground",
    Icon: Clock,
  },
};

/** Agrupa o tom da situacao do documento: ready, action, fail ou reading. */
function situationGroup(tom) {
  if (tom === "success" || tom === "info") return "ready";
  if (tom === "warning") return "action";
  if (tom === "danger") return "fail";
  return "reading";
}

function operatorProcessError(detail) {
  const text = String(detail || "").trim();
  if (
    /returned more than one/i.test(text) ||
    /MultipleObjectsReturned/i.test(text) ||
    /Traceback/i.test(text)
  ) {
    return "nao foi possivel registrar. Use Registrar guia. Se continuar, avise o suporte.";
  }
  return text.replace(/^Falha ao registrar a guia:\s*/i, "nao foi possivel registrar: ");
}

function documentSituation(item, sendError = "") {
  if (sendError && item?.situacao !== "enviada") {
    return {
      situacao: "falha_envio",
      tom: "danger",
      titulo: "Falha ao enviar",
      detalhe: sendError,
      proxima_acao: "reenviar_lote",
    };
  }
  return {
    situacao: item?.situacao || "aguardando_leitura",
    tom: item?.situacao_tom || "neutral",
    titulo: item?.situacao_titulo || item?.status_processamento_label || "Lendo documento",
    detalhe: item?.situacao_detalhe || "",
    proxima_acao: item?.proxima_acao || "nenhuma",
  };
}

function guideFormFromPreview(document, preview, initialGuia = "") {
  const payload = preview?.payload || {};
  return {
    guia: initialGuia || payload.guia || document?.codigo_detectado || "",
    data_guia: formatDateInput(payload.data_guia),
    empresa: payload.empresa || "",
    linha: payload.linha || "",
    carro: payload.carro || "",
    placa: payload.placa || "",
    matricula_motorista: payload.matricula_motorista || "",
    nome_motorista: payload.nome_motorista || "",
  };
}

function GuideRegistrationModal({
  document,
  initialGuia = "",
  initialMissingFields = [],
  navigation = null,
  onClose,
  onComplete,
  busy,
  setBusy,
  setError,
}) {
  const [form, setForm] = useState(() =>
    guideFormFromPreview(document, null, initialGuia)
  );
  const [missingFields, setMissingFields] = useState(initialMissingFields);
  const [oracleStatus, setOracleStatus] = useState("");
  const [oracleAutoHint, setOracleAutoHint] = useState("");
  const autoOracleDocId = useRef(null);
  const fileUrl = scanDocumentFileUrl(document);

  useEffect(() => {
    if (!document) return;
    let cancelled = false;
    const guiaQuery = (initialGuia || document.codigo_detectado || "").trim();

    async function loadOracleByGuia(guiaCode) {
      const result = await api(`oracle/guias/?guia=${encodeURIComponent(guiaCode)}`);
      const row = result.results?.[0];
      if (!row) {
        setOracleStatus("not_found");
        setOracleAutoHint(
          "Integracao Oracle inativa ou guia nao encontrada; configure em Integracao ou preencha manualmente."
        );
        return false;
      }
      setForm((current) => mergeOracleRowIntoForm(current, row));
      setOracleStatus("found");
      setOracleAutoHint("");
      const preview = await api(
        `documentos/${document.id}/pre-visualizar-registro/?guia=${encodeURIComponent(guiaCode)}`
      );
      if (cancelled) return true;
      setForm((current) =>
        mergeOracleRowIntoForm(guideFormFromPreview(document, preview, guiaCode), row)
      );
      setMissingFields(preview.missing_fields || []);
      setOracleStatus(preview.oracle_status || "found");
      return true;
    }

    async function bootstrap() {
      setBusy("guide-preview");
      setError("");
      setOracleAutoHint("");
      try {
        const preview = await api(
          `documentos/${document.id}/pre-visualizar-registro/?guia=${encodeURIComponent(guiaQuery)}`
        );
        if (cancelled) return;
        const nextForm = guideFormFromPreview(document, preview, initialGuia);
        setForm(nextForm);
        setMissingFields(preview.missing_fields || initialMissingFields);
        setOracleStatus(preview.oracle_status || "");

        const guia = nextForm.guia.trim();
        const previewIncomplete =
          (preview.missing_fields?.length ?? 0) > 0 || guideFormMainFieldsEmpty(nextForm);
        const shouldAutoOracle =
          guia &&
          previewIncomplete &&
          autoOracleDocId.current !== document.id &&
          (preview.oracle_status !== "found" ||
            guideFormMainFieldsEmpty(nextForm));

        if (shouldAutoOracle) {
          autoOracleDocId.current = document.id;
          setBusy("guide-oracle");
          await loadOracleByGuia(guia);
        } else if (preview.oracle_status === "found" && !guideFormMainFieldsEmpty(nextForm)) {
          setOracleAutoHint("Dados carregados do Globus.");
        } else if (guia && guideFormMainFieldsEmpty(nextForm)) {
          setOracleAutoHint(
            "Integracao Oracle inativa ou guia nao encontrada; configure em Integracao ou preencha manualmente."
          );
        }
      } catch (reason) {
        if (!cancelled) setError(reason.message);
      } finally {
        if (!cancelled) setBusy("");
      }
    }

    bootstrap();
    return () => {
      cancelled = true;
    };
  }, [document, initialGuia, initialMissingFields, setBusy, setError]);

  function fieldClass(name) {
    return missingFields.includes(name)
      ? `${inputClass} border-warning-border ring-1 ring-warning-border`
      : inputClass;
  }

  async function refreshPreview(nextGuia) {
    const preview = await api(
      `documentos/${document.id}/pre-visualizar-registro/?guia=${encodeURIComponent(nextGuia)}`
    );
    setForm(guideFormFromPreview(document, preview, form.guia));
    setMissingFields(preview.missing_fields || []);
    setOracleStatus(preview.oracle_status || "");
  }

  async function fetchOracle() {
    if (!form.guia.trim()) return;
    setBusy("guide-oracle");
    setError("");
    setOracleAutoHint("");
    try {
      const result = await api(`oracle/guias/?guia=${encodeURIComponent(form.guia.trim())}`);
      const row = result.results?.[0];
      if (!row) {
        setOracleStatus("not_found");
        setError("Guia nao encontrada no Oracle/Globus.");
        return;
      }
      setForm((current) => mergeOracleRowIntoForm(current, row));
      await refreshPreview(form.guia.trim());
      setOracleStatus("found");
      setOracleAutoHint("Dados carregados do Globus.");
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function saveFields() {
    setBusy("guide-save");
    setError("");
    try {
      await api(`documentos/${document.id}/corrigir-leitura/`, {
        method: "PATCH",
        body: JSON.stringify({ guia: form.guia.trim() }),
      });
      if (document.guia_vinculada) {
        await api(`guias-do-lote/${document.guia_vinculada}/`, {
          method: "PATCH",
          body: JSON.stringify(form),
        });
      }
      await refreshPreview(form.guia.trim());
      onComplete();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function submitRegister() {
    setBusy("guide-register");
    setError("");
    try {
      const result = await api(`documentos/${document.id}/registrar-guia/`, {
        method: "POST",
        body: JSON.stringify({ ...form, manual: true }),
      });
      setMissingFields(result.missing_fields || []);
      if (!result.ok) {
        setError(
          result.missing_fields?.length
            ? `Ainda faltam: ${result.missing_fields.map((f) => GUIDE_FIELD_LABELS[f] || f).join(", ")}`
            : "Nao foi possivel registrar a guia."
        );
      }
      onComplete(result);
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  if (!document) return null;

  return (
    <div
      className="fixed inset-0 z-50 grid animate-fade-in place-items-center bg-navy/55 p-4 backdrop-blur-sm"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <Card aria-modal="true" className="flex max-h-[94vh] w-full max-w-6xl animate-dialog-in flex-col overflow-hidden shadow-elevated" role="dialog">
        <CardHeader className="flex-row items-start justify-between gap-4 border-b border-border">
          <div className="flex min-w-0 items-start gap-3">
            <span className="editorial-icon-mark"><ClipboardCheck aria-hidden="true" size={15} /></span>
            <div className="min-w-0">
              <CardTitle>Conferir / registrar guia</CardTitle>
              <p className="mt-1 truncate text-sm text-muted-foreground">{document.nome_original}</p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {navigation ? (
              <>
                <Button disabled={Boolean(busy) || !navigation.onPrev} onClick={navigation.onPrev} size="sm" type="button" variant="outline">
                  Anterior
                </Button>
                <span className="text-xs text-muted-foreground">{navigation.index + 1} / {navigation.total}</span>
                <Button disabled={Boolean(busy) || !navigation.onNext} onClick={navigation.onNext} size="sm" type="button" variant="outline">
                  Proxima
                </Button>
              </>
            ) : null}
            <Button disabled={Boolean(busy)} onClick={onClose} size="sm" type="button" variant="outline">Fechar</Button>
          </div>
        </CardHeader>
        <CardContent className="grid min-h-0 flex-1 gap-4 overflow-y-auto pt-5 sm:pt-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)] lg:overflow-hidden">
          <div className="flex min-h-[420px] flex-col overflow-hidden rounded-xl border border-border bg-muted lg:h-full lg:min-h-0">
            {!fileUrl ? (
              <p className="m-auto p-4 text-center text-sm text-warning" role="alert">
                Este documento nao tem arquivo anexado para visualizar.
              </p>
            ) : documentIsImage(document) ? (
              <div className="min-h-0 flex-1 overflow-auto bg-card">
                <img alt="Documento digitalizado" className="mx-auto h-auto max-w-full object-contain" src={fileUrl} />
              </div>
            ) : (
              <iframe
                className="min-h-0 w-full flex-1 bg-card"
                src={`${fileUrl}#view=FitH`}
                title="Documento digitalizado"
              />
            )}
            {fileUrl ? (
              <p className="shrink-0 border-t border-border p-2 text-center text-xs text-muted-foreground">
                <a className="text-primary-strong underline" href={fileUrl} rel="noreferrer" target="_blank">Abrir PDF em nova aba</a>
              </p>
            ) : null}
          </div>
          <div className="min-h-0 space-y-3 lg:overflow-y-auto lg:pr-1">
            {document.erro_processamento && (
              <p className="rounded-lg border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger" role="alert">
                Falha na leitura: {document.erro_processamento}
              </p>
            )}
            {missingFields.length > 0 && (
              <p className="rounded-lg border border-warning-border bg-warning-soft px-3 py-2 text-sm text-warning">
                Campos faltantes: {missingFields.map((f) => GUIDE_FIELD_LABELS[f] || f).join(", ")}
              </p>
            )}
            {oracleAutoHint && (
              <p className="rounded-lg border border-info-border bg-info-soft px-3 py-2 text-sm text-info" role="status">
                {oracleAutoHint}
              </p>
            )}
            {oracleStatus && oracleStatus !== "found" && !oracleAutoHint && (
              <p className="text-xs text-muted-foreground">Oracle: {oracleStatus}</p>
            )}
            <label className="block space-y-1 text-sm font-medium">
              {GUIDE_FIELD_LABELS.guia}
              <input className={fieldClass("guia")} onChange={(e) => setForm((c) => ({ ...c, guia: e.target.value }))} value={form.guia} />
            </label>
            <label className="block space-y-1 text-sm font-medium">
              {GUIDE_FIELD_LABELS.data_guia}
              <input className={fieldClass("data_guia")} onChange={(e) => setForm((c) => ({ ...c, data_guia: e.target.value }))} type="date" value={form.data_guia || ""} />
            </label>
            <label className="block space-y-1 text-sm font-medium">Empresa<input className={inputClass} onChange={(e) => setForm((c) => ({ ...c, empresa: e.target.value }))} value={form.empresa} /></label>
            <label className="block space-y-1 text-sm font-medium">
              {GUIDE_FIELD_LABELS.linha}
              <input className={fieldClass("linha")} onChange={(e) => setForm((c) => ({ ...c, linha: e.target.value }))} value={form.linha} />
            </label>
            <label className="block space-y-1 text-sm font-medium">Carro<input className={inputClass} onChange={(e) => setForm((c) => ({ ...c, carro: e.target.value }))} value={form.carro} /></label>
            <label className="block space-y-1 text-sm font-medium">
              {GUIDE_FIELD_LABELS.placa}
              <input className={fieldClass("placa")} onChange={(e) => setForm((c) => ({ ...c, placa: e.target.value }))} value={form.placa} />
            </label>
            <label className="block space-y-1 text-sm font-medium">Matricula motorista<input className={inputClass} onChange={(e) => setForm((c) => ({ ...c, matricula_motorista: e.target.value }))} value={form.matricula_motorista} /></label>
            <label className="block space-y-1 text-sm font-medium">
              {GUIDE_FIELD_LABELS.nome_motorista}
              <input className={fieldClass("nome_motorista")} onChange={(e) => setForm((c) => ({ ...c, nome_motorista: e.target.value }))} value={form.nome_motorista} />
            </label>
            <div className="flex flex-wrap gap-2 pt-2">
              <Button disabled={Boolean(busy)} onClick={fetchOracle} size="sm" type="button" variant="outline">
                {busy === "guide-oracle" ? "Buscando..." : "Buscar no Oracle"}
              </Button>
              <Button disabled={Boolean(busy)} onClick={saveFields} size="sm" type="button" variant="outline">
                {busy === "guide-save" ? "Salvando..." : "Salvar"}
              </Button>
              <Button disabled={Boolean(busy)} onClick={submitRegister} size="sm" type="button">
                {busy === "guide-register" ? "Reenviando..." : "Tentar novamente / Reenviar"}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function DigitalizationPanel({ canWrite, canExecute = canWrite, isAdmin, onOpenConference }) {
  const confirm = useConfirm();
  const [lots, setLots] = useState([]);
  const [lotId, setLotId] = useState("");
  const [myDepartments, setMyDepartments] = useState([]);
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [documents, setDocuments] = useState([]);
  const [scanners, setScanners] = useState([]);
  const [scannerDevice, setScannerDevice] = useState("");
  const [scannerMeta, setScannerMeta] = useState({
    device_count: 0,
    network_device_count: 0,
    refreshed_at: "",
    warnings: [],
    discovery_summary: "",
  });
  const [scannerHint, setScannerHint] = useState("");
  // Resultado da ultima verificacao completa (agente deste PC + servidor).
  const [scannerCheck, setScannerCheck] = useState(null);
  const [serverDefaultDevice, setServerDefaultDevice] = useState("");
  const [serverAgent, setServerAgent] = useState(null);
  const [agentStatus, setAgentStatus] = useState("checking");
  const [agentHealth, setAgentHealth] = useState(null);
  const [agentDevices, setAgentDevices] = useState(() => readCachedAgentDevices());
  const [agentTokenDraft, setAgentTokenDraft] = useState("");
  const [findTerm, setFindTerm] = useState("");
  const [findResults, setFindResults] = useState(null);
  const serverAgentRef = useRef(null);
  const allScanners = useMemo(
    () => visibleScannerList([...scanners, ...agentDevices]),
    [scanners, agentDevices],
  );
  const selectedScanner = allScanners.find((item) => item.device === scannerDevice) || null;
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [guideCodes, setGuideCodes] = useState({});
  const [sendErrors, setSendErrors] = useState({});
  const [editingNumber, setEditingNumber] = useState({});
  const [situationFilter, setSituationFilter] = useState("all");
  const [scanSource, setScanSource] = useState("feeder");
  const [scanDpi, setScanDpi] = useState(200);
  const [batchMessage, setBatchMessage] = useState("");
  const [sendProgress, setSendProgress] = useState(null);
  const [integrationStatus, setIntegrationStatus] = useState(null);
  const [ocrStatus, setOcrStatus] = useState(null);
  const [registrationDoc, setRegistrationDoc] = useState(null);
  const [registrationContext, setRegistrationContext] = useState({
    initialGuia: "",
    initialMissingFields: [],
  });
  const scannerRefreshTimer = useRef(null);
  const scannerAbortRef = useRef(null);
  const scannerRunRef = useRef(0);
  const scannerSearchingRef = useRef(false);
  const scannerCancelledRef = useRef(false);
  const [scannerElapsed, setScannerElapsed] = useState(0);

  const loadOcrStatus = useCallback(async () => {
    try {
      const result = await api("digitalizacao/ocr-status/");
      setOcrStatus(result);
      return result;
    } catch {
      setOcrStatus({
        available: false,
        hint: "Nao foi possivel verificar o status do OCR.",
      });
      return null;
    }
  }, []);

  async function loadDocuments() {
    if (!lotId) {
      setDocuments([]);
      return [];
    }
    const query = new URLSearchParams({ lote_id: lotId });
    const list = normalizeDocumentList(await api(`documentos/?${query}`));
    setDocuments(list);
    return list;
  }

  /** Resumo em linguagem direta: quantas prontas e o que precisa de acao (Guia N: motivo). */
  function summarizeDocuments(list, sendErrorMap = {}) {
    const ordered = [...list].sort((a, b) => a.id - b.id);
    let ready = 0;
    let action = 0;
    let fail = 0;
    const problems = [];
    ordered.forEach((doc, index) => {
      const situation = documentSituation(doc, sendErrorMap[doc.id]);
      const group = situationGroup(situation.tom);
      if (group === "ready") ready += 1;
      else if (group === "action") action += 1;
      else if (group === "fail") fail += 1;
      if (group === "action" || group === "fail") {
        problems.push(`Guia ${index + 1}: ${situation.titulo}`);
      }
    });
    let message = `${ready} pronta${ready === 1 ? "" : "s"}`;
    if (action) message += `, ${action} precisa${action === 1 ? "" : "m"} de acao`;
    if (fail) message += `, ${fail} com falha`;
    if (problems.length) message += ` (${problems.join("; ")})`;
    return `${message}.`;
  }

  function formatProcessLoteMessage(result, list = []) {
    let message = list.length
      ? summarizeDocuments(list)
      : `Processados: ${result.processados ?? 0}. Registrados: ${result.registrados ?? 0}. Revisao: ${result.revisao ?? 0}.`;
    if (result.oracle_erro) {
      message += ` Oracle indisponivel em ${result.oracle_erro} guia(s) — use Tentar novamente.`;
    }
    if (result.erros?.length) {
      const guideNumber = new Map(list.map((doc, index) => [doc.id, index + 1]));
      message += ` ${result.erros
        .map((row) => {
          const number = guideNumber.get(row.documento_id);
          const who = number ? `Guia ${number}` : "Uma guia";
          return `${who}: ${operatorProcessError(row.detail)}`;
        })
        .join(" ")}`;
    }
    return message;
  }

  async function runProcessLote({ retry = false } = {}) {
    const suffix = retry ? "?reprocessar=1" : "";
    const result = await api(`lotes/${lotId}/processar-lote/${suffix}`, { method: "POST" });
    const list = await loadDocuments();
    return { ...result, documentos: list };
  }

  const applyScannerList = useCallback((result) => {
    const devices = result.devices || [];
    const count = result.device_count ?? devices.length;
    setScanners(devices);
      setScannerMeta({
        device_count: count,
        network_device_count: 0,
        refreshed_at: result.refreshed_at || "",
        warnings: result.warnings || [],
        discovery_summary: result.discovery_summary || "",
      });
    setServerDefaultDevice(result.default_device || "");
    serverAgentRef.current = result.agent || null;
    setServerAgent(result.agent || null);
    if (result.wasabi) {
      setIntegrationStatus((current) => ({ ...(current || {}), wasabi: result.wasabi }));
    }
  }, []);

  // A selecao considera servidor + agente (lista unica).
  useEffect(() => {
    setScannerDevice((current) => pickScannerDevice(allScanners, serverDefaultDevice, current));
  }, [allScanners, serverDefaultDevice]);

  // Verifica o agente deste computador e devolve um resumo do que foi encontrado.
  // Sem fresh: mostra o cache na hora, mas sempre confirma com o agente se o
  // scanner continua ligado (assim um USB desconectado some da lista).
  const loadAgent = useCallback(async ({ fresh = false } = {}) => {
    const agentCfg = serverAgentRef.current;
    if (agentCfg?.enabled === false) {
      setAgentStatus("disabled");
      setAgentDevices([]);
      return { state: "disabled", deviceCount: 0, warnings: [], error: "" };
    }
    const url = resolveAgentUrl(agentCfg?.url);
    let session = await ensureAgentAuthorized(url);
    if (session.state === "offline") {
      // Falha transitoria nao deve apagar o scanner ja detectado.
      await new Promise((resolve) => setTimeout(resolve, 1200));
      session = await ensureAgentAuthorized(url);
    }
    const token = session.token || getAgentToken();
    const state = session.state;
    const info = session.info;
    setAgentStatus(state);
    setAgentHealth(info);
    if (state !== "online") {
      // Sem agente online nao ha como garantir que o scanner ainda esta ligado.
      setAgentDevices([]);
      return { state, deviceCount: 0, warnings: [], error: "" };
    }
    const cachedDevices = fresh ? [] : readCachedAgentDevices();
    if (cachedDevices.length) setAgentDevices(cachedDevices);
    try {
      const result = await listAgentDevices(url, token, { fresh });
      const devices = toUnifiedAgentDevices(result.devices).filter(isLocalPrinterScanner);
      setAgentDevices(devices);
      writeCachedAgentDevices(devices);
      return {
        state: "online",
        deviceCount: devices.length,
        warnings: Array.isArray(result.warnings) ? result.warnings : [],
        error: "",
      };
    } catch (reason) {
      if (reason.code === "unauthorized") {
        setAgentStatus("unauthorized");
        setAgentDevices([]);
        return { state: "unauthorized", deviceCount: 0, warnings: [], error: "" };
      }
      // Erro de listagem (timeout etc.): mantem o cache para nao sumir com o scanner, mas avisa.
      if (!cachedDevices.length) setAgentDevices([]);
      return {
        state: "online",
        deviceCount: cachedDevices.length,
        warnings: [],
        error: reason.message || "Falha ao listar scanners do agente.",
      };
    }
  }, []);

  async function saveAgentToken(event) {
    event?.preventDefault?.();
    if (agentTokenDraft.trim()) setAgentToken(agentTokenDraft);
    setAgentTokenDraft("");
    setBusy("agent");
    try {
      await loadAgent();
    } finally {
      setBusy("");
    }
  }

  async function printDocument(item, viaAgent = false) {
    const fileUrl = scanDocumentFileUrl(item);
    if (!fileUrl) return;
    setBusy(`print-${item.id}`);
    setError("");
    try {
      if (viaAgent && agentStatus === "online") {
        const url = resolveAgentUrl(serverAgentRef.current?.url);
        const token = getAgentToken();
        const stationId = agentHealth?.station_id;
        let saved = [];
        if (stationId) {
          saved = await api(`estacao/dispositivos/?station_id=${encodeURIComponent(stationId)}`).catch(() => []);
        }
        // Estacao -> padrao do sistema -> unica impressora fisica instalada.
        let printerName = pickAgentPrinter(saved, null);
        if (!printerName) {
          const detected = await listAgentPrinters(url, token).catch(() => null);
          printerName = pickAgentPrinter(saved, detected);
        }
        if (!printerName) {
          throw new Error(
            "Nao foi possivel escolher a impressora: nenhuma padrao e mais de uma instalada. "
            + "Defina a padrao do sistema ou use Imprimir (navegador).",
          );
        }
        const contentBase64 = await fetchPdfAsBase64(fileUrl);
        await agentPrint(url, token, { printer: printerName, contentBase64 });
      } else {
        await printPdfUrl(fileUrl);
      }
    } catch (reason) {
      setError(reason.message || "Falha ao imprimir.");
    } finally {
      setBusy("");
    }
  }

  async function retryAgent() {
    setBusy("agent");
    try {
      await loadAgent();
    } finally {
      setBusy("");
    }
  }

  // Envia as folhas em paralelo (3 por vez) e mostra cada guia na lista assim que chega.
  async function uploadAgentPages(pages) {
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "");
    const created = new Array(pages.length);
    let next = 0;
    let done = 0;
    async function worker() {
      while (next < pages.length) {
        const index = next;
        next += 1;
        const form = new FormData();
        form.set("lote", lotId);
        const file = pageToFile(pages[index], `guia-${index + 1}.pdf`);
        form.append("arquivo", new File([file], `${stamp}-${file.name}`, { type: file.type }));
        const doc = await api("documentos/", { method: "POST", body: form });
        created[index] = doc;
        done += 1;
        setDocuments((current) => mergeDocumentLists(current, [doc]));
        setBatchMessage(`Enviando ao servidor: ${done}/${pages.length}`);
      }
    }
    await Promise.all(Array.from({ length: Math.min(3, pages.length) }, worker));
    return created;
  }

  const loadScanners = useCallback(async ({
    trackBusy = false,
    silent = false,
  } = {}) => {
    scannerAbortRef.current?.abort();
    const controller = new AbortController();
    scannerAbortRef.current = controller;
    scannerRunRef.current += 1;
    const runId = scannerRunRef.current;
    scannerCancelledRef.current = false;
    let timedOut = false;
    const ownsBusy = trackBusy || !silent;
    if (!silent) setScannerHint("");
    if (ownsBusy) setBusy("scanner-list");
    scannerSearchingRef.current = true;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, SCANNER_LOCAL_TIMEOUT_MS);
    try {
      const aborted = new Promise((_, reject) => {
        controller.signal.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")),
        );
      });
      api("integracao/status/")
        .then((status) => {
          if (status?.wasabi) {
            setIntegrationStatus((current) => ({ ...(current || {}), wasabi: status.wasabi }));
          }
        })
        .catch(() => {});
      // Visao completa: scanner ligado a este computador (agente local) e scanner
      // ligado ao servidor, consultados em paralelo. Cada fonte falha de forma
      // independente para que a outra ainda apareca.
      const serverPromise = api("digitalizacao/scanners/", { signal: controller.signal })
        .then((result) => {
          if (runId !== scannerRunRef.current) return { ok: true, deviceCount: 0, warnings: [], error: "" };
          applyScannerList(result);
          const devices = (result.devices || []).filter(isLocalPrinterScanner);
          return {
            ok: true,
            deviceCount: devices.length,
            warnings: Array.isArray(result.warnings) ? result.warnings : [],
            error: "",
          };
        })
        .catch((reason) => {
          if (reason?.name === "AbortError") throw reason;
          if (runId === scannerRunRef.current) setScanners([]);
          return { ok: false, deviceCount: 0, warnings: [], error: reason?.message || "Servidor indisponivel." };
        });
      const agentPromise = loadAgent({ fresh: trackBusy }).catch((reason) => ({
        state: "offline",
        deviceCount: 0,
        warnings: [],
        error: reason?.message || "Falha ao consultar o agente local.",
      }));
      const [server, agent] = await Promise.race([Promise.all([serverPromise, agentPromise]), aborted]);
      if (runId !== scannerRunRef.current) return;
      if (!silent) setError("");
      setScannerCheck({ checkedAt: new Date().toISOString(), server, agent });
    } catch (reason) {
      if (reason?.name !== "AbortError") throw reason;
      if (runId === scannerRunRef.current && !silent) {
        setScannerHint(
          timedOut
            ? "A busca do scanner local demorou demais. Clique em Atualizar scanner para tentar de novo."
            : scannerCancelledRef.current
              ? "Busca do scanner cancelada."
              : ""
        );
      }
    } finally {
      clearTimeout(timer);
      if (runId === scannerRunRef.current) {
        scannerSearchingRef.current = false;
        scannerAbortRef.current = null;
        if (ownsBusy) setBusy("");
      }
    }
  }, [loadAgent, applyScannerList]);

  const cancelScannerSearch = useCallback(() => {
    scannerCancelledRef.current = true;
    scannerAbortRef.current?.abort();
  }, []);

  useEffect(() => {
    if (busy !== "scanner-list") {
      setScannerElapsed(0);
      return undefined;
    }
    const started = Date.now();
    const id = setInterval(() => {
      setScannerElapsed(Math.floor((Date.now() - started) / 1000));
    }, 1000);
    return () => clearInterval(id);
  }, [busy]);

  const scheduleScannerRefresh = useCallback(() => {
    if (scannerRefreshTimer.current) clearTimeout(scannerRefreshTimer.current);
    scannerRefreshTimer.current = setTimeout(() => {
      if (scannerSearchingRef.current) return; // ja ha busca em andamento
      loadAgent()
        .then((agent) => {
          setScannerCheck((current) =>
            current ? { ...current, agent, checkedAt: new Date().toISOString() } : current,
          );
        })
        .catch(() => {});
    }, 2000);
  }, [loadAgent]);

  // Scanner local: independente de lotes/departamentos para nao esperar por eles.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      let cached = null;
      try {
        cached = JSON.parse(localStorage.getItem("redged.agentCfg") || "null");
      } catch {
        cached = null;
      }
      if (cached) {
        serverAgentRef.current = cached;
        setServerAgent(cached);
        loadScanners({ silent: true }).catch(() => {});
      }
      try {
        const cfg = await fetchAgentServerConfig(api);
        if (cancelled) return;
        try {
          localStorage.setItem("redged.agentCfg", JSON.stringify(cfg));
        } catch {
          /* ignore */
        }
        serverAgentRef.current = cfg;
        setServerAgent(cfg);
      } catch {
        /* modo agente indisponivel na API */
      }
      if (!cancelled && !cached) loadScanners({ silent: true }).catch(() => {});
    })();
    return () => {
      cancelled = true;
    };
  }, [loadScanners]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        let records = await api("lotes/");
        if (!records.length && canWrite) {
          // Sem lote nao ha onde guardar a digitalizacao: cria um automaticamente.
          try {
            const stamp = new Date().toLocaleString("pt-BR");
            const created = await api("lotes/", {
              method: "POST",
              body: JSON.stringify({ tipo_de_lote: "Guia_1", nome_do_lote: `Lote ${stamp}` }),
            });
            records = [created];
          } catch {
            /* sem permissao/departamento: o operador cria manualmente */
          }
        }
        if (!cancelled) {
          setLots(records);
          if (records.length) setLotId(String(records[0].id));
        }
      } catch (reason) {
        if (!cancelled) setError(reason.message);
      }
      try {
        const access = await api("me/departments/");
        if (!cancelled) setMyDepartments(access.departments ?? []);
      } catch {
        /* sem departamentos: o seletor simplesmente nao aparece */
      }
      if (!cancelled) loadOcrStatus().catch(() => {});
    })();
    return () => {
      cancelled = true;
    };
  }, [loadOcrStatus, canWrite]);

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") scheduleScannerRefresh();
    };
    const onFocus = () => scheduleScannerRefresh();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onFocus);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onFocus);
      if (scannerRefreshTimer.current) clearTimeout(scannerRefreshTimer.current);
    };
  }, [scheduleScannerRefresh]);

  useEffect(() => {
    loadDocuments().catch((reason) => setError(reason.message));
  }, [lotId]);

  async function refresh() {
    setError("");
    try {
      await Promise.all([loadDocuments(), loadScanners()]);
    } catch (reason) {
      setError(reason.message);
    }
  }

  async function upload(event) {
    event.preventDefault();
    if (!lotId) return;
    setBusy("upload");
    setError("");
    setBatchMessage("");
    const formElement = event.currentTarget;
    const fileInput = formElement.elements.namedItem("arquivo");
    const files =
      fileInput?.files && fileInput.files.length
        ? [...fileInput.files]
        : [];
    if (!files.length) return;
    try {
      let sent = 0;
      let readCount = 0;
      for (const file of files) {
        const form = new FormData();
        form.set("lote", lotId);
        form.append("arquivo", file);
        const created = await api("documentos/", { method: "POST", body: form });
        sent += 1;
        setDocuments((current) => mergeDocumentLists(current, [created]));
        if (created.codigo_detectado) {
          readCount += 1;
          setGuideCodes((current) => ({
            ...current,
            [created.id]: created.codigo_detectado,
          }));
        }
      }
      formElement.reset();
      setBatchMessage(
        sent === 1
          ? readCount
            ? "1 guia enviada e lida."
            : "1 guia enviada — numero nao detectado; informe manualmente."
          : `${sent} guia(s) enviada(s)${readCount ? `; ${readCount} com numero lido.` : "."}`
      );
      await loadDocuments();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function scan() {
    if (!lotId || !allScanners.length) return;
    setBusy("scanner");
    setError("");
    setBatchMessage("");
    try {
      let created;
      if (selectedScanner?.viaAgent) {
        const result = await agentScan(resolveAgentUrl(serverAgentRef.current?.url), getAgentToken(), {
          device: stripAgentPrefix(scannerDevice),
          dpi: scanDpi,
        });
        [created] = await uploadAgentPages(result.pages);
      } else {
        created = await api(`lotes/${lotId}/digitalizar/`, {
          method: "POST",
          body: JSON.stringify({ device: scannerDevice }),
        });
      }
      setDocuments((current) => mergeDocumentLists(current, [created]));
      await loadDocuments();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function scanBatch() {
    if (!lotId || !allScanners.length) return;
    setBusy("scanner-batch");
    setError("");
    setBatchMessage("");
    try {
      let scanned;
      let scannedDocuments;
      if (selectedScanner?.viaAgent) {
        const agentResult = await agentScanBatch(resolveAgentUrl(serverAgentRef.current?.url), getAgentToken(), {
          device: stripAgentPrefix(scannerDevice),
          source: scanSource,
          dpi: scanDpi,
        });
        setBatchMessage(`${agentResult.pages.length} folha(s) lida(s) pelo agente. Enviando ao servidor...`);
        scannedDocuments = await uploadAgentPages(agentResult.pages);
        scanned = scannedDocuments.length;
      } else {
        const result = await api(`lotes/${lotId}/digitalizar-lote/`, {
          method: "POST",
          body: JSON.stringify({
            device: scannerDevice,
            source: scanSource,
            dpi: scanDpi,
          }),
        });
        scanned = result.pages_scanned ?? result.documentos?.length ?? 0;
        scannedDocuments = result.documentos || [];
      }
      setDocuments((current) =>
        mergeDocumentLists(current, scannedDocuments)
      );
      setBatchMessage(
        `${scanned} pagina(s) digitalizada(s). Processando leitura (OCR/codigo de barras)...`
      );
      setBusy("process-lote");
      try {
        const processed = await runProcessLote();
        setSendErrors({});
        setBatchMessage(
          `${scanned} digitalizada(s). ${formatProcessLoteMessage(processed, processed.documentos)}`
        );
      } catch (processReason) {
        setError(processReason.message);
        setBatchMessage(
          `${scanned} digitalizada(s) — falha ao processar leitura: ${processReason.message}`
        );
        await loadDocuments();
      }
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function processBatch() {
    if (!lotId) return;
    setBusy("process-lote");
    setError("");
    setBatchMessage("");
    try {
      const result = await runProcessLote();
      setSendErrors({});
      setBatchMessage(formatProcessLoteMessage(result, result.documentos));
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function retryPending() {
    if (!lotId) return;
    setBusy("process-lote");
    setError("");
    setBatchMessage("");
    try {
      const result = await runProcessLote({ retry: true });
      setSendErrors({});
      setBatchMessage(formatProcessLoteMessage(result, result.documentos));
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  function formatSendLoteMessage(result) {
    const sent = result.enviadas ?? 0;
    const failed = result.erros?.length ?? 0;
    let message = failed
      ? `${sent} enviada${sent === 1 ? "" : "s"} ao banco; ${failed} falhou${failed === 1 ? "" : "ram"} — veja o motivo no cartao e clique em Enviar lote novamente.`
      : `${sent} guia${sent === 1 ? "" : "s"} enviada${sent === 1 ? "" : "s"} ao banco.`;
    if (result.wasabi_enviados) {
      message += ` PDFs no Wasabi: ${result.wasabi_enviados}.`;
      if (result.wasabi_detalhe?.length) {
        message += ` ${result.wasabi_detalhe
          .map((row) => `Guia ${row.guia} → ${row.chave}`)
          .join("; ")}.`;
      }
    }
    if (result.duplicadas) message += ` Duplicadas: ${result.duplicadas}.`;
    if (result.pendentes) {
      message += ` ${result.pendentes} pendente${result.pendentes === 1 ? "" : "s"} (corrija antes de enviar).`;
    }
    if (result.ignoradas) message += ` Ja enviadas antes: ${result.ignoradas}.`;
    return message;
  }

  async function removerGuiaEnviada(guiaCode) {
    const code = String(guiaCode || "").trim();
    if (!code || !lotId) return;
    const confirmed = await confirm({
      title: "Remover guia enviada?",
      description:
        `A guia ${code} sera apagada deste lote, removida da base definitiva (menu Guias) ` +
        "e o PDF correspondente sera excluido do Wasabi. Esta acao nao pode ser desfeita. " +
        "Somente numeros de teste configurados no servidor.",
      confirmLabel: "Remover",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(`remover-envio-${code}`);
    setError("");
    setBatchMessage("");
    try {
      const result = await api("integracao/guia/liberar-reenvio/", {
        method: "POST",
        body: JSON.stringify({
          guia: code,
          lote_id: Number(lotId),
          remover_do_lote: true,
        }),
      });
      setBatchMessage(result.detail || "Guia removida deste lote e do Wasabi.");
      await loadDocuments();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function sendBatchToDatabase() {
    if (!lotId) return;
    const wasabiOn =
      integrationStatus?.wasabi?.enabled && integrationStatus?.wasabi?.configured;
    const confirmed = await confirm({
      title: "Enviar lote para o banco de dados?",
      description: wasabiOn
        ? "Guias Registradas (Oracle/Globus OK ou corrigidas manualmente) serao gravadas na base definitiva e o PDF de cada uma enviado ao Wasabi. Pendentes ficam no lote para correcao."
        : "Somente as guias Registradas (confirmadas no Oracle/Globus ou corrigidas manualmente) serao enviadas. Guias com dados faltando ficam pendentes para correcao.",
      confirmLabel: "Enviar lote",
      cancelLabel: "Cancelar",
    });
    if (!confirmed) return;
    setBusy("send-lote");
    setError("");
    setBatchMessage("");
    setSendProgress({
      open: true,
      total: 0,
      index: 0,
      percent: 0,
      currentGuia: "",
      phase: "inicio",
      wasabiEnabled: wasabiOn,
      log: [],
      done: false,
      summary: null,
    });
    try {
      let finalSummary = null;
      await streamSendLote(lotId, (event) => {
        if (event.type === "start") {
          setSendProgress((current) =>
            current
              ? {
                  ...current,
                  total: event.total || 0,
                  wasabiEnabled: Boolean(event.wasabi_enabled),
                }
              : current,
          );
          return;
        }
        if (event.type === "step") {
          const total = event.total || 1;
          const index = event.index || 0;
          setSendProgress((current) => {
            if (!current) return current;
            const entry = {
              guia: event.guia,
              phase: event.phase,
              detail: event.detail,
              wasabi_key: event.wasabi_key,
            };
            return {
              ...current,
              index,
              total: event.total || current.total,
              percent: Math.min(100, Math.round((index / total) * 100)),
              currentGuia: event.guia || "",
              phase: event.phase || "",
              log: [...current.log, entry].slice(-40),
            };
          });
          return;
        }
        if (event.type === "complete") {
          finalSummary = event.summary || null;
          setSendProgress((current) =>
            current ? { ...current, done: true, percent: 100, summary: finalSummary } : current,
          );
        }
      });
      const result = finalSummary || {};
      const failures = {};
      for (const row of result.erros || []) {
        if (row.documento_id) failures[row.documento_id] = row.detail;
      }
      setSendErrors(failures);
      setBatchMessage(formatSendLoteMessage(result));
      await loadDocuments();
    } catch (reason) {
      setError(reason.message);
      setSendProgress(null);
    } finally {
      setBusy("");
    }
  }

  function openRegistrationModal(item, extra = {}) {
    setRegistrationDoc(item);
    setRegistrationContext({
      initialGuia:
        extra.initialGuia ??
        (guideCodes[item.id] ?? item.codigo_detectado ?? "").trim(),
      initialMissingFields: extra.initialMissingFields ?? [],
    });
  }

  async function processOcr(documentId) {
    setBusy(`ocr-${documentId}`);
    setError("");
    try {
      const result = await api(`documentos/${documentId}/processar-ocr/`, {
        method: "POST",
      });
      if (result.codigo_detectado) {
        setGuideCodes((current) => ({
          ...current,
          [documentId]: result.codigo_detectado,
        }));
      }
      if (result.registro_guia?.ok === false) {
        const { registro_guia: registro, ...docFields } = result;
        openRegistrationModal(docFields, {
          initialGuia:
            docFields.codigo_detectado ||
            guideCodes[documentId] ||
            "",
          initialMissingFields: registro.missing_fields || [],
        });
      }
      await loadOcrStatus();
    } catch (reason) {
      const friendly =
        reason.message && reason.message.includes("OCR indisponivel")
          ? reason.message
          : reason.message || "O OCR nao esta disponivel. Verifique Tesseract e reinicie o backend.";
      setError(friendly);
      await loadOcrStatus();
    } finally {
      await loadDocuments().catch((reason) => setError(reason.message));
      setBusy("");
    }
  }

  async function linkGuide(documentId, code) {
    setBusy(`guide-${documentId}`);
    setError("");
    try {
      await api(`documentos/${documentId}/vincular-guia/`, {
        method: "POST",
        body: JSON.stringify({ guia: code }),
      });
      setGuideCodes((current) => ({ ...current, [documentId]: "" }));
      await loadDocuments();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function registerGuideAuto(item, { manual = false, code: codeOverride = "" } = {}) {
    const code = (codeOverride || guideCodes[item.id] || item.codigo_detectado || "").trim();
    if (!code) {
      setError("Informe ou processe o codigo da guia antes de registrar.");
      return;
    }
    setBusy(`reg-${item.id}`);
    setError("");
    try {
      const result = await api(`documentos/${item.id}/registrar-guia/`, {
        method: "POST",
        body: JSON.stringify({ guia: code, manual }),
      });
      if (result.documento?.codigo_detectado) {
        setGuideCodes((current) => ({
          ...current,
          [item.id]: result.documento.codigo_detectado,
        }));
      }
      setEditingNumber((current) => ({ ...current, [item.id]: false }));
      const list = await loadDocuments();
      const updated = list.find((row) => row.id === item.id);
      if (updated) {
        const situation = documentSituation(updated);
        setBatchMessage(
          situation.situacao === "pronta"
            ? `Guia ${updated.guia_vinculada_numero || code}: pronta para enviar.`
            : `Guia ${updated.guia_vinculada_numero || code}: ${situation.titulo}. ${situation.detalhe}`
        );
      }
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  // Passo 3: abre direto a primeira guia que ainda precisa de conferencia (ou a primeira do lote).
  function reviewGuides() {
    const ordered = [...documents].sort((a, b) => a.id - b.id);
    const target =
      ordered.find((doc) => situationGroup(documentSituation(doc, sendErrors[doc.id]).tom) !== "ready")
      || ordered[0];
    if (target) openRegistrationModal(target);
  }

  function closeRegistrationModal() {
    setRegistrationDoc(null);
    setRegistrationContext({ initialGuia: "", initialMissingFields: [] });
  }

  // Navegacao Anterior/Proxima entre as guias do lote (ordem de digitalizacao).
  const registrationNavigation = useMemo(() => {
    if (!registrationDoc) return null;
    const ordered = [...documents].sort((a, b) => a.id - b.id);
    const index = ordered.findIndex((doc) => doc.id === registrationDoc.id);
    if (index < 0) return null;
    return {
      index,
      total: ordered.length,
      onPrev: index > 0 ? () => openRegistrationModal(ordered[index - 1]) : null,
      onNext: index < ordered.length - 1 ? () => openRegistrationModal(ordered[index + 1]) : null,
    };
  }, [registrationDoc, documents]);

  async function onRegistrationComplete() {
    await loadDocuments();
    if (registrationDoc) {
      const updated = (await api(`documentos/?lote_id=${lotId}`)).find(
        (row) => row.id === registrationDoc.id
      );
      if (updated?.codigo_detectado) {
        setGuideCodes((current) => ({
          ...current,
          [updated.id]: updated.codigo_detectado,
        }));
      }
      if (guideStatusIsOk(updated?.guia_vinculada_status)) {
        if (registrationNavigation?.onNext) registrationNavigation.onNext();
        else closeRegistrationModal();
      } else if (updated) {
        setRegistrationDoc(updated);
      }
    }
  }

  async function deleteDocument(item) {
    const linked = Boolean(item.guia_vinculada);
    const confirmed = await confirm({
      title: linked ? "Remover documento e guia do lote?" : "Remover documento?",
      description: linked
        ? "O PDF sera excluido e a guia deixara de aparecer na conferencia do lote. Esta acao nao pode ser desfeita."
        : "O PDF sera removido deste lote. Esta acao nao pode ser desfeita.",
      confirmLabel: "Remover",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!confirmed) {
      return;
    }
    setBusy(`delete-${item.id}`);
    setError("");
    try {
      await api(`documentos/${item.id}/`, { method: "DELETE" });
      await loadDocuments();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  const batchRunning = busy === "scanner-batch" || busy === "process-lote" || busy === "send-lote";
  const searchingScanners = busy === "scanner-list";
  const scanBusy = Boolean(busy) && !searchingScanners && busy !== "agent";

  // Ordem crescente: Guia 1, Guia 2, Guia 3 (ordem de digitalizacao).
  const orderedDocuments = useMemo(
    () => [...documents].sort((a, b) => a.id - b.id),
    [documents],
  );
  const documentPosition = useMemo(
    () => new Map(orderedDocuments.map((doc, index) => [doc.id, index + 1])),
    [orderedDocuments],
  );
  const situationCounts = useMemo(() => {
    const counts = { ready: 0, action: 0, fail: 0, reading: 0 };
    for (const doc of orderedDocuments) {
      counts[situationGroup(documentSituation(doc, sendErrors[doc.id]).tom)] += 1;
    }
    return counts;
  }, [orderedDocuments, sendErrors]);
  const visibleDocuments = useMemo(
    () =>
      situationFilter === "all"
        ? orderedDocuments
        : orderedDocuments.filter(
            (doc) => situationGroup(documentSituation(doc, sendErrors[doc.id]).tom) === situationFilter,
          ),
    [orderedDocuments, situationFilter, sendErrors],
  );

  function situationOf(item) {
    return documentSituation(item, sendErrors[item.id]);
  }

  return (
    <div className="min-w-0 animate-fade-up space-y-6 xl:space-y-8">
      <PageHeader
        description="Scanner local da impressora, leitura das guias e envio do lote."
        eyebrow="Operação"
        icon={FileUp}
        title="Digitalizacao"
      />
      <ol className="flow-strip" aria-label="Fluxo de digitalizacao">
        <li className="flow-strip-step"><span className="flow-strip-index">1</span> Digitalizar</li>
        <li aria-hidden="true" className="text-border">/</li>
        <li className="flow-strip-step"><span className="flow-strip-index">2</span> Processar</li>
        <li aria-hidden="true" className="text-border">/</li>
        <li className="flow-strip-step"><span className="flow-strip-index">3</span> Corrigir</li>
        <li aria-hidden="true" className="text-border">/</li>
        <li className="flow-strip-step"><span className="flow-strip-index">4</span> Enviar</li>
      </ol>
      <Card className={`relative min-w-0 ${batchRunning ? "border-primary/40" : ""}`}>
        <CardHeader>
          <CardTitle>Entrada</CardTitle>
        </CardHeader>
        <CardContent className="min-w-0 space-y-4 pt-4">
          <div className="grid max-w-3xl gap-3 sm:grid-cols-2">
            {myDepartments.length > 1 ? (
              <Label>
                Departamento
                <Select
                  onChange={(event) => {
                    const next = event.target.value;
                    setDepartmentFilter(next);
                    const first = lots.find((lot) => !next || String(lot.department) === next);
                    setLotId(first ? String(first.id) : "");
                  }}
                  value={departmentFilter}
                >
                  <option value="">Todos os departamentos</option>
                  {myDepartments.map((item) => <option key={item.id} value={item.id}>{item.nome}</option>)}
                </Select>
              </Label>
            ) : null}
            <Label>
              Lote
              <Select onChange={(event) => setLotId(event.target.value)} value={lotId}>
                <option value="">Selecione um lote</option>
                {lots
                  .filter((lot) => !departmentFilter || String(lot.department) === departmentFilter)
                  .map((lot) => (
                    <option key={lot.id} value={lot.id}>
                      {lot.nome_do_lote || `Lote ${lot.id}`}
                      {lot.department_nome && myDepartments.length > 1 ? ` — ${lot.department_nome}` : ""}
                    </option>
                  ))}
              </Select>
            </Label>
          </div>
          {!lots.length && <p className="text-sm text-warning">Crie um lote antes de digitalizar ou enviar arquivos.</p>}
          {canExecute && (
            <>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Label className="sm:col-span-2">
                  <span className="flex flex-wrap items-center gap-2">
                    Scanner local
                    {selectedScanner ? (
                      <Badge variant={SCANNER_LOCATIONS[scannerLocation(selectedScanner)].variant}>
                        {SCANNER_LOCATIONS[scannerLocation(selectedScanner)].label}
                      </Badge>
                    ) : null}
                  </span>
                  <Select
                    disabled={!allScanners.length}
                    onChange={(event) => {
                      const value = event.target.value;
                      setScannerDevice(value);
                      try {
                        localStorage.setItem(SCANNER_DEVICE_STORAGE_KEY, value);
                      } catch {
                        /* ignore */
                      }
                    }}
                    value={scannerDevice}
                  >
                    {allScanners.length ? groupScannersByLocation(allScanners).map((group) => (
                      <optgroup key={group.key} label={SCANNER_LOCATIONS[group.key].group}>
                        {group.items.map((scanner) => (
                          <option key={scanner.device} value={scanner.device}>
                            {scanner.description}{scannerInterfaceLabel(scanner)}
                            {scanner.connected === null ? " — conexao nao confirmada" : ""}
                          </option>
                        ))}
                      </optgroup>
                    )) : <option value="">Nenhum dispositivo encontrado</option>}
                  </Select>
                </Label>
                <Label>
                  Fonte
                  <Select onChange={(event) => setScanSource(event.target.value)} value={scanSource}>
                    <option value="feeder">Alimentador</option>
                    <option value="glass">Vidro</option>
                    <option value="duplex">Duplex</option>
                  </Select>
                </Label>
                <Label>
                  DPI
                  <Input min={75} max={1200} onChange={(event) => setScanDpi(Number(event.target.value) || 200)} type="number" value={scanDpi} />
                </Label>
              </div>
              {selectedScanner && scannerCapabilityHint(selectedScanner) ? (
                <p className="text-xs text-muted-foreground">{scannerCapabilityHint(selectedScanner)}</p>
              ) : null}
              {searchingScanners ? (
                <p className="text-xs text-info" role="status">
                  Procurando o scanner local{scannerElapsed > 0 ? ` · ${scannerElapsed}s` : ""}
                </p>
              ) : null}
              {serverAgent?.enabled !== false
              && (agentStatus === "online" || agentStatus === "unauthorized" || !allScanners.length) ? (
                <AgentBanner
                  agentUrl={resolveAgentUrl(serverAgent?.url)}
                  busy={busy === "agent"}
                  deviceCount={agentDevices.length}
                  info={agentHealth}
                  onRetry={retryAgent}
                  onSaveToken={saveAgentToken}
                  onTokenDraft={setAgentTokenDraft}
                  serverAgent={serverAgent}
                  status={agentStatus}
                  tokenDraft={agentTokenDraft}
                />
              ) : null}
              {serverAgent?.enabled === false ? <ZeroInstallDeviceNote /> : null}
              <OracleWasabiFlowNote wasabi={integrationStatus?.wasabi} />
              <div className="flex flex-wrap items-center gap-2">
                <Button disabled={!lotId || !allScanners.length || scanBusy} onClick={scanBatch} size="sm" type="button">
                  {busy === "scanner-batch" ? "Digitalizando..." : "1. Digitalizar lote"}
                </Button>
                <Button disabled={!lotId || !allScanners.length || scanBusy} onClick={scan} size="sm" type="button" variant="outline">
                  {busy === "scanner" ? "Digitalizando..." : "Uma pagina"}
                </Button>
                <Button disabled={!lotId || Boolean(busy)} onClick={processBatch} size="sm" type="button" variant="outline">
                  {busy === "process-lote" ? "Processando..." : "2. Processar"}
                </Button>
                <Button disabled={!lotId || !documents.length || Boolean(busy)} onClick={reviewGuides} size="sm" type="button" variant="outline">
                  3. Conferir guias
                </Button>
                <Button disabled={!lotId || Boolean(busy)} onClick={sendBatchToDatabase} size="sm" type="button" variant="outline">
                  {busy === "send-lote" ? "Enviando..." : "4. Enviar lote"}
                </Button>
                <Button
                  disabled={searchingScanners}
                  onClick={() => {
                    loadScanners({ trackBusy: true }).catch((reason) => {
                      setScanners([]);
                      setScannerMeta({ device_count: 0, network_device_count: 0, refreshed_at: "", warnings: [], discovery_summary: "" });
                      setScannerHint(reason.message);
                      setError(reason.message);
                    });
                  }}
                  size="sm"
                  title="Atualizar o scanner local da impressora"
                  type="button"
                  variant="ghost"
                >
                  {busy === "scanner-list" ? "Atualizando..." : "Atualizar scanner"}
                </Button>
                {busy === "scanner-list" ? (
                  <Button onClick={cancelScannerSearch} size="sm" type="button" variant="ghost">
                    Cancelar
                  </Button>
                ) : null}
              </div>
              {batchMessage && (
                <p className="text-sm text-success" role="status">{batchMessage}</p>
              )}
              {error && !searchingScanners ? (
                <p className="rounded-xl border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger" role="alert">
                  {friendlyScanError(error)}
                </p>
              ) : null}
              <ScannerDetectionStatus check={scannerCheck} deviceCount={allScanners.length} searching={searchingScanners} />
              <ScannerInstallHelp zeroInstall={serverAgent?.enabled === false} />
              <form className="flex flex-col gap-3 border-t border-border pt-4 sm:flex-row sm:items-end" onSubmit={upload}>
                <Label className="min-w-0 flex-1 text-muted-foreground">
                  Ou envie PDF ou imagem
                  <input accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" className="block w-full max-w-full cursor-pointer rounded-md border border-dashed border-border bg-transparent p-2 text-sm file:mr-3 file:cursor-pointer file:rounded-md file:border-0 file:bg-muted file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-foreground" multiple name="arquivo" required type="file" />
                </Label>
                <Button className="w-full shrink-0 sm:w-auto" disabled={!lotId || busy === "upload"} size="sm" type="submit" variant="outline">{busy === "upload" ? "Enviando..." : "Enviar"}</Button>
              </form>
            </>
          )}
          {ocrStatus && !ocrStatus.available && (
            <p className="rounded-xl border border-warning-border bg-warning-soft px-3 py-2.5 text-pretty break-words text-sm font-medium text-warning" role="status">
              OCR indisponivel neste servidor.{" "}
              {ocrStatus.hint || "Instale o Tesseract com portugues e ingles."}{" "}
              <a
                className="font-semibold text-warning underline underline-offset-2"
                href="https://github.com/UB-Mannheim/tesseract/wiki"
                rel="noopener noreferrer"
                target="_blank"
              >
                Guia Tesseract (Windows)
              </a>
            </p>
          )}
          {ocrStatus && ocrStatus.barcode_available === false && (
            <p className="rounded-xl border border-border bg-muted px-3 py-2.5 text-pretty break-words text-sm text-foreground" role="status">
              Codigo de barras indisponivel:{" "}
              {ocrStatus.barcode_hint || "verifique backend/vendor/zbar/ ou REDGED_ZBAR_DLL_DIR."}{" "}
              O OCR e o upload continuam funcionando.
            </p>
          )}
          {error && <p className="rounded-xl border border-danger-border bg-danger-soft px-3 py-2.5 text-sm text-danger" role="alert">{error}</p>}
          {scannerHint && (
            <p className="rounded-xl border border-warning-border bg-warning-soft px-3 py-2.5 text-pretty break-words text-sm font-medium text-warning" role="alert">
              {scannerHint}
            </p>
          )}
          {!allScanners.length && !scannerHint && !scannerCheck && !searchingScanners && (
            <p className="text-sm text-muted-foreground">
              Nenhum scanner detectado ainda. Clique em Atualizar scanner ou envie um arquivo.
            </p>
          )}
        </CardContent>
      </Card>
      <Card className="min-w-0">
        <CardHeader className="flex-row items-center justify-between gap-2">
          <CardTitle>
            Documentos do lote
            {documents.length ? (
              <span className="ml-2 text-sm font-normal text-muted-foreground">
                ({documents.length} documento{documents.length === 1 ? "" : "s"})
              </span>
            ) : null}
          </CardTitle>
          <Button onClick={refresh} size="sm" variant="outline">Atualizar</Button>
        </CardHeader>
        <CardContent className="space-y-4">
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={async (event) => {
              event.preventDefault();
              const term = findTerm.trim();
              if (!term) {
                setFindResults(null);
                return;
              }
              setBusy("find-guide");
              try {
                const rows = normalizeDocumentList(await api(`documentos/?q=${encodeURIComponent(term)}`));
                setFindResults(rows);
              } catch (reason) {
                setError(reason.message);
              } finally {
                setBusy("");
              }
            }}
          >
            <Label className="min-w-0 flex-1 text-xs text-muted-foreground">
              Localizar guia pelo numero
              <Input
                className="mt-1 h-9"
                onChange={(event) => setFindTerm(event.target.value)}
                placeholder="Ex.: 3026135843"
                value={findTerm}
              />
            </Label>
            <Button disabled={busy === "find-guide"} size="sm" type="submit" variant="outline">
              {busy === "find-guide" ? "Buscando..." : "Localizar"}
            </Button>
            {findResults ? (
              <Button
                onClick={() => {
                  setFindResults(null);
                  setFindTerm("");
                }}
                size="sm"
                type="button"
                variant="ghost"
              >
                Limpar
              </Button>
            ) : null}
          </form>
          {findResults ? (
            findResults.length ? (
              <ul className="divide-y divide-border rounded-lg border border-border">
                {findResults.map((row) => (
                  <li className="flex flex-wrap items-center justify-between gap-2 p-2.5 text-sm" key={row.id}>
                    <span className="min-w-0">
                      <strong>N. {row.guia_vinculada_numero || row.codigo_detectado || "—"}</strong>
                      <span className="ml-2 text-muted-foreground">Lote #{row.lote} · {row.nome_original}</span>
                    </span>
                    <Button
                      onClick={() => {
                        if (String(row.lote) !== String(lotId)) setLotId(String(row.lote));
                        openRegistrationModal(row);
                      }}
                      size="sm"
                      type="button"
                      variant="outline"
                    >
                      Abrir guia
                    </Button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">Nenhuma guia encontrada para esse numero.</p>
            )
          ) : null}
          {error ? (
            <p className="alert-editorial border-danger-border bg-danger-soft text-danger" role="alert">
              {error}
            </p>
          ) : null}
          {batchMessage ? (
            <p className="text-sm text-success" role="status">
              {batchMessage}
            </p>
          ) : null}
          {documents.length ? (
            <div className="space-y-3 rounded-lg border border-border bg-muted/40 p-3">
              <p className="text-sm font-medium text-foreground" role="status">
                {documents.length} documento{documents.length === 1 ? "" : "s"}
                {" · "}
                <span className="text-success">{situationCounts.ready} pronta{situationCounts.ready === 1 ? "" : "s"}</span>
                {" · "}
                <span className={situationCounts.action ? "text-warning" : ""}>{situationCounts.action} precisa{situationCounts.action === 1 ? "" : "m"} de acao</span>
                {" · "}
                <span className={situationCounts.fail ? "text-danger" : ""}>{situationCounts.fail} falha{situationCounts.fail === 1 ? "" : "s"}</span>
                {situationCounts.reading ? ` · ${situationCounts.reading} lendo` : ""}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {[
                  ["all", "Todas", documents.length],
                  ["ready", "Prontas", situationCounts.ready],
                  ["action", "Precisam de acao", situationCounts.action],
                  ["fail", "Falhas", situationCounts.fail],
                ].map(([key, label, count]) => (
                  <Button
                    key={key}
                    onClick={() => setSituationFilter(key)}
                    size="sm"
                    type="button"
                    variant={situationFilter === key ? "default" : "outline"}
                  >
                    {label} ({count})
                  </Button>
                ))}
                {canExecute && (situationCounts.action > 0 || situationCounts.fail > 0) ? (
                  <Button
                    disabled={Boolean(busy)}
                    onClick={retryPending}
                    size="sm"
                    type="button"
                    variant="outline"
                  >
                    {busy === "process-lote" ? "Tentando..." : "Tentar novamente pendentes"}
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null}
          {!documents.length ? (
            <EmptyState className="min-h-40" description="Digitalize ou envie arquivos para o lote selecionado." icon={FileText} title="Nenhum documento anexado a este lote." />
          ) : !visibleDocuments.length ? (
            <p className="text-sm text-muted-foreground">Nenhum documento neste filtro.</p>
          ) : visibleDocuments.map((item) => {
            const situation = situationOf(item);
            const style = SITUATION_STYLES[situation.tom] || SITUATION_STYLES.neutral;
            const StatusIcon = style.Icon;
            const position = documentPosition.get(item.id);
            const resumo = item.guia_resumo || {};
            const codeValue = guideCodes[item.id] ?? item.codigo_detectado ?? "";
            const action = situation.proxima_acao;
            const showNumberField =
              canWrite &&
              (["digitar", "usar_sugestao", "registrar"].includes(action) || editingNumber[item.id]);
            const guideNumber = item.guia_vinculada_numero || item.codigo_detectado || "";
            const summaryParts = [
              resumo.nome_motorista && `Motorista: ${resumo.nome_motorista}`,
              resumo.placa && `Placa: ${resumo.placa}`,
              resumo.linha && `Linha: ${resumo.linha}`,
              resumo.data_guia && `Data: ${new Date(`${resumo.data_guia}T00:00:00`).toLocaleDateString("pt-BR")}`,
            ].filter(Boolean);
            const busyHere = Boolean(busy);
            return (
            <article className={`rounded-lg border p-3 ${style.card}`} key={item.id}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <h3 className="text-base font-semibold text-foreground">Guia {position}</h3>
                    {guideNumber ? (
                      <span className="text-sm text-muted-foreground">N. {guideNumber}</span>
                    ) : null}
                    <a className="break-all text-xs text-primary-strong hover:underline" href={scanDocumentFileUrl(item)} rel="noreferrer" target="_blank">
                      {item.nome_original}
                    </a>
                  </div>
                </div>
                <Badge dot variant={situation.tom === "warning" ? "warning" : situation.tom}>
                  {situation.titulo}
                </Badge>
              </div>
              <div className={`mt-2 flex items-start gap-2 rounded-md border px-3 py-1.5 ${style.banner}`} role="status">
                <StatusIcon aria-hidden className="mt-0.5 shrink-0" size={16} />
                <div className="min-w-0 text-sm">
                  {summaryParts.length && ["pronta", "enviada"].includes(situation.situacao) ? (
                    <p className="break-words font-medium">{summaryParts.join(" · ")}</p>
                  ) : situation.detalhe ? (
                    <p className="break-words">{situation.detalhe}</p>
                  ) : (
                    <p className="font-medium">{situation.titulo}</p>
                  )}
                </div>
              </div>
              {item.alerta_processamento && (
                <p className="mt-2 text-xs text-warning">{item.alerta_processamento}</p>
              )}
              <div className="mt-2">
                <Button
                  disabled={busyHere}
                  onClick={() => openRegistrationModal(item)}
                  size="sm"
                  type="button"
                  variant="outline"
                >
                  <ClipboardCheck aria-hidden size={15} />
                  Conferir guia (PDF + dados)
                </Button>
              </div>
              {showNumberField && (
                <div className="mt-3 flex flex-col gap-2">
                  <Label className="text-foreground/85">
                    Numero da guia
                    <Input
                      aria-label={`Numero da guia para ${item.nome_original}`}
                      className="mt-1 h-9 min-w-0 font-normal"
                      onChange={(event) =>
                        setGuideCodes((current) => ({
                          ...current,
                          [item.id]: event.target.value,
                        }))
                      }
                      placeholder="Somente numeros (8 a 12 digitos)"
                      value={codeValue}
                    />
                  </Label>
                </div>
              )}
              {canWrite && (
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  {action === "ocr" && (
                    <Button disabled={busyHere} onClick={() => processOcr(item.id)} size="sm" type="button">
                      {busy === `ocr-${item.id}` ? "Lendo..." : "Executar OCR"}
                    </Button>
                  )}
                  {action === "usar_sugestao" && item.sugestao_numero && (
                    <Button
                      disabled={busyHere}
                      onClick={() => registerGuideAuto(item, { code: item.sugestao_numero })}
                      size="sm"
                      type="button"
                    >
                      {busy === `reg-${item.id}` ? "Registrando..." : `Usar ${item.sugestao_numero} e registrar`}
                    </Button>
                  )}
                  {["digitar", "registrar"].includes(action) && (
                    <Button
                      disabled={!codeValue.trim() || busyHere}
                      onClick={() => registerGuideAuto(item)}
                      size="sm"
                      type="button"
                    >
                      {busy === `reg-${item.id}` ? "Registrando..." : "Registrar guia"}
                    </Button>
                  )}
                  {action === "tentar_novamente" && (
                    <Button disabled={busyHere} onClick={() => registerGuideAuto(item)} size="sm" type="button">
                      {busy === `reg-${item.id}` ? "Consultando..." : "Tentar novamente"}
                    </Button>
                  )}
                  {action === "corrigir_manual" && (
                    <Button disabled={busyHere} onClick={() => openRegistrationModal(item)} size="sm" type="button">
                      Corrigir manualmente
                    </Button>
                  )}
                  {action === "conferir" && onOpenConference && lotId ? (
                    <Button disabled={busyHere} onClick={() => onOpenConference(lotId)} size="sm" type="button">
                      Conferencia de lotes
                    </Button>
                  ) : null}
                  {action === "reenviar_lote" && (
                    <Button disabled={busyHere} onClick={sendBatchToDatabase} size="sm" type="button">
                      {busy === "send-lote" ? "Enviando..." : "Enviar lote novamente"}
                    </Button>
                  )}
                  {["digitar", "usar_sugestao", "registrar", "tentar_novamente"].includes(action) && (
                    <Button disabled={busyHere} onClick={() => openRegistrationModal(item)} size="sm" type="button" variant="outline">
                      Corrigir manualmente
                    </Button>
                  )}
                  <details className="relative">
                    <summary className={`${buttonVariants({ variant: "ghost", size: "sm" })} cursor-pointer list-none`}>
                      Mais acoes
                    </summary>
                    <div className="absolute left-0 z-10 mt-1 flex min-w-48 flex-col gap-1 rounded-md border border-border bg-card p-2 shadow-lg">
                      <Button disabled={busyHere} onClick={() => printDocument(item, false)} size="sm" type="button" variant="outline">
                        <Printer aria-hidden size={15} />
                        {busy === `print-${item.id}` ? "Imprimindo..." : "Imprimir"}
                      </Button>
                      {serverAgent?.enabled !== false && agentStatus === "online" ? (
                        <Button disabled={busyHere} onClick={() => printDocument(item, true)} size="sm" type="button" variant="outline">
                          Imprimir (padrao)
                        </Button>
                      ) : null}
                      {action !== "ocr" && (
                        <Button disabled={busyHere} onClick={() => processOcr(item.id)} size="sm" type="button" variant="outline">
                          {busy === `ocr-${item.id}` ? "Processando..." : "Executar OCR"}
                        </Button>
                      )}
                      <Button
                        disabled={busyHere}
                        onClick={() => setEditingNumber((current) => ({ ...current, [item.id]: !current[item.id] }))}
                        size="sm"
                        type="button"
                        variant="outline"
                      >
                        Editar numero da guia
                      </Button>
                      {item.guia_vinculada && action !== "corrigir_manual" ? (
                        <Button disabled={busyHere} onClick={() => openRegistrationModal(item)} size="sm" type="button" variant="outline">
                          Ver / corrigir dados
                        </Button>
                      ) : null}
                      {onOpenConference && lotId && item.guia_vinculada && action !== "conferir" ? (
                        <Button disabled={busyHere} onClick={() => onOpenConference(lotId)} size="sm" type="button" variant="outline">
                          Conferencia de lotes
                        </Button>
                      ) : null}
                      <Button
                        className="border-danger-border text-danger hover:bg-danger-soft hover:text-danger"
                        disabled={busyHere}
                        onClick={() => deleteDocument(item)}
                        size="sm"
                        type="button"
                        variant="outline"
                      >
                        <Trash2 aria-hidden size={15} />
                        {busy === `delete-${item.id}` ? "Apagando..." : "Apagar"}
                      </Button>
                    </div>
                  </details>
                </div>
              )}
              {isAdmin &&
              ["duplicada", "enviada"].includes(situation.situacao) &&
              guideNumber ? (
                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border pt-3">
                  <Button
                    disabled={busyHere}
                    onClick={() => removerGuiaEnviada(guideNumber)}
                    size="sm"
                    type="button"
                    variant="outline"
                    className="border-danger-border text-danger hover:bg-danger-soft hover:text-danger"
                  >
                    {busy === `remover-envio-${guideNumber}` ? "Removendo..." : "Remover guia enviada"}
                  </Button>
                  <span className="text-xs text-muted-foreground">
                    Remove este card do lote, apaga do banco definitivo e exclui o PDF no Wasabi.
                  </span>
                </div>
              ) : null}
              {item.texto_extraido && (
                <details className="mt-3">
                  <summary className="cursor-pointer text-sm font-medium text-muted-foreground hover:text-foreground">Texto OCR para conferencia</summary>
                  <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-muted p-3 text-xs text-foreground/85">{item.texto_extraido}</pre>
                </details>
              )}
            </article>
            );
          })}
        </CardContent>
      </Card>
      {sendProgress?.open ? (
        <div
          aria-labelledby="send-lote-progress-title"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4"
          role="dialog"
        >
          <div className="w-full max-w-lg rounded-xl border border-border bg-card p-5 shadow-2xl">
            <h2 className="text-lg font-semibold text-foreground" id="send-lote-progress-title">
              {sendProgress.done ? "Envio do lote concluido" : "Enviando lote..."}
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {sendProgress.wasabiEnabled
                ? "Gravando guias no banco e enviando PDFs ao Wasabi."
                : "Gravando guias registradas na base definitiva."}
            </p>
            <div className="mt-4 h-2.5 overflow-hidden rounded-full bg-muted">
              <div
                className="h-full rounded-full bg-primary transition-[width] duration-300 ease-out"
                style={{ width: `${sendProgress.percent}%` }}
              />
            </div>
            <p className="mt-2 text-sm text-foreground">
              {sendProgress.total
                ? `${sendProgress.index} de ${sendProgress.total} guias (${sendProgress.percent}%)`
                : "Preparando envio..."}
              {sendProgress.currentGuia ? (
                <span className="text-muted-foreground">
                  {" "}
                  · Guia {sendProgress.currentGuia}
                  {sendProgress.phase
                    ? ` · ${SEND_LOTE_PHASE_LABELS[sendProgress.phase] || sendProgress.phase}`
                    : ""}
                </span>
              ) : null}
            </p>
            {sendProgress.log.length ? (
              <ul className="mt-3 max-h-52 space-y-1.5 overflow-y-auto rounded-lg border border-border bg-muted/30 p-3 text-xs">
                {sendProgress.log.map((entry, idx) => (
                  <li className="break-words" key={`${entry.guia}-${entry.phase}-${idx}`}>
                    <span className="font-medium">{entry.guia || "—"}</span>
                    {" · "}
                    {SEND_LOTE_PHASE_LABELS[entry.phase] || entry.phase}: {entry.detail}
                    {entry.wasabi_key ? (
                      <span className="block font-mono text-muted-foreground">{entry.wasabi_key}</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}
            {sendProgress.done ? (
              <div className="mt-4 flex justify-end">
                <Button onClick={() => setSendProgress(null)} size="sm" type="button">
                  Fechar
                </Button>
              </div>
            ) : (
              <p className="mt-4 text-xs text-muted-foreground">Aguarde; nao feche esta janela.</p>
            )}
          </div>
        </div>
      ) : null}
      {registrationDoc && (
        <GuideRegistrationModal
          busy={busy}
          document={registrationDoc}
          initialGuia={registrationContext.initialGuia}
          initialMissingFields={registrationContext.initialMissingFields}
          navigation={registrationNavigation}
          onClose={closeRegistrationModal}
          onComplete={onRegistrationComplete}
          setBusy={setBusy}
          setError={setError}
        />
      )}
    </div>
  );
}

function IntegrationPanel() {
  const confirm = useConfirm();
  const [status, setStatus] = useState(null);
  const [scanners, setScanners] = useState([]);
  const [oracleForm, setOracleForm] = useState({
    oracle_enabled: false,
  });
  const [ldapForm, setLdapForm] = useState({
    ldap_enabled: false,
    ldap_name: "",
    ldap_host: "",
    ldap_port: "",
    ldap_base_dn: "",
    ldap_bind_dn: "",
    ldap_use_bind: false,
    ldap_user_filter: "",
    ldap_login_attr: "",
    ldap_password: "",
    ldap_password_clear: false,
  });
  const [scannerForm, setScannerForm] = useState({
    default_scanner_device: "",
    naps2_console_path: "",
  });
  const [scannerListError, setScannerListError] = useState("");
  const [scannerListMeta, setScannerListMeta] = useState({
    device_count: 0,
    network_device_count: 0,
    refreshed_at: "",
    warnings: [],
    discovery: [],
  });
  const [serverAgent, setServerAgent] = useState(null);
  const [agentCheck, setAgentCheck] = useState({ state: "unknown", info: null });
  const [agentTokenDraft, setAgentTokenDraft] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [ldapFeedback, setLdapFeedback] = useState(null);
  const ldapFeedbackRef = useRef(null);
  const [busy, setBusy] = useState("");
  const [wasabiVerifyGuia, setWasabiVerifyGuia] = useState("");
  const [desfazerTesteGuia, setDesfazerTesteGuia] = useState("");
  const [desfazerTesteLoteId, setDesfazerTesteLoteId] = useState("");
  const [wasabiIamPolicy, setWasabiIamPolicy] = useState(null);
  const [wasabiObjectPrefix, setWasabiObjectPrefix] = useState("");
  const [wasabiObjects, setWasabiObjects] = useState([]);
  const [wasabiObjectsMeta, setWasabiObjectsMeta] = useState({
    prefix: "",
    bucket: "",
    nextToken: "",
    isTruncated: false,
  });

  async function refresh() {
    setScannerListError("");
    const [integrationStatus, scannerList] = await Promise.all([
      api("integracao/status/"),
      api("digitalizacao/scanners/").catch((reason) => {
        setScannerListError(reason.message);
        return { devices: [] };
      }),
    ]);
    setStatus(integrationStatus);
    const devices = (scannerList.devices || []).filter(isLocalPrinterScanner);
    setScanners(devices);
    setScannerListMeta({
      device_count: devices.length,
      network_device_count: 0,
      refreshed_at: scannerList.refreshed_at || "",
      warnings: scannerList.warnings || [],
      discovery: scannerList.discovery || [],
    });
    setServerAgent(scannerList.agent || null);
    setOracleForm({
      oracle_enabled: integrationStatus.oracle.enabled,
    });
    const ldap = integrationStatus.ldap || {};
    setLdapForm({
      ldap_enabled: Boolean(ldap.enabled),
      ldap_name: "",
      ldap_host: "",
      ldap_port: "",
      ldap_base_dn: "",
      ldap_bind_dn: "",
      ldap_use_bind: false,
      ldap_user_filter: "",
      ldap_login_attr: "",
      ldap_password: "",
      ldap_password_clear: false,
    });
    setScannerForm({
      default_scanner_device: integrationStatus.scanner.default_device || "",
      naps2_console_path: integrationStatus.scanner.naps2_console_path || "",
    });
  }

  async function listScannersNow() {
    setScannerListError("");
    setBusy("scanner-list");
    try {
      const scannerList = await api("digitalizacao/scanners/?local=1");
      const devices = (scannerList.devices || []).filter(isLocalPrinterScanner);
      setScanners(devices);
      setScannerListMeta({
        device_count: devices.length,
        network_device_count: 0,
        refreshed_at: scannerList.refreshed_at || "",
        warnings: scannerList.warnings || [],
        discovery: scannerList.discovery || [],
      });
      setServerAgent(scannerList.agent || null);
    } catch (reason) {
      setScanners([]);
      setScannerListMeta({ device_count: 0, network_device_count: 0, refreshed_at: "", warnings: [], discovery: [] });
      setScannerListError(reason.message);
    } finally {
      setBusy("");
    }
  }

  useEffect(() => {
    refresh().catch((reason) => setError(reason.message));
  }, []);

  async function testAgent() {
    setBusy("agent");
    try {
      setAgentCheck(await checkAgent(resolveAgentUrl(serverAgent?.url), getAgentToken()));
    } finally {
      setBusy("");
    }
  }

  async function saveAgentToken() {
    setAgentToken(agentTokenDraft);
    setAgentTokenDraft("");
    await testAgent();
  }

  async function saveOracle(event) {
    event.preventDefault();
    setBusy("oracle-save");
    setError("");
    setMessage("");
    try {
      await api("integracao/oracle/", {
        method: "PUT",
        body: JSON.stringify({ oracle_enabled: oracleForm.oracle_enabled }),
      });
      setMessage("Integracao Oracle atualizada.");
      await refresh();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  function showLdapFeedback(type, text) {
    setLdapFeedback({ type, text });
  }

  useEffect(() => {
    if (!ldapFeedback) return;
    ldapFeedbackRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [ldapFeedback]);

  async function saveLdap(event) {
    event.preventDefault();
    setBusy("ldap-save");
    setError("");
    setMessage("");
    setLdapFeedback(null);
    try {
      const payload = {
        ldap_enabled: ldapForm.ldap_enabled,
        ldap_password_clear: ldapForm.ldap_password_clear,
      };
      const filled = {
        ldap_name: String(ldapForm.ldap_name || "").trim(),
        ldap_host: String(ldapForm.ldap_host || "").trim(),
        ldap_base_dn: String(ldapForm.ldap_base_dn || "").trim(),
        ldap_bind_dn: String(ldapForm.ldap_bind_dn || "").trim(),
        ldap_user_filter: String(ldapForm.ldap_user_filter || "").trim(),
        ldap_login_attr: String(ldapForm.ldap_login_attr || "").trim(),
      };
      Object.entries(filled).forEach(([key, value]) => {
        if (value) payload[key] = value;
      });
      const portValue = String(ldapForm.ldap_port || "").trim();
      if (portValue) payload.ldap_port = Number(portValue) || 389;
      const reconfiguring = Boolean(
        filled.ldap_host ||
          filled.ldap_base_dn ||
          filled.ldap_bind_dn ||
          filled.ldap_user_filter ||
          filled.ldap_login_attr ||
          portValue ||
          ldapForm.ldap_password
      );
      if (reconfiguring) payload.ldap_use_bind = ldapForm.ldap_use_bind;
      if (ldapForm.ldap_password) payload.ldap_password = ldapForm.ldap_password;
      await api("integracao/ldap/", { method: "PUT", body: JSON.stringify(payload) });
      const okText = "Diretorio LDAP salvo com sucesso.";
      setMessage(okText);
      showLdapFeedback("ok", okText);
      await refresh();
    } catch (reason) {
      setError(reason.message);
      showLdapFeedback("error", reason.message);
    } finally {
      setBusy("");
    }
  }

  async function testLdap() {
    setBusy("ldap-test");
    setError("");
    setMessage("");
    setLdapFeedback(null);
    try {
      const result = await api("integracao/ldap/test/", { method: "POST" });
      const okText = result.detail || "Conexao LDAP OK.";
      setMessage(okText);
      showLdapFeedback("ok", okText);
    } catch (reason) {
      setError(reason.message);
      showLdapFeedback("error", reason.message);
    } finally {
      setBusy("");
    }
  }

  async function testOracle() {
    setBusy("oracle-test");
    setError("");
    setMessage("");
    try {
      const result = await api("integracao/oracle/test/", { method: "POST" });
      setMessage(result.detail || "Conexao Oracle OK.");
      await refresh();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function testWasabi() {
    setBusy("wasabi-test");
    setError("");
    setMessage("");
    try {
      const result = await api("integracao/wasabi/test/", { method: "POST" });
      const perms = result.permissions || {};
      const permLine = perms.delete_object
        ? "Permissoes: listar OK · apagar OK."
        : `Permissoes: listar ${perms.list_bucket ? "OK" : "negado"} · apagar ${
            perms.delete_object ? "OK" : "NEGADO (ajuste IAM)"
          }.`;
      setMessage(
        [result.detail || "Bucket Wasabi acessivel.", permLine].filter(Boolean).join(" "),
      );
      await refresh();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function loadWasabiIamPolicy() {
    setBusy("wasabi-iam");
    setError("");
    try {
      const result = await api("integracao/wasabi/politica-iam/");
      setWasabiIamPolicy(result);
      if (!result.permissions?.delete_object) {
        setMessage(
          "DeleteObject ainda negado. Cole a politica abaixo no sub-usuario Wasabi da chave do .env.",
        );
      }
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function desfazerEnvioTesteIntegracao(event) {
    event.preventDefault();
    const guia = desfazerTesteGuia.trim();
    const loteRaw = desfazerTesteLoteId.trim();
    if (!guia || !loteRaw) return;
    const loteId = Number(loteRaw);
    if (!Number.isFinite(loteId) || loteId <= 0) {
      setError("Informe um ID de lote valido.");
      return;
    }
    const confirmed = await confirm({
      title: "Desfazer envio de teste?",
      description:
        `Guia ${guia} no lote ${loteId}: remove da base definitiva, Wasabi (se houver) ` +
        "e volta o status no lote para Registrada. Somente numeros na allowlist do servidor.",
      confirmLabel: "Desfazer envio",
      cancelLabel: "Cancelar",
    });
    if (!confirmed) return;
    setBusy("desfazer-teste");
    setError("");
    setMessage("");
    try {
      const result = await api("integracao/guia/liberar-reenvio/", {
        method: "POST",
        body: JSON.stringify({ guia, lote_id: loteId, remover_do_lote: true }),
      });
      setMessage(result.detail || "Guia removida do lote e do Wasabi.");
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function loadWasabiObjects({ append = false } = {}) {
    setBusy(append ? "wasabi-list-more" : "wasabi-list");
    setError("");
    try {
      const query = new URLSearchParams({ max_keys: "50" });
      const suffix = wasabiObjectPrefix.trim();
      if (suffix) query.set("prefix", suffix);
      if (append && wasabiObjectsMeta.nextToken) {
        query.set("continuation_token", wasabiObjectsMeta.nextToken);
      }
      const result = await api(`integracao/wasabi/objetos/?${query}`);
      const rows = result.objects || [];
      setWasabiObjects((current) => (append ? [...current, ...rows] : rows));
      setWasabiObjectsMeta({
        prefix: result.prefix || "",
        bucket: result.bucket || "",
        nextToken: result.next_continuation_token || "",
        isTruncated: Boolean(result.is_truncated),
      });
      if (!append) {
        setMessage(result.detail || "Lista atualizada.");
      }
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function deleteWasabiObject(key) {
    const confirmed = await confirm({
      title: "Apagar arquivo no Wasabi?",
      description: `Remove permanentemente o objeto ${key} do bucket.`,
      confirmLabel: "Apagar",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(`wasabi-del-${key}`);
    setError("");
    setMessage("");
    try {
      const result = await api("integracao/wasabi/objetos/apagar/", {
        method: "POST",
        body: JSON.stringify({ key }),
      });
      setWasabiObjects((current) => current.filter((row) => row.key !== key));
      setMessage(result.detail || "Objeto removido do Wasabi.");
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function verifyWasabiGuide(event) {
    event.preventDefault();
    const guia = wasabiVerifyGuia.trim();
    if (!guia) return;
    setBusy("wasabi-verify");
    setError("");
    setMessage("");
    try {
      const result = await api(
        `integracao/wasabi/verificar/?guia=${encodeURIComponent(guia)}`
      );
      const size =
        result.content_length != null
          ? ` · ${Math.round(result.content_length / 1024)} KB`
          : "";
      const when = result.last_modified ? ` · ${result.last_modified}` : "";
      setMessage(
        `Wasabi OK — guia ${result.guia}: ${result.wasabi_key || result.key}${size}${when}`
      );
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  async function saveScanner(event) {
    event.preventDefault();
    setBusy("scanner-save");
    setError("");
    setMessage("");
    try {
      await api("integracao/scanner/", {
        method: "PUT",
        body: JSON.stringify({
          default_scanner_device: scannerForm.default_scanner_device,
          naps2_console_path: scannerForm.naps2_console_path,
        }),
      });
      setMessage("Scanner padrao atualizado.");
      await refresh();
    } catch (reason) {
      setError(reason.message);
    } finally {
      setBusy("");
    }
  }

  const inputClass = "h-10 w-full rounded-lg border border-border bg-card px-3 text-sm";

  return (
    <div className="min-w-0 animate-fade-up space-y-6 xl:space-y-8">
      <PageHeader
        description="Status das conexoes e o scanner local da impressora."
        eyebrow="Administração"
        icon={Plug}
        title="Integracao"
      />
      {error && <p className="alert-editorial border-danger-border bg-danger-soft text-danger" role="alert">{error}</p>}
      {message && <p className="alert-editorial border-success-border bg-success-soft text-success">{message}</p>}
      {status && (
        <Card className="min-w-0">
          <CardHeader><CardTitle>Status</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm text-foreground/85">
            <p>Oracle configurado: {status.oracle.configured ? "sim" : "nao"}</p>
            <p>Oracle conectado: {status.oracle.connected === null ? "use Testar conexao" : status.oracle.connected ? "sim" : "nao"}</p>
            {status.ldap ? (
              <>
                <p className="pt-2 border-t border-border">
                  LDAP: {status.ldap.enabled ? "ligado" : "desligado"} · configurado:{" "}
                  {status.ldap.configured ? "sim" : "nao"}
                  {status.ldap.use_bind ? " · bind ativo" : ""}
                </p>
                <p>Senha de bind armazenada: {status.ldap.password_stored ? "sim" : "nao"}</p>
              </>
            ) : null}
            {status.wasabi ? (
              <>
                <p className="pt-2 border-t border-border">
                  Wasabi: {status.wasabi.enabled ? "ligado" : "desligado"} · configurado:{" "}
                  {status.wasabi.configured ? "sim" : "nao"}
                  {status.wasabi.bucket ? ` · bucket ${status.wasabi.bucket}` : ""}
                </p>
                <p>
                  Bucket acessivel:{" "}
                  {status.wasabi.reachable === null
                    ? "— (ligue e configure Wasabi ou use Testar Wasabi)"
                    : status.wasabi.reachable
                      ? "sim"
                      : "nao"}
                </p>
                <div className="flex flex-wrap gap-2 pt-1">
                  <Button
                    disabled={Boolean(busy) || !status.wasabi.configured}
                    onClick={testWasabi}
                    type="button"
                    variant="outline"
                  >
                    {busy === "wasabi-test" ? "Testando..." : "Testar Wasabi"}
                  </Button>
                  <Button
                    disabled={Boolean(busy) || !status.wasabi.configured}
                    onClick={loadWasabiIamPolicy}
                    type="button"
                    variant="outline"
                  >
                    {busy === "wasabi-iam" ? "Carregando..." : "Politica IAM (apagar PDFs)"}
                  </Button>
                </div>
                {wasabiIamPolicy?.iam_policy ? (
                  <div className="mt-3 space-y-2 rounded-lg border border-border bg-muted/40 p-3 text-xs">
                    <p className="font-medium text-foreground">{wasabiIamPolicy.instrucoes}</p>
                    <p className="text-muted-foreground">
                      Bucket: {wasabiIamPolicy.bucket} · prefixo: {wasabiIamPolicy.key_prefix || "—"}
                      {" · "}
                      Apagar: {wasabiIamPolicy.permissions?.delete_object ? "permitido" : "negado"}
                    </p>
                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-card p-2 font-mono text-[0.65rem] leading-relaxed">
                      {JSON.stringify(wasabiIamPolicy.iam_policy, null, 2)}
                    </pre>
                  </div>
                ) : null}
                <p className="text-xs text-muted-foreground">
                  Credenciais via <code className="text-[0.7rem]">REDGED_WASABI_*</code> no{" "}
                  <code className="text-[0.7rem]">backend/.env</code>. Upload ao clicar Enviar lote.{" "}
                  Para apagar no app, a chave Wasabi precisa de <code className="text-[0.7rem]">s3:DeleteObject</code>.{" "}
                  <a className="font-medium text-primary-strong underline" href={ORACLE_WASABI_FLOW_HREF} rel="noopener noreferrer" target="_blank">
                    Fluxo Oracle → Wasabi
                  </a>
                </p>
              </>
            ) : null}
          </CardContent>
        </Card>
      )}
      {status?.wasabi?.configured ? (
        <Card className="min-w-0">
          <CardHeader><CardTitle>Wasabi — Verificar envio</CardTitle></CardHeader>
          <CardContent className="min-w-0">
            <p className="mb-4 text-sm text-muted-foreground">
              Confirme se o PDF de uma guia ja enviada ao banco esta no bucket (sem acesso ao painel Wasabi).
            </p>
            <form className="flex flex-col gap-3 sm:flex-row sm:items-end" onSubmit={verifyWasabiGuide}>
              <label className="block min-w-0 flex-1 space-y-1 text-sm font-medium">
                Numero da guia
                <input
                  className={inputClass}
                  onChange={(event) => setWasabiVerifyGuia(event.target.value)}
                  placeholder="Ex.: 4700123456"
                  value={wasabiVerifyGuia}
                />
              </label>
              <Button disabled={Boolean(busy) || !wasabiVerifyGuia.trim()} type="submit">
                {busy === "wasabi-verify" ? "Verificando..." : "Verificar"}
              </Button>
            </form>
          </CardContent>
        </Card>
      ) : null}
      {status?.wasabi?.configured ? (
        <Card className="min-w-0">
          <CardHeader><CardTitle>Wasabi — Objetos no bucket</CardTitle></CardHeader>
          <CardContent className="min-w-0 space-y-4">
            <p className="text-sm text-muted-foreground">
              Lista PDFs sob o prefixo do servidor (ex.: redged/). Use filtro por lote para reduzir
              o volume (ex.: 13924/).
            </p>
            <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
              <label className="block min-w-0 flex-1 space-y-1 text-sm font-medium sm:max-w-xs">
                Filtro (lote/pasta)
                <input
                  className={inputClass}
                  onChange={(event) => setWasabiObjectPrefix(event.target.value)}
                  placeholder="Ex.: 13924/"
                  value={wasabiObjectPrefix}
                />
              </label>
              <Button
                disabled={Boolean(busy) && busy !== "wasabi-list-more"}
                onClick={() => loadWasabiObjects({ append: false })}
                type="button"
              >
                {busy === "wasabi-list" ? "Carregando..." : "Atualizar lista"}
              </Button>
            </div>
            {wasabiObjectsMeta.prefix ? (
              <p className="text-xs text-muted-foreground">
                Bucket: {wasabiObjectsMeta.bucket || status.wasabi.bucket || "—"} · prefixo:{" "}
                {wasabiObjectsMeta.prefix}
              </p>
            ) : null}
            {wasabiObjects.length ? (
              <div className="overflow-x-auto rounded-lg border border-border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Chave</TableHead>
                      <TableHead className="whitespace-nowrap">Tamanho</TableHead>
                      <TableHead className="whitespace-nowrap">Modificado</TableHead>
                      <TableHead className="text-right">Acoes</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {wasabiObjects.map((row) => (
                      <TableRow key={row.key}>
                        <TableCell className="max-w-md break-all font-mono text-xs">{row.key}</TableCell>
                        <TableCell className="whitespace-nowrap text-sm">
                          {row.size != null ? `${Math.round(row.size / 1024)} KB` : "—"}
                        </TableCell>
                        <TableCell className="whitespace-nowrap text-sm text-muted-foreground">
                          {row.last_modified
                            ? new Date(row.last_modified).toLocaleString("pt-BR")
                            : "—"}
                        </TableCell>
                        <TableCell className="text-right">
                          <Button
                            className="border-danger-border text-danger hover:bg-danger-soft hover:text-danger"
                            disabled={Boolean(busy)}
                            onClick={() => deleteWasabiObject(row.key)}
                            size="sm"
                            type="button"
                            variant="outline"
                          >
                            {busy === `wasabi-del-${row.key}` ? "Apagando..." : "Apagar"}
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                Nenhum objeto listado. Clique em Atualizar lista.
              </p>
            )}
            {wasabiObjectsMeta.isTruncated && wasabiObjectsMeta.nextToken ? (
              <Button
                disabled={Boolean(busy)}
                onClick={() => loadWasabiObjects({ append: true })}
                type="button"
                variant="outline"
              >
                {busy === "wasabi-list-more" ? "Carregando..." : "Carregar mais"}
              </Button>
            ) : null}
          </CardContent>
        </Card>
      ) : null}
      <Card className="min-w-0">
        <CardHeader><CardTitle>Guias de teste — Desfazer envio</CardTitle></CardHeader>
        <CardContent className="min-w-0">
          <p className="mb-4 text-sm text-muted-foreground">
            Remove a guia da base definitiva e reverte Concluida/Duplicada para Registrada no lote.
            Somente numeros listados em REDGED_TEST_GUIA_NUMEROS no servidor.
          </p>
          <form className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end" onSubmit={desfazerEnvioTesteIntegracao}>
            <label className="block min-w-0 flex-1 space-y-1 text-sm font-medium sm:min-w-[12rem]">
              Numero da guia
              <input
                className={inputClass}
                onChange={(event) => setDesfazerTesteGuia(event.target.value)}
                placeholder="Ex.: 4726712544"
                value={desfazerTesteGuia}
              />
            </label>
            <label className="block min-w-0 flex-1 space-y-1 text-sm font-medium sm:max-w-[10rem]">
              ID do lote
              <input
                className={inputClass}
                inputMode="numeric"
                onChange={(event) => setDesfazerTesteLoteId(event.target.value)}
                placeholder="Ex.: 13924"
                value={desfazerTesteLoteId}
              />
            </label>
            <Button
              disabled={Boolean(busy) || !desfazerTesteGuia.trim() || !desfazerTesteLoteId.trim()}
              type="submit"
              variant="outline"
            >
              {busy === "desfazer-teste" ? "Desfazendo..." : "Desfazer envio de teste"}
            </Button>
          </form>
        </CardContent>
      </Card>
      <Card className="min-w-0">
        <CardHeader><CardTitle>Oracle / Globus</CardTitle></CardHeader>
        <CardContent className="min-w-0 space-y-4">
          <p className="text-sm text-muted-foreground">
            Host, usuario e senha ficam no servidor. Aqui so e possivel ligar, desligar ou testar a conexao.
          </p>
          <form className="grid gap-4" onSubmit={saveOracle}>
            <label className="flex items-center gap-2 text-sm font-medium">
              <input checked={oracleForm.oracle_enabled} onChange={(event) => setOracleForm({ oracle_enabled: event.target.checked })} type="checkbox" />
              Integracao Oracle ativa
            </label>
            <div className="flex flex-wrap gap-2">
              <Button disabled={Boolean(busy)} type="submit">{busy === "oracle-save" ? "Salvando..." : "Salvar"}</Button>
              <Button disabled={Boolean(busy)} onClick={testOracle} type="button" variant="outline">{busy === "oracle-test" ? "Testando..." : "Testar conexao"}</Button>
            </div>
          </form>
        </CardContent>
      </Card>
      <Card className="min-w-0">
        <CardHeader><CardTitle>Diretorio LDAP</CardTitle></CardHeader>
        <CardContent className="min-w-0">
          <p className="mb-4 text-sm text-muted-foreground">
            Login corporativo (UCS/LDAP). Os campos abaixo nao exibem valores ja salvos (evita expor host, BaseDN e RootDN).
            Deixe um campo vazio para manter o que ja esta no servidor; preencha apenas o que for alterar.
            A senha de bind fica cifrada. Contas locais continuam validas se o LDAP estiver fora.
          </p>
          <form className="grid gap-4 md:grid-cols-2" onSubmit={saveLdap}>
            <label className="flex items-center gap-2 text-sm font-medium md:col-span-2">
              <input
                checked={ldapForm.ldap_enabled}
                onChange={(event) => setLdapForm((current) => ({ ...current, ldap_enabled: event.target.checked }))}
                type="checkbox"
              />
              Integracao LDAP ativa
            </label>
            <label className="block space-y-1 text-sm font-medium">
              Nome
              <input className={inputClass} onChange={(event) => setLdapForm((current) => ({ ...current, ldap_name: event.target.value }))} value={ldapForm.ldap_name} />
            </label>
            <label className="block space-y-1 text-sm font-medium">
              Servidor
              <input className={inputClass} onChange={(event) => setLdapForm((current) => ({ ...current, ldap_host: event.target.value }))} value={ldapForm.ldap_host} />
            </label>
            <label className="block space-y-1 text-sm font-medium">
              Porta LDAP
              <input
                className={inputClass}
                onChange={(event) => setLdapForm((current) => ({ ...current, ldap_port: event.target.value }))}
                type="number"
                value={ldapForm.ldap_port}
              />
            </label>
            <label className="block space-y-1 text-sm font-medium">
              Campo de login
              <input className={inputClass} onChange={(event) => setLdapForm((current) => ({ ...current, ldap_login_attr: event.target.value }))} value={ldapForm.ldap_login_attr} />
            </label>
            <label className="block space-y-1 text-sm font-medium md:col-span-2">
              BaseDN
              <input className={inputClass} onChange={(event) => setLdapForm((current) => ({ ...current, ldap_base_dn: event.target.value }))} value={ldapForm.ldap_base_dn} />
            </label>
            <label className="block space-y-1 text-sm font-medium md:col-span-2">
              Filtro do usuario (%s = login)
              <textarea
                className={inputClass}
                onChange={(event) => setLdapForm((current) => ({ ...current, ldap_user_filter: event.target.value }))}
                rows={2}
                value={ldapForm.ldap_user_filter}
              />
            </label>
            <label className="flex items-center gap-2 text-sm font-medium md:col-span-2">
              <input
                checked={ldapForm.ldap_use_bind}
                onChange={(event) => setLdapForm((current) => ({ ...current, ldap_use_bind: event.target.checked }))}
                type="checkbox"
              />
              Usar Bind (ligacoes nao anonimas)
            </label>
            <label className="block space-y-1 text-sm font-medium md:col-span-2">
              RootDN
              <input className={inputClass} onChange={(event) => setLdapForm((current) => ({ ...current, ldap_bind_dn: event.target.value }))} value={ldapForm.ldap_bind_dn} />
            </label>
            <label className="block space-y-1 text-sm font-medium md:col-span-2">
              Senha (deixe vazio para manter)
              <input
                autoComplete="off"
                className={inputClass}
                name="ldap-bind-password"
                onChange={(event) => setLdapForm((current) => ({ ...current, ldap_password: event.target.value }))}
                type="password"
                value={ldapForm.ldap_password}
              />
            </label>
            <label className="flex items-center gap-2 text-sm font-medium md:col-span-2">
              <input
                checked={ldapForm.ldap_password_clear}
                onChange={(event) => setLdapForm((current) => ({ ...current, ldap_password_clear: event.target.checked }))}
                type="checkbox"
              />
              Limpar senha armazenada
            </label>
            {ldapFeedback ? (
              <p
                ref={ldapFeedbackRef}
                className={
                  ldapFeedback.type === "ok"
                    ? "alert-editorial border-success-border bg-success-soft text-success md:col-span-2"
                    : "alert-editorial border-danger-border bg-danger-soft text-danger md:col-span-2"
                }
                role={ldapFeedback.type === "error" ? "alert" : "status"}
              >
                {ldapFeedback.text}
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2 md:col-span-2">
              <Button disabled={Boolean(busy)} type="submit">{busy === "ldap-save" ? "Salvando..." : "Salvar LDAP"}</Button>
              <Button disabled={Boolean(busy)} onClick={testLdap} type="button" variant="outline">{busy === "ldap-test" ? "Testando..." : "Testar conexao"}</Button>
            </div>
          </form>
        </CardContent>
      </Card>
      <Card className="min-w-0">
        <CardHeader><CardTitle>Scanner local da impressora</CardTitle></CardHeader>
        <CardContent className="min-w-0">
          <form className="grid gap-4 md:grid-cols-2" onSubmit={saveScanner}>
            <label className="block space-y-1 text-sm font-medium md:col-span-2">NAPS2.Console.exe (opcional)<input className={inputClass} onChange={(event) => setScannerForm((current) => ({ ...current, naps2_console_path: event.target.value }))} placeholder="C:\Program Files\NAPS2\NAPS2.Console.exe" value={scannerForm.naps2_console_path} /></label>
            <label className="block space-y-1 text-sm font-medium md:col-span-2">
              Dispositivo padrao
              <select className={inputClass} onChange={(event) => setScannerForm((current) => ({ ...current, default_scanner_device: event.target.value }))} value={scannerForm.default_scanner_device}>
                <option value="">Selecione apos detectar</option>
                {scanners.map((scanner) => (
                  <option key={scanner.device} value={scanner.device}>
                    {scanner.description}{scannerInterfaceLabel(scanner)} ({scanner.device})
                  </option>
                ))}
              </select>
            </label>
            {scannerListMeta.device_count > 0 && (
              <p className="text-sm text-muted-foreground md:col-span-2">
                {scannerCountMessage(scanners.length)}
              </p>
            )}
            {scannerListMeta.refreshed_at && scannerListMeta.device_count === 0 && !scannerListError && (
              <p className="text-pretty break-words text-sm font-medium text-warning md:col-span-2" role="status">
                Nenhum scanner ou dispositivo de digitalizacao encontrado na maquina do servidor
                {" "}(verificado as {formatCheckTime(scannerListMeta.refreshed_at) || "agora"}).
              </p>
            )}
            {scannerListMeta.warnings?.length > 0 && (
              <p className="text-pretty break-words text-sm text-warning md:col-span-2" role="status">
                {scannerListMeta.warnings.join(" ")}
              </p>
            )}
            {scannerListError && <p className="text-pretty break-words text-sm text-warning md:col-span-2" role="status">{scannerListError}</p>}
            {serverAgent?.enabled === false ? (
              <ZeroInstallDeviceNote className="text-sm md:col-span-2" />
            ) : null}
            {serverAgent?.enabled !== false ? (
            <div className="space-y-2 rounded-lg border border-border p-3 md:col-span-2">
              <p className="text-sm font-semibold text-foreground">Agente deste computador</p>
              <p className="text-pretty text-xs text-muted-foreground">
                Use o agente somente se a impressora estiver ligada a este PC e o servidor for outra maquina.
                URL: {resolveAgentUrl(serverAgent?.url)}
                {serverAgent?.download_url ? <> · <a className="font-medium text-primary-strong underline" href={serverAgent.download_url} rel="noreferrer" target="_blank">download</a></> : null}
                {" "}— o token fica somente neste navegador.
              </p>
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <Input autoComplete="off" onChange={(event) => setAgentTokenDraft(event.target.value)} placeholder="Token de pareamento" type="password" value={agentTokenDraft} />
                <Button disabled={!agentTokenDraft.trim() || Boolean(busy)} onClick={saveAgentToken} size="toolbar" type="button" variant="outline">Salvar token</Button>
                <Button disabled={Boolean(busy)} onClick={testAgent} size="toolbar" type="button" variant="outline">{busy === "agent" ? "Testando..." : "Testar agente"}</Button>
              </div>
              {agentCheck.state !== "unknown" && (
                <p className="text-sm" role="status">
                  <Badge variant={agentCheck.state === "online" ? "success" : agentCheck.state === "unauthorized" ? "warning" : "danger"}>
                    {agentCheck.state === "online" ? "online" : agentCheck.state === "unauthorized" ? "token invalido" : "nao detectado"}
                  </Badge>
                  {agentCheck.info ? <span className="ml-2 text-muted-foreground">v{agentCheck.info.version} · {agentCheck.info.platform}</span> : null}
                </p>
              )}
            </div>
            ) : null}
            <div className="flex flex-wrap gap-2 md:col-span-2">
              <Button disabled={Boolean(busy)} size="toolbar" type="submit">{busy === "scanner-save" ? "Salvando..." : "Salvar scanner"}</Button>
              <Button disabled={Boolean(busy)} onClick={() => listScannersNow()} size="toolbar" type="button" variant="outline">{busy === "scanner-list" ? "Listando..." : "Listar scanner local"}</Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}

function formatReportDay(isoDate) {
  if (!isoDate) {
    return "";
  }
  const parts = String(isoDate).split("-");
  if (parts.length < 3) {
    return isoDate;
  }
  return `${parts[2]}/${parts[1]}`;
}

const REPORT_PERIODS = [7, 14, 30, 90];
const REPORT_MAX_CUSTOM_DAYS = 731;

function buildReportQuery(activeFilter) {
  const query = new URLSearchParams();
  if (
    activeFilter?.tipo === "custom"
    && activeFilter.dataInicial
    && activeFilter.dataFinal
  ) {
    query.set("data_inicial", activeFilter.dataInicial);
    query.set("data_final", activeFilter.dataFinal);
  } else {
    query.set("periodo_dias", String(activeFilter?.periodoDias ?? 14));
  }
  return query.toString();
}

function buildReportPeriodPath(queryString, isAdmin, chartMetric) {
  const params = new URLSearchParams(queryString);
  params.set("escopo", "periodo");
  if (isAdmin && chartMetric !== "cadastro") {
    params.set("enriquecer_cadastro", "0");
  }
  return `relatorios/?${params.toString()}`;
}

function isAbortError(reason) {
  return reason?.name === "AbortError" || reason?.message === "The user aborted a request.";
}

function applyReportPeriodPatch(prev, patch) {
  if (!prev) {
    return patch;
  }
  return {
    ...prev,
    filtro: patch.filtro,
    serie_diaria: patch.serie_diaria,
    comparativo: patch.comparativo,
    guias_por_status: patch.guias_por_status ?? prev.guias_por_status,
    documentos_por_status: patch.documentos_por_status ?? prev.documentos_por_status,
    totais: {
      ...prev.totais,
      periodo: patch.totais?.periodo ?? prev.totais?.periodo,
    },
  };
}

function mergeReportFullPayload(prev, full) {
  if (!prev) {
    return full;
  }
  return {
    ...full,
    filtro: prev.filtro,
    serie_diaria: prev.serie_diaria,
    comparativo: prev.comparativo,
    guias_por_status: prev.guias_por_status ?? full.guias_por_status,
    documentos_por_status: prev.documentos_por_status ?? full.documentos_por_status,
    totais: {
      ...full.totais,
      periodo: prev.totais?.periodo ?? full.totais?.periodo,
    },
  };
}

function daysBetweenInclusive(de, ate) {
  const start = new Date(`${de}T12:00:00`);
  const end = new Date(`${ate}T12:00:00`);
  const diff = Math.round((end - start) / (24 * 60 * 60 * 1000));
  return diff + 1;
}

function mondayKey(isoDate) {
  const d = new Date(`${isoDate}T12:00:00`);
  const day = d.getDay();
  const monday = new Date(d);
  monday.setDate(d.getDate() - ((day + 6) % 7));
  return monday.toISOString().slice(0, 10);
}

function aggregateSerieWeekly(rows) {
  const keys = [
    "guias_em_lotes",
    "arquivos_digitalizados",
    "arquivos_digitalizados_scan",
    "guias_cadastradas",
    "guias_com_arquivo_novas",
  ];
  const buckets = new Map();
  for (const row of rows) {
    const key = mondayKey(row.data);
    const bucket = buckets.get(key) || {
      data: key,
      shortLabel: formatReportDay(key),
      guias_em_lotes: 0,
      arquivos_digitalizados: 0,
      arquivos_digitalizados_scan: 0,
      guias_cadastradas: 0,
      guias_com_arquivo_novas: 0,
    };
    for (const field of keys) {
      bucket[field] += Number(row[field]) || 0;
    }
    buckets.set(key, bucket);
  }
  return [...buckets.values()].sort((a, b) => a.data.localeCompare(b.data));
}

const REPORT_SCOPE_LABEL = {
  periodo: "Com filtro de data",
  geral: "Agora",
};

const REPORT_CHART_MODES = [
  {
    value: "operacao",
    label: "Lotes e digitalizacao",
    hint: "Guias em conferencia e arquivos escaneados no periodo.",
    titleDaily: "Evolucao diaria — lotes e digitalizacao",
    titleWeekly: "Evolucao semanal — lotes e digitalizacao",
  },
  {
    value: "cadastro",
    label: "Guias na base final",
    hint: "Quanto foi cadastrado e guardado na base definitiva.",
    titleDaily: "Evolucao diaria — base final",
    titleWeekly: "Evolucao semanal — base final",
  },
];

const REPORT_GLOSSARY = [
  {
    titulo: "Guias em lotes",
    resumo: "Quantas guias do lote entram nas datas escolhidas.",
    filtro: "periodo",
  },
  {
    titulo: "PDFs (pela data da guia)",
    resumo: "Arquivos contados pela data que esta na guia.",
    filtro: "periodo",
  },
  {
    titulo: "PDFs (pelo dia da digitalizacao)",
    resumo: "Arquivos contados pelo dia do escaneamento.",
    filtro: "periodo",
  },
  {
    titulo: "Variacao %",
    resumo: "Se subiu ou desceu comparado com o periodo anterior igual.",
    filtro: "periodo",
  },
  {
    titulo: "Grafico — lotes e digitalizacao",
    resumo: "Mostra dia a dia as guias do lote e os arquivos escaneados.",
    filtro: "periodo",
  },
  {
    titulo: "Grafico — base final (admin)",
    resumo: "Mostra dia a dia o cadastro na base e quem ja tem arquivo.",
    filtro: "periodo",
  },
  {
    titulo: "Barras de status (guias de lote)",
    resumo: "Situacao das guias nas datas que voce escolheu.",
    filtro: "periodo",
  },
  {
    titulo: "Leitura automatica no periodo",
    resumo: "Arquivos escaneados no periodo, pelo dia em que entraram no sistema.",
    filtro: "periodo",
  },
  {
    titulo: "Lotes",
    resumo: "Quantos lotes seu departamento tem abertos agora.",
    filtro: "geral",
  },
  {
    titulo: "Cobertura de arquivo",
    resumo: "De cada 100 guias do lote, quantas ja tem arquivo.",
    filtro: "geral",
  },
  {
    titulo: "Precisa de atencao",
    resumo: "O que falta fazer: revisar, sem arquivo, lote incompleto.",
    filtro: "geral",
  },
  {
    titulo: "Cadastro na base (admin)",
    resumo: "Guias guardadas na base no periodo e totais de caixas.",
    filtro: "ambos",
  },
  {
    titulo: "Exportar guias CSV",
    resumo: "Planilha com todas as guias, sem usar as datas da tela.",
    filtro: "geral",
  },
];

const REPORT_GLOSSARY_TI = [
  {
    titulo: "Lotes",
    fonte: "Tabela Lote",
    calculo: "COUNT com scope_by_department; ignora filtro De/Até.",
  },
  {
    titulo: "Guias em lotes",
    fonte: "LoteDeGuia",
    calculo: "Filtro por data_guia entre De/Até (fallback created_at).",
  },
  {
    titulo: "PDFs (data da guia / digitalizacao)",
    fonte: "ScanDocument",
    calculo: "arquivos_digitalizados usa data_guia da guia vinculada; arquivos_digitalizados_scan usa created_at.",
  },
  {
    titulo: "Comparativo e serie",
    fonte: "GET /api/relatorios/",
    calculo: "comparativo.atual/anterior; serie_diaria; criterio data_guia. >90d: serie_resolucao=semanal. Cache ~45s.",
  },
  {
    titulo: "Atualizacao rapida 7/14/30/90",
    fonte: "escopo=periodo",
    calculo: "So KPIs de periodo e grafico; demais blocos na carga completa inicial.",
  },
];
const CHART_COLORS = {
  brand: "#2563eb",
  success: "#16a34a",
  amber: "#d97706",
  violet: "#7c3aed",
};

function reportDeltaPercent(atual, anterior) {
  const a = Number(atual) || 0;
  const b = Number(anterior) || 0;
  if (!b && !a) {
    return null;
  }
  if (!b) {
    return 100;
  }
  return Math.round(((a - b) / b) * 100);
}

function ReportKpiCard({
  label,
  value,
  hint,
  delay = 0,
  icon: Icon,
  delta,
  scope,
}) {
  const deltaValue = delta == null ? null : Number(delta);
  const scopeLabel = scope ? REPORT_SCOPE_LABEL[scope] : null;
  return (
    <Card className="min-w-0 border-border/80 bg-gradient-to-b from-card to-muted/20">
      <div className="p-4 sm:p-5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <p className="text-xs font-medium text-foreground sm:text-sm">{label}</p>
              {scopeLabel ? (
                <Badge className="shrink-0 px-1.5 py-0 text-[10px]" variant={scope === "periodo" ? "info" : "neutral"}>
                  {scopeLabel}
                </Badge>
              ) : null}
            </div>
            {hint ? (
              <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-muted-foreground sm:text-xs">{hint}</p>
            ) : null}
          </div>
          {Icon ? <Icon className="size-4 shrink-0 text-muted-foreground/80" aria-hidden /> : null}
        </div>
        <p className="mt-2 font-display text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">
          <NumberTicker delay={delay} value={value ?? 0} />
        </p>
        {deltaValue != null && (
          <p className={`mt-1 flex items-center gap-1 text-xs font-medium ${deltaValue >= 0 ? "text-success" : "text-danger"}`}>
            {deltaValue > 0 ? <TrendingUp className="size-3.5" /> : deltaValue < 0 ? <TrendingDown className="size-3.5" /> : null}
            {deltaValue > 0 ? "+" : ""}{deltaValue}% vs periodo anterior
          </p>
        )}
      </div>
    </Card>
  );
}

function ReportsPanel({ isAdmin, onNavigateSection }) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [travelDate, setTravelDate] = useState("");
  const [travelCompany, setTravelCompany] = useState("1");
  const [collectionDate, setCollectionDate] = useState("");
  const [collectionLocal, setCollectionLocal] = useState("101");
  const [missingTravel, setMissingTravel] = useState(null);
  const [missingCollection, setMissingCollection] = useState(null);
  const [reportBusy, setReportBusy] = useState("");
  const [showAllLotes, setShowAllLotes] = useState(false);
  const [operadorQuery, setOperadorQuery] = useState("");
  const [chartMetric, setChartMetric] = useState("operacao");
  const [draftDe, setDraftDe] = useState("");
  const [draftAte, setDraftAte] = useState("");
  const [activeFilter, setActiveFilter] = useState({ tipo: "preset", periodoDias: 14 });
  const [loadingPeriod, setLoadingPeriod] = useState(false);
  const [loadingPanorama, setLoadingPanorama] = useState(false);
  const [operadores, setOperadores] = useState(null);
  const [loadingOperadores, setLoadingOperadores] = useState(false);
  const periodFetchGen = useRef(0);
  const fullFetchGen = useRef(0);
  const periodAbortRef = useRef(null);
  const fullAbortRef = useRef(null);
  const periodCacheRef = useRef(new Map());
  const chartMetricEffectSkip = useRef(true);
  const loadingCustom = loadingPeriod && activeFilter.tipo === "custom";

  const runReportFull = useCallback((queryString, { mergeWithPeriod = false } = {}) => {
    const gen = ++fullFetchGen.current;
    fullAbortRef.current?.abort();
    const controller = new AbortController();
    fullAbortRef.current = controller;
    setLoadingPanorama(true);
    setError("");
    return api(`relatorios/?${queryString}`, { signal: controller.signal })
      .then((payload) => {
        if (gen !== fullFetchGen.current) {
          return;
        }
        setReport((prev) => (mergeWithPeriod ? mergeReportFullPayload(prev, payload) : payload));
      })
      .catch((reason) => {
        if (gen !== fullFetchGen.current || isAbortError(reason)) {
          return;
        }
        setError(reason.message);
      })
      .finally(() => {
        if (gen === fullFetchGen.current) {
          setLoadingPanorama(false);
        }
      });
  }, []);

  const runReportPeriod = useCallback(
    (queryString, { useCache = true, chartMode } = {}) => {
      const chart = chartMode ?? chartMetric;
      const cacheKey = `${queryString}|${chart}`;
      if (useCache && periodCacheRef.current.has(cacheKey)) {
        setReport((prev) => applyReportPeriodPatch(prev, periodCacheRef.current.get(cacheKey)));
      }
      const gen = ++periodFetchGen.current;
      periodAbortRef.current?.abort();
      const controller = new AbortController();
      periodAbortRef.current = controller;
      setLoadingPeriod(true);
      setError("");
      return api(buildReportPeriodPath(queryString, isAdmin, chart), {
        signal: controller.signal,
      })
        .then((patch) => {
          if (gen !== periodFetchGen.current) {
            return;
          }
          periodCacheRef.current.set(cacheKey, patch);
          setReport((prev) => applyReportPeriodPatch(prev, patch));
        })
        .catch((reason) => {
          if (gen !== periodFetchGen.current || isAbortError(reason)) {
            return;
          }
          setError(reason.message);
        })
        .finally(() => {
          if (gen === periodFetchGen.current) {
            setLoadingPeriod(false);
          }
        });
    },
    [chartMetric, isAdmin],
  );

  const loadReportBundle = useCallback(
    (filter, { usePeriodCache = true } = {}) => {
      const queryString = buildReportQuery(filter);
      return runReportPeriod(queryString, { useCache: usePeriodCache }).then(() =>
        runReportFull(queryString, { mergeWithPeriod: true }),
      );
    },
    [runReportFull, runReportPeriod],
  );

  useEffect(() => {
    loadReportBundle({ tipo: "preset", periodoDias: 14 }, { usePeriodCache: false });
  }, [loadReportBundle]);

  useEffect(() => {
    if (chartMetricEffectSkip.current) {
      chartMetricEffectSkip.current = false;
      return;
    }
    if (!isAdmin || activeFilter.tipo !== "preset") {
      return;
    }
    runReportPeriod(buildReportQuery(activeFilter), { useCache: false });
  }, [chartMetric, isAdmin, activeFilter, runReportPeriod]);

  function selectPresetDays(dias) {
    setDraftDe("");
    setDraftAte("");
    setError("");
    const nextFilter = { tipo: "preset", periodoDias: dias };
    setActiveFilter(nextFilter);
    runReportPeriod(buildReportQuery(nextFilter));
  }

  function applyCustomRange() {
    if (!draftDe || !draftAte) {
      setError("Informe data inicial e final.");
      return;
    }
    if (draftDe > draftAte) {
      setError("A data final nao pode ser anterior a inicial.");
      return;
    }
    const span = daysBetweenInclusive(draftDe, draftAte);
    if (span > REPORT_MAX_CUSTOM_DAYS) {
      setError(`O intervalo maximo e ${REPORT_MAX_CUSTOM_DAYS} dias.`);
      return;
    }
    setError("");
    const nextFilter = { tipo: "custom", dataInicial: draftDe, dataFinal: draftAte };
    setActiveFilter(nextFilter);
    loadReportBundle(nextFilter, { usePeriodCache: false });
  }

  useEffect(() => {
    if (!isAdmin) {
      setOperadores(null);
      return;
    }
    setLoadingOperadores(true);
    api("relatorios/operadores/")
      .then(setOperadores)
      .catch(() => setOperadores(null))
      .finally(() => setLoadingOperadores(false));
  }, [isAdmin]);

  async function loadMissingTravel(event) {
    event.preventDefault();
    setReportBusy("travel");
    setError("");
    try {
      const query = new URLSearchParams({ data_inicial: travelDate, empresa: travelCompany });
      setMissingTravel(await api(`relatorios/guias-nao-digitalizadas/?${query}`));
    } catch (reason) {
      setError(reason.message);
    } finally {
      setReportBusy("");
    }
  }

  async function loadMissingCollection(event) {
    event.preventDefault();
    setReportBusy("collection");
    setError("");
    try {
      const query = new URLSearchParams({ data: collectionDate, local: collectionLocal });
      setMissingCollection(await api(`relatorios/guias-nao-digitalizadas-arrec/?${query}`));
    } catch (reason) {
      setError(reason.message);
    } finally {
      setReportBusy("");
    }
  }

  const resumoAdmin = report?.resumo_admin;
  const showAdminKpis = Boolean(isAdmin && resumoAdmin);

  const sortedLotes = useMemo(() => {
    if (!report?.lotes?.length) {
      return [];
    }
    return [...report.lotes].sort(
      (a, b) => (Number(b.guias_count) || 0) - (Number(a.guias_count) || 0),
    );
  }, [report]);

  const lotesVisiveis = showAllLotes ? sortedLotes : sortedLotes.slice(0, 10);
  const lotesOcultos = Math.max(0, sortedLotes.length - lotesVisiveis.length);

  const chartUsesWeekly =
    report?.filtro?.serie_resolucao === "semanal" || (report?.filtro?.dias || 0) > 90;

  const chartConfig = useMemo(() => {
    const raw = report?.serie_diaria || [];
    const rows =
      chartUsesWeekly && report?.filtro?.serie_resolucao !== "semanal"
        ? aggregateSerieWeekly(raw)
        : raw;
    const points = rows.map((row) => ({
      data: row.data,
      shortLabel: formatReportDay(row.data),
      guias_em_lotes: row.guias_em_lotes,
      arquivos_digitalizados: row.arquivos_digitalizados,
      arquivos_digitalizados_scan: row.arquivos_digitalizados_scan,
      guias_cadastradas: row.guias_cadastradas,
      guias_com_arquivo_novas: row.guias_com_arquivo_novas,
    }));
    if (chartMetric === "cadastro" && isAdmin) {
      return {
        points,
        series: [
          { key: "guias_cadastradas", label: "Guias na base", color: CHART_COLORS.brand },
          { key: "guias_com_arquivo_novas", label: "Ja com arquivo", color: CHART_COLORS.success },
        ],
      };
    }
    return {
      points,
      series: [
        { key: "guias_em_lotes", label: "Guias em lotes", color: CHART_COLORS.brand },
        { key: "arquivos_digitalizados", label: "PDFs (data da guia)", color: CHART_COLORS.amber },
        { key: "arquivos_digitalizados_scan", label: "PDFs (dia digitaliz.)", color: CHART_COLORS.violet },
      ],
    };
  }, [report, chartMetric, isAdmin, chartUsesWeekly]);

  const activeChartMode = useMemo(
    () => REPORT_CHART_MODES.find((mode) => mode.value === chartMetric) || REPORT_CHART_MODES[0],
    [chartMetric],
  );

  const chartCardTitle = chartUsesWeekly
    ? activeChartMode.titleWeekly
    : activeChartMode.titleDaily;

  const chartTotalsLine = useMemo(() => {
    const comp = report?.comparativo;
    if (!comp) {
      return "";
    }
    if (chartMetric === "cadastro" && isAdmin) {
      const cad = comp.guias_cadastradas?.atual ?? report.totais?.periodo?.guias_cadastradas ?? 0;
      const comArquivo = (report.serie_diaria || []).reduce(
        (sum, row) => sum + (Number(row.guias_com_arquivo_novas) || 0),
        0,
      );
      return `Totais no periodo: ${Number(cad).toLocaleString("pt-BR")} guias na base · ${Number(comArquivo).toLocaleString("pt-BR")} ja com arquivo.`;
    }
    const guias = comp.guias_em_lotes?.atual ?? 0;
    const docsEpoca = comp.arquivos_digitalizados?.atual ?? 0;
    const docsScan = comp.arquivos_digitalizados_scan?.atual ?? 0;
    return `Totais no periodo: ${Number(guias).toLocaleString("pt-BR")} guias · ${Number(docsEpoca).toLocaleString("pt-BR")} arquivos (data da guia) · ${Number(docsScan).toLocaleString("pt-BR")} arquivos (dia escaneado).`;
  }, [report, chartMetric, isAdmin]);

  const pendenciaItens = useMemo(() => {
    const p = report?.pendencias;
    if (!p) {
      return [];
    }
    const items = [
      {
        key: "ocr_revisao",
        label: "OCR em revisao manual",
        count: p.ocr_revisao,
        variant: "warning",
        section: "digitalizacao",
      },
      {
        key: "ocr_pendente",
        label: "Aguardando OCR",
        count: p.ocr_pendente,
        variant: "neutral",
        section: "digitalizacao",
      },
      {
        key: "guias_lote_sem_arquivo",
        label: "Guias de lote sem PDF",
        count: p.guias_lote_sem_arquivo,
        variant: "warning",
        section: "guias-do-lote",
      },
      {
        key: "lotes_com_pendencia",
        label: "Lotes com pendencia",
        count: p.lotes_com_pendencia,
        variant: "warning",
        section: "lotes",
      },
    ];
    if (p.guias_definitivas_sem_arquivo != null) {
      items.push({
        key: "def_sem_arquivo",
        label: "Guias definitivas sem PDF",
        count: p.guias_definitivas_sem_arquivo,
        variant: "danger",
        section: "guias",
      });
    }
    return items.filter((item) => Number(item.count) > 0);
  }, [report]);

  const operadoresFiltrados = useMemo(() => {
    const lista = operadores?.usuarios_resumo || [];
    const q = operadorQuery.trim().toLowerCase();
    if (!q) {
      return lista.slice(0, 12);
    }
    return lista.filter(
      (row) =>
        String(row.username || "").toLowerCase().includes(q)
        || String(row.nome || "").toLowerCase().includes(q),
    ).slice(0, 50);
  }, [operadores, operadorQuery]);

  const docStatusItems = useMemo(
    () =>
      (report?.documentos_por_status || []).map((item) => ({
        label: item.status_processamento,
        value: item.total,
      })),
    [report],
  );

  const guiaStatusItems = useMemo(
    () =>
      (report?.guias_por_status || []).map((item) => ({
        label: item.status__name || "Sem status",
        value: item.total,
      })),
    [report],
  );

  const comparativo = report?.comparativo;
  const kpiPeriodo = report
    ? [
        {
          label: "Guias em lotes",
          value: comparativo?.guias_em_lotes?.atual ?? report.totais?.periodo?.guias_em_lotes,
          hint: "Guias em conferencia cuja data cai entre De e Até.",
          icon: ClipboardCheck,
          scope: "periodo",
          delta: reportDeltaPercent(comparativo?.guias_em_lotes?.atual, comparativo?.guias_em_lotes?.anterior),
        },
        {
          label: "PDFs (pela data da guia)",
          value: comparativo?.arquivos_digitalizados?.atual ?? report.totais?.periodo?.arquivos_digitalizados,
          hint: "Conta pelo calendario da guia vinculada ao arquivo.",
          icon: ScanLine,
          scope: "periodo",
          delta: reportDeltaPercent(
            comparativo?.arquivos_digitalizados?.atual,
            comparativo?.arquivos_digitalizados?.anterior,
          ),
        },
        {
          label: "PDFs (pelo dia da digitalizacao)",
          value:
            comparativo?.arquivos_digitalizados_scan?.atual
            ?? report.totais?.periodo?.arquivos_digitalizados_scan,
          hint: "Conta pelo dia em que o arquivo entrou no sistema.",
          icon: ScanLine,
          scope: "periodo",
          delta: reportDeltaPercent(
            comparativo?.arquivos_digitalizados_scan?.atual,
            comparativo?.arquivos_digitalizados_scan?.anterior,
          ),
        },
        ...(showAdminKpis
          ? [
              {
                label: "Cadastro definitivo",
                value: comparativo?.guias_cadastradas?.atual ?? report.totais?.periodo?.guias_cadastradas,
                hint: "Novas guias na base consolidada no periodo.",
                icon: FileText,
                scope: "periodo",
                delta: reportDeltaPercent(
                  comparativo?.guias_cadastradas?.atual,
                  comparativo?.guias_cadastradas?.anterior,
                ),
              },
            ]
          : []),
      ]
    : [];

  const kpiPanorama = report
    ? [
        {
          label: "Lotes",
          value: report.totais.lotes,
          hint: "Lotes abertos no seu departamento hoje.",
          icon: Package,
          scope: "geral",
        },
        {
          label: "Cobertura PDF",
          value: report.pendencias?.cobertura_pdf_percent,
          hint: `${report.pendencias?.cobertura_pdf_com_arquivo ?? 0} de ${report.pendencias?.cobertura_pdf_total ?? 0} guias em lote ja com arquivo.`,
          icon: FileText,
          scope: "geral",
        },
        ...(showAdminKpis
          ? [
              {
                label: "Caixas",
                value: resumoAdmin.caixas,
                hint: "Caixas cadastradas na gestao fisica.",
                icon: Boxes,
                scope: "geral",
              },
              {
                label: "Guias definitivas",
                value: resumoAdmin.guias_definitivas,
                hint: "Total na base consolidada.",
                icon: Archive,
                scope: "geral",
              },
              {
                label: "Hoje vs media 7d",
                value: resumoAdmin.guias_cadastradas_hoje,
                hint: `Media dos ultimos 7 dias: ${resumoAdmin.media_cadastro_7_dias ?? "—"} guias/dia.`,
                icon: LayoutDashboard,
                scope: "geral",
              },
            ]
          : []),
      ]
    : [];

  const panoramaReady = Boolean(report?.lotes);

  return (
    <div className="min-w-0 animate-fade-up space-y-6 xl:space-y-7">
      <PageHeader
        actions={(
          <div className="flex flex-col items-stretch gap-1 sm:items-end">
            <a className={buttonVariants({ variant: "accent" })} href="/api/relatorios/guias.csv" title="Exportacao completa; nao aplica o filtro de periodo da tela">
              Exportar guias CSV
            </a>
            <p className="text-center text-[11px] text-muted-foreground sm:text-right">
              Planilha completa — nao usa as datas acima.
            </p>
          </div>
        )}
        description="Painel operacional com tendencia diaria, pendencias acionaveis e comparativo entre periodos."
        eyebrow="Análise"
        icon={BarChart3}
        title="Relatorios"
      />

      <Card className="border-border/80">
        <CardContent className="flex flex-col gap-4 p-4 sm:flex-row sm:flex-wrap sm:items-end">
          <div className="flex flex-wrap gap-2">
            {REPORT_PERIODS.map((dias) => (
              <Button
                key={dias}
                onClick={() => selectPresetDays(dias)}
                size="toolbar"
                type="button"
                variant={
                  activeFilter.tipo === "preset" && activeFilter.periodoDias === dias
                    ? "default"
                    : "outline"
                }
              >
                {loadingPeriod
                  && activeFilter.tipo === "preset"
                  && activeFilter.periodoDias === dias
                  ? "..."
                  : `${dias}d`}
              </Button>
            ))}
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <p className="w-full text-xs text-muted-foreground sm:w-auto sm:max-w-xs">
              Qualquer periodo: escolha De e Ate e clique Aplicar (max. {REPORT_MAX_CUSTOM_DAYS} dias).
            </p>
            <div>
              <Label className="text-xs text-muted-foreground">De</Label>
              <Input className="mt-1 w-auto" onChange={(e) => setDraftDe(e.target.value)} type="date" value={draftDe} />
            </div>
            <div>
              <Label className="text-xs text-muted-foreground">Ate</Label>
              <Input className="mt-1 w-auto" onChange={(e) => setDraftAte(e.target.value)} type="date" value={draftAte} />
            </div>
            <Button
              disabled={!draftDe || !draftAte || loadingCustom}
              onClick={() => applyCustomRange()}
              size="toolbar"
              type="button"
              variant="secondary"
            >
              {loadingCustom ? "Aplicando..." : "Aplicar datas"}
            </Button>
          </div>
          {isAdmin && (
            <div className="w-full sm:mt-0 sm:min-w-[12rem] sm:max-w-xs">
              <Label className="text-xs text-muted-foreground">Ver no grafico</Label>
              <Select
                className="mt-1 w-full"
                onChange={(e) => setChartMetric(e.target.value)}
                value={chartMetric}
              >
                {REPORT_CHART_MODES.map((mode) => (
                  <option key={mode.value} value={mode.value}>
                    {mode.label}
                  </option>
                ))}
              </Select>
              <p className="mt-1 text-xs leading-snug text-muted-foreground">{activeChartMode.hint}</p>
            </div>
          )}
          {report?.filtro && (
            <p className="text-xs text-muted-foreground sm:ml-auto sm:max-w-md sm:text-right">
              Exibindo de {formatReportDay(report.filtro.de)} a {formatReportDay(report.filtro.ate)} ({report.filtro.dias}{" "}
              dias).
              {chartUsesWeekly ? " Grafico semanal para periodos longos." : ""}
            </p>
          )}
        </CardContent>
      </Card>

      <Card className="border-border/60 bg-muted/10">
        <CardContent className="space-y-2 p-4 text-sm text-muted-foreground">
          <p className="font-medium text-foreground">Leitura rapida</p>
          <ul className="list-disc space-y-1.5 pl-5 text-xs leading-relaxed sm:text-sm">
            <li>
              <strong className="font-medium text-foreground">Com as datas que voce escolheu:</strong> os numeros
              grandes de cima, o grafico e as listinhas de status.
            </li>
            <li>
              <strong className="font-medium text-foreground">Visao de agora:</strong> lotes abertos, porcentagem com
              arquivo e avisos de pendencia — nao mudam so porque voce mudou as datas.
            </li>
            <li>
              <strong className="font-medium text-foreground">Dois contadores de arquivo:</strong> um pela data da guia;
              outro pelo dia em que escaneou. Pode ser diferente se escaneou em outro dia.
            </li>
          </ul>
        </CardContent>
      </Card>

      <details className="rounded-xl border border-border/80 bg-muted/10">
        <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-foreground marker:content-none [&::-webkit-details-marker]:hidden">
          Como ler os numeros
        </summary>
        <ul className="space-y-3 border-t border-border px-4 py-3 text-sm text-muted-foreground">
          {REPORT_GLOSSARY.map((item) => (
            <li key={item.titulo}>
              <div className="flex flex-wrap items-center gap-2">
                <strong className="text-foreground">{item.titulo}</strong>
                {item.filtro === "periodo" ? (
                  <Badge className="px-1.5 py-0 text-[10px]" variant="info">
                    {REPORT_SCOPE_LABEL.periodo}
                  </Badge>
                ) : null}
                {item.filtro === "geral" ? (
                  <Badge className="px-1.5 py-0 text-[10px]" variant="neutral">
                    {REPORT_SCOPE_LABEL.geral}
                  </Badge>
                ) : null}
                {item.filtro === "ambos" ? (
                  <span className="text-[10px] text-muted-foreground">Depende do bloco na tela</span>
                ) : null}
              </div>
              <span className="mt-0.5 block text-xs leading-relaxed sm:text-sm">{item.resumo}</span>
            </li>
          ))}
          <li className="border-t border-border pt-3 text-xs">
            Para outras datas, escolha De e Ate e toque em{" "}
            <strong className="text-foreground">Aplicar datas</strong>.
          </li>
        </ul>
        <details className="border-t border-border">
          <summary className="cursor-pointer px-4 py-2 text-xs font-medium text-muted-foreground marker:content-none [&::-webkit-details-marker]:hidden">
            Detalhes tecnicos (TI)
          </summary>
          <ul className="space-y-2 px-4 pb-3 text-xs text-muted-foreground">
            {REPORT_GLOSSARY_TI.map((item) => (
              <li key={item.titulo}>
                <strong className="text-foreground">{item.titulo}</strong>
                <span className="block">Fonte: {item.fonte}</span>
                <span className="block">{item.calculo}</span>
              </li>
            ))}
          </ul>
        </details>
      </details>

      {error && <p className="rounded-xl border border-danger-border bg-danger-soft p-3 text-sm text-danger" role="alert">{error}</p>}
      {!report && !error && (
        <div aria-busy="true" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <span className="sr-only">Carregando relatorios...</span>
          {[0, 1, 2, 3].map((item) => <Skeleton className="h-20 rounded-lg" key={item} />)}
        </div>
      )}
      {report && (
        <>
          <div>
            <h2 className="text-sm font-semibold text-foreground">No periodo</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">Usa as datas De / Até (ou atalhos 7, 14, 30 ou 90 dias).</p>
          </div>
          <div className={`grid gap-3 sm:grid-cols-2 lg:grid-cols-4 ${loadingPeriod ? "opacity-60" : ""}`}>
            {kpiPeriodo.map((item, index) => (
              <ReportKpiCard
                delay={index * 0.05}
                delta={item.delta}
                hint={item.hint}
                icon={item.icon}
                key={item.label}
                label={item.label}
                scope={item.scope}
                value={item.value}
              />
            ))}
          </div>

          <div>
            <h2 className="text-sm font-semibold text-foreground">Panorama atual</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Situacao geral do departamento; independe do filtro de datas.
            </p>
          </div>
          <div className={`grid gap-3 sm:grid-cols-2 lg:grid-cols-4 ${loadingPanorama && !panoramaReady ? "opacity-60" : ""}`}>
            {kpiPanorama.map((item, index) => (
              <ReportKpiCard
                delay={index * 0.05}
                hint={item.hint}
                icon={item.icon}
                key={item.label}
                label={item.label}
                scope={item.scope}
                value={item.value}
              />
            ))}
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader className="pb-2">
                <CardTitle>{chartCardTitle}</CardTitle>
                <p className="text-sm text-muted-foreground">
                  {chartUsesWeekly
                    ? "Cada cor soma uma semana (inicio na segunda-feira)."
                    : "Cada cor soma um dia no periodo escolhido."}
                </p>
                {chartTotalsLine && !loadingPeriod ? (
                  <p className="text-xs text-muted-foreground">{chartTotalsLine}</p>
                ) : null}
              </CardHeader>
              <CardContent>
                {loadingPeriod ? (
                  <Skeleton className="h-[220px] w-full rounded-lg" />
                ) : (
                  <ReportAreaChart points={chartConfig.points} series={chartConfig.series} />
                )}
              </CardContent>
            </Card>
            <Card className="border-warning-border/40">
              <CardHeader className="pb-2">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="size-5 text-warning" aria-hidden />
                  <CardTitle>Precisa de atencao</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-3">
                {!pendenciaItens.length && (
                  <p className="text-sm text-muted-foreground">Nenhuma pendencia critica no momento.</p>
                )}
                {pendenciaItens.map((item) => (
                  <div className="flex items-center justify-between gap-2 rounded-lg border border-border/80 bg-muted/20 px-3 py-2" key={item.key}>
                    <div>
                      <Badge dot variant={item.variant}>{item.count}</Badge>
                      <p className="mt-1 text-sm text-foreground">{item.label}</p>
                    </div>
                    {onNavigateSection && (
                      <Button onClick={() => onNavigateSection(item.section)} size="toolbar" type="button" variant="outline">
                        Resolver
                      </Button>
                    )}
                  </div>
                ))}
                {report.pendencias && (
                  <p className="text-xs text-muted-foreground">
                    Cobertura PDF em lotes: <strong className="text-foreground">{report.pendencias.cobertura_pdf_percent}%</strong>
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Leitura automatica (periodo)</CardTitle>
                <p className="text-xs text-muted-foreground">
                  Arquivos escaneados no periodo, pelo dia em que entraram no sistema.
                </p>
              </CardHeader>
              <CardContent>
                <MiniHorizontalBarChart items={docStatusItems} showZero />
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Status nas guias de lote (periodo)</CardTitle>
              </CardHeader>
              <CardContent>
                <MiniHorizontalBarChart items={guiaStatusItems} showZero />
              </CardContent>
            </Card>
          </div>

          {showAdminKpis && (
            <Card>
              <CardHeader className="flex flex-col gap-3 border-b border-border pb-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <CardTitle>Operadores</CardTitle>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Quem cadastrou guias na base e quantas por dia.
                  </p>
                </div>
                {onNavigateSection && (
                  <Button onClick={() => onNavigateSection("usuarios")} size="toolbar" type="button" variant="outline">
                    Gerenciar usuários
                  </Button>
                )}
              </CardHeader>
              <CardContent className="space-y-4 pt-4">
                <div className="relative max-w-md">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    className="pl-9"
                    disabled={loadingOperadores}
                    onChange={(event) => setOperadorQuery(event.target.value)}
                    placeholder="Buscar operador..."
                    value={operadorQuery}
                  />
                </div>
                {loadingOperadores && (
                  <div className="space-y-2">
                    {[0, 1, 2].map((row) => <Skeleton className="h-10 w-full rounded-md" key={row} />)}
                  </div>
                )}
                <Table className={`min-w-[420px] ${loadingOperadores ? "hidden" : ""}`}>
                  <TableHeader>
                    <tr>
                      <TableHead>Usuário</TableHead>
                      <TableHead>Total guias</TableHead>
                      <TableHead>Hoje</TableHead>
                    </tr>
                  </TableHeader>
                  <TableBody>
                    {operadoresFiltrados.map((row) => (
                      <TableRow key={row.username}>
                        <TableCell>
                          <div className="font-medium text-foreground">{row.nome || row.username}</div>
                          <div className="text-xs text-muted-foreground">{row.username}</div>
                        </TableCell>
                        <TableCell className="tabular-nums">{row.total_guias}</TableCell>
                        <TableCell className="tabular-nums">{row.guias_hoje}</TableCell>
                      </TableRow>
                    ))}
                    {!operadoresFiltrados.length && (
                      <TableRow>
                        <TableCell className="text-sm text-muted-foreground" colSpan={3}>
                          Nenhum operador encontrado.
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}

          <p className={`rounded-xl border p-3 text-pretty break-words text-sm ${report.oracle_integrado ? "border-success-border bg-success-soft text-success" : "border-warning-border bg-warning-soft text-warning"}`}>{report.observacao}</p>

          {report.oracle_integrado && (
            <details className="group rounded-xl border border-border bg-card">
              <summary className="cursor-pointer list-none px-5 py-4 font-medium text-foreground marker:content-none [&::-webkit-details-marker]:hidden">
                Consultas Oracle Globus
                <span className="ml-2 text-sm font-normal text-muted-foreground">(comparar com o RedGED)</span>
              </summary>
              <div className="space-y-4 border-t border-border px-5 py-4">
                <p className="text-sm text-muted-foreground">
                  Mostra guias que estao no Oracle e ainda nao estao digitalizadas aqui. So quando o Oracle esta ligado.
                </p>
                <form className="flex flex-wrap items-end gap-3" onSubmit={loadMissingTravel}>
                  <div>
                    <Label className="text-xs text-muted-foreground">Data viagem</Label>
                    <Input className="mt-1 w-auto" onChange={(event) => setTravelDate(event.target.value)} required type="date" value={travelDate} />
                  </div>
                  <div>
                    <Label className="text-xs text-muted-foreground">Empresa</Label>
                    <Input className="mt-1 w-28" onChange={(event) => setTravelCompany(event.target.value)} required value={travelCompany} />
                  </div>
                  <Button disabled={reportBusy === "travel"} type="submit">{reportBusy === "travel" ? "Consultando..." : "Consultar"}</Button>
                  {missingTravel && (
                    <p className="w-full text-sm text-muted-foreground">
                      <Badge dot variant={missingTravel.nao_digitalizadas.length ? "warning" : "success"}>{missingTravel.nao_digitalizadas.length} ausentes</Badge>{" "}
                      de {missingTravel.total_oracle} no Oracle.
                    </p>
                  )}
                </form>
                <form className="flex flex-wrap items-end gap-3" onSubmit={loadMissingCollection}>
                  <div>
                    <Label className="text-xs text-muted-foreground">Data arrecadacao</Label>
                    <Input className="mt-1 w-auto" onChange={(event) => setCollectionDate(event.target.value)} required type="date" value={collectionDate} />
                  </div>
                  <div>
                    <Label className="text-xs text-muted-foreground">Local</Label>
                    <Input className="mt-1 w-28" onChange={(event) => setCollectionLocal(event.target.value)} required value={collectionLocal} />
                  </div>
                  <Button disabled={reportBusy === "collection"} type="submit">{reportBusy === "collection" ? "Consultando..." : "Consultar"}</Button>
                  {missingCollection && (
                    <p className="w-full text-sm text-muted-foreground">
                      <Badge dot variant={missingCollection.nao_digitalizadas.length ? "warning" : "success"}>{missingCollection.nao_digitalizadas.length} ausentes</Badge>{" "}
                      de {missingCollection.total_oracle} no Oracle.
                    </p>
                  )}
                </form>
              </div>
            </details>
          )}

          <details className="rounded-xl border border-border bg-card">
            <summary className="cursor-pointer px-5 py-3 text-sm font-medium text-muted-foreground marker:content-none hover:text-foreground [&::-webkit-details-marker]:hidden">
              Lista de lotes
            </summary>
            <p className="border-t border-border px-5 pt-3 text-xs text-muted-foreground">
              Quantidade de guias e arquivos em cada lote.
            </p>
            <div className="border-t border-border px-0 pb-2">
              {sortedLotes.length > 10 && (
                <div className="flex justify-end px-5 pt-2">
                  <Button onClick={() => setShowAllLotes((value) => !value)} size="toolbar" type="button" variant="ghost">
                    {showAllLotes ? "Mostrar menos" : `Ver todos (${sortedLotes.length})`}
                  </Button>
                </div>
              )}
              <Table className="min-w-[480px]">
                <TableHeader><tr><TableHead>Lote</TableHead><TableHead>Tipo</TableHead><TableHead>Guias</TableHead><TableHead>Arquivos</TableHead></tr></TableHeader>
                <TableBody>
                  {lotesVisiveis.map((lot) => (
                    <TableRow key={lot.id}>
                      <TableCell className="font-medium">{lot.nome_do_lote || `Lote ${lot.id}`}</TableCell>
                      <TableCell>{lot.tipo_de_lote ? <Badge variant="brand">{String(lot.tipo_de_lote).replace("_", " ")}</Badge> : "—"}</TableCell>
                      <TableCell>{lot.guias_count}</TableCell>
                      <TableCell>{lot.documentos_count}</TableCell>
                    </TableRow>
                  ))}
                  {!sortedLotes.length && <tr><td className="px-5 py-6" colSpan={4}><EmptyState className="min-h-32" description="Cadastre um lote para acompanhar o movimento." icon={Package} title="Nenhum lote cadastrado." /></td></tr>}
                </TableBody>
              </Table>
            </div>
          </details>
        </>
      )}
    </div>
  );
}


function Dashboard({ user, onLogout, theme, onToggleTheme }) {
  const confirm = useConfirm();
  const [active, setActive] = useState(() => sectionFromPathname() || "lotes");
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [guideFilters, setGuideFilters] = useState({});
  const [oracleMeta, setOracleMeta] = useState(null);
  const [pageInfo, setPageInfo] = useState(null);
  const [selectedGuideIds, setSelectedGuideIds] = useState(() => new Set());
  const [selectedCaixaIds, setSelectedCaixaIds] = useState(() => new Set());
  const [confirmCaixaDelete, setConfirmCaixaDelete] = useState(false);
  const [deletingCaixas, setDeletingCaixas] = useState(false);
  const [caixaMarks, setCaixaMarks] = useState({});
  const [savingMarks, setSavingMarks] = useState(false);
  const [marksMessage, setMarksMessage] = useState({ type: "", text: "" });
  const [guideViewer, setGuideViewer] = useState(null);
  const closeGuideViewer = useCallback(() => setGuideViewer(null), []);
  const [guideFormKey, setGuideFormKey] = useState(0);
  const guideSearchTimer = useRef(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState("");
  const [referenceError, setReferenceError] = useState("");
  const [caixas, setCaixas] = useState([]);
  const [lotes, setLotes] = useState([]);
  const [statuses, setStatuses] = useState([]);
  const [groups, setGroups] = useState([]);
  const [batchId, setBatchId] = useState("");
  const [groupMatrix, setGroupMatrix] = useState(() => normalizeModulePermissions([]));
  const isAdmin = user.is_superuser || user.groups.includes("Administradores");
  const adminSectionKeys = ["status", "departamentos", "usuarios", "grupos", "integracao", "auditoria"];
  // Departamentos e papeis do usuario (Leitor/Editor/Gestor) definem o que ele ve e altera.
  const [access, setAccess] = useState(null);
  const [modulePerms, setModulePerms] = useState(null);
  useEffect(() => {
    api("me/departments/").then(setAccess).catch(() => setAccess(null));
    api("me/permissions/").then(setModulePerms).catch(() => setModulePerms(null));
  }, []);
  useEffect(() => {
    if (!isAdmin && adminSectionKeys.includes(active)) {
      setActive("lotes");
      setCreating(false);
      setEditing(null);
    }
  }, [active, isAdmin]);
  useEffect(() => {
    if (!modulePerms || isAdmin) return;
    if (moduleCapability(active, "read") === false) {
      setActive("lotes");
      setCreating(false);
      setEditing(null);
    }
  }, [active, modulePerms, isAdmin]);
  useEffect(() => {
    if (active !== "grupos") return;
    const locked = Boolean(editing?.is_locked || editing?.name === "Administradores");
    setGroupMatrix(normalizeModulePermissions(editing?.module_permissions, locked));
  }, [active, creating, editing]);
  const legacyCanWrite = user.groups.some((group) =>
    ["Administradores", "Digitalizadores"].includes(group),
  );
  const guideSections = ["guias", "guias-do-lote", "guias-oracle", "guia-legado"];
  const isGuiaLegado = active === "guia-legado";
  function moduleCapability(sectionKey, capability) {
    if (isAdmin) return true;
    if (!modulePerms?.modules) return null;
    const moduleKey = modulePerms.section_module?.[sectionKey] || sectionKey;
    const row = modulePerms.modules[moduleKey];
    if (!row) return false;
    if (capability === "read") return Boolean(row.can_read);
    if (capability === "write") return Boolean(row.can_write);
    if (capability === "execute") return Boolean(row.can_execute);
    return false;
  }
  const visibleSections = Object.entries(sections).filter(
    ([key, item]) =>
      !item.hidden
      && (!item.adminOnly || isAdmin)
      && key !== "guias-do-lote"
      && key !== "guias-oracle"
      && (isAdmin || !access || access.pode_ver_guia || !guideSections.includes(key))
      && (moduleCapability(key, "read") !== false),
  );
  const canEditGuides = isAdmin || (access ? access.pode_guia : legacyCanWrite);
  const departmentCanWrite = active === "guias-oracle"
    ? false
    : adminSectionKeys.includes(active)
      ? isAdmin
      : guideSections.includes(active)
        ? canEditGuides
        : isAdmin || (access ? access.pode_escrever : legacyCanWrite);
  const moduleWrite = moduleCapability(active, "write");
  const moduleExecute = moduleCapability(active === "digitalizacao" ? "digitalizacao" : active, "execute");
  const canWrite = Boolean(departmentCanWrite && moduleWrite !== false);
  const canExecute = Boolean(
    (isAdmin || (access ? access.pode_escrever : legacyCanWrite)) && moduleExecute !== false,
  );
  const section = sections[active];
  const isOracleGuides = active === "guias-oracle";
  const hasOracleGuideFilter = Object.entries(guideFilters).some(([key, value]) => key !== "page" && Boolean(value));
  // Em Guias a busca livre fica no formulario (q); a caixa do topo so filtra a pagina carregada.
  const serverSearch = isOracleGuides ? "" : search;

  const loadRows = useCallback(async () => {
    if (!section?.endpoint) {
      setLoading(false);
      setRows([]);
      return;
    }
    if (isOracleGuides && !hasOracleGuideFilter) {
      setLoading(false);
      setError("");
      setRows([]);
      setOracleMeta(null);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const query = new URLSearchParams();
      if (serverSearch.trim()) query.set("q", serverSearch.trim());
      if (active === "guias-do-lote" && batchId) query.set("lote_id", batchId);
      if (active === "guias" || active === "guias-do-lote" || active === "caixas" || isOracleGuides || isGuiaLegado) {
        Object.entries(guideFilters).forEach(([key, value]) => {
          if (value) query.set(key, value);
        });
      }
      if (active === "caixas" && !query.has("page")) query.set("page", "1");
      const suffix = query.size ? `?${query.toString()}` : "";
      const result = await api(`${section.endpoint}/${suffix}`);
      if (isOracleGuides) {
        setRows(result.results || []);
        setOracleMeta({
          total: result.total ?? 0,
          truncated: Boolean(result.truncated),
          limit: result.limit,
          digitalizadas: result.digitalizadas ?? 0,
          aviso: result.aviso || "",
          page: result.page ?? 1,
          pages: result.pages ?? 1,
          parcial: Boolean(result.parcial),
        });
      } else if (Array.isArray(result)) {
        setRows(result);
        setPageInfo(null);
      } else {
        setRows(result.results || []);
        setPageInfo({ count: result.count ?? 0, page: Number(guideFilters.page || 1), size: 50 });
      }
    } catch (reason) {
      setRows([]);
      setOracleMeta(null);
      setError(reason.message);
    } finally {
      setLoading(false);
    }
  }, [active, batchId, guideFilters, hasOracleGuideFilter, isGuiaLegado, isOracleGuides, serverSearch, section.endpoint]);

  useEffect(() => {
    if (
      active !== "digitalizacao"
      && active !== "relatorios"
      && active !== "integracao"
      && active !== "configuracoes"
      && active !== "departamentos"
    ) {
      loadRows();
    }
  }, [active, loadRows]);

  useEffect(() => {
    const onPopState = () => {
      const fromPath = sectionFromPathname();
      if (fromPath) setActive(fromPath);
      else if (window.location.pathname === "/" || window.location.pathname === "") {
        /* keep current unless leaving legado */
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    const desired = pathForSection(active);
    if (window.location.pathname !== desired) {
      window.history.pushState({}, "", desired);
    }
  }, [active]);

  // A selecao vale para a pagina exibida (como o "Seleciona tudo" do GED antigo).
  useEffect(() => {
    setSelectedGuideIds(new Set());
    setSelectedCaixaIds(new Set());
    setConfirmCaixaDelete(false);
  }, [rows, active]);

  function toggleGuideSelection(id) {
    setSelectedGuideIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAllGuides(ids, checked) {
    setSelectedGuideIds((current) => {
      const next = new Set(current);
      ids.forEach((id) => (checked ? next.add(id) : next.delete(id)));
      return next;
    });
  }

  function toggleCaixaSelection(id) {
    setConfirmCaixaDelete(false);
    setSelectedCaixaIds((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAllCaixas(ids, checked) {
    setConfirmCaixaDelete(false);
    setSelectedCaixaIds((current) => {
      const next = new Set(current);
      ids.forEach((id) => (checked ? next.add(id) : next.delete(id)));
      return next;
    });
  }

  function viewGuide(row) {
    setGuideViewer({
      title: `Guia ${row.guia}`,
      subtitle: row.arquivo,
      path: `guias/${row.id}/pdf/`,
      filename: `guia-${row.guia}.pdf`,
      guide: row,
      mode: "view",
    });
  }

  function viewGuiaLegado(row) {
    setGuideViewer({
      title: `Guia legado ${row.guia}`,
      subtitle: row.arquivo,
      path: `guias-legado/${row.id}/pdf/`,
      filename: `guia-legado-${row.guia || row.id}.pdf`,
      guide: { guia: row.guia, arquivo: row.arquivo, data_guia: row.data_viagem },
      mode: "view",
    });
  }

  function editGuide(row) {
    setGuideViewer({
      title: `Guia ${row.guia}`,
      subtitle: row.arquivo,
      path: `guias/${row.id}/pdf/`,
      filename: `guia-${row.guia}.pdf`,
      guide: row,
      mode: "edit",
    });
  }

  function viewOracleGuide(row) {
    const useLegado = Boolean(row.legado_id) && (!row.guia_id || row.situacao === "legado" || !row.arquivo);
    const path = useLegado
      ? `guias-legado/${row.legado_id}/pdf/`
      : `guias/${row.guia_id}/pdf/`;
    setGuideViewer({
      title: `Guia ${row.guia}`,
      subtitle: row.arquivo,
      path,
      filename: `guia-${row.guia}.pdf`,
      guide: row,
      mode: "view",
    });
  }

  function editOracleGuide(row) {
    if (!row.guia_id) return;
    setGuideViewer({
      title: `Guia ${row.guia}`,
      subtitle: row.arquivo,
      path: `guias/${row.guia_id}/pdf/`,
      filename: `guia-${row.guia}.pdf`,
      guide: row,
      mode: "edit",
    });
  }

  async function deleteOracleGuide(row) {
    if (!row.guia_id) return;
    const confirmed = await confirm({
      title: "Excluir guia?",
      description: `A guia ${row.guia} sera removida do RedGED. Esta acao nao pode ser desfeita.`,
      confirmLabel: "Excluir",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!confirmed) return;
    setError("");
    try {
      await api(`guias/${row.guia_id}/`, { method: "DELETE" });
      await loadRows();
    } catch (reason) {
      setError(reason.message);
    }
  }

  function mergeSelectedGuides() {
    const ids = rows.filter((row) => selectedGuideIds.has(row.id)).map((row) => row.id);
    if (!ids.length) return;
    setGuideViewer({
      title: `${ids.length} ${ids.length === 1 ? "guia selecionada" : "guias selecionadas"}`,
      subtitle: "PDFs juntados em um unico documento",
      path: `guias/juntar-pdf/?ids=${ids.join(",")}`,
      filename: `guias-${ids.length}.pdf`,
      mode: "view",
    });
  }
  useEffect(() => {
    if (active === "lotes" || active === "guias" || active === "guias-do-lote" || active === "guias-oracle") {
      api("caixas/")
        .then(setCaixas)
        .catch(() => setCaixas([]));
    }
    if (active === "guias-do-lote") {
      setReferenceError("");
      Promise.all([api("lotes/"), api("status/")])
        .then(([lotRecords, statusRecords]) => {
          setLotes(lotRecords);
          setStatuses(statusRecords);
        })
        .catch((reason) => setReferenceError(reason.message));
    }
    if (active === "usuarios") {
      setReferenceError("");
      api("grupos/")
        .then(setGroups)
        .catch((reason) => setReferenceError(reason.message));
    }
  }, [active]);

  async function saveRecord(event) {
    event.preventDefault();
    setSaving(true);
    setFormError("");
    const formData = new FormData(event.currentTarget);
    const payload = Object.fromEntries(formData.entries());
    if (active === "usuarios") {
      // Sempre envia a lista (mesmo vazia) para permitir tirar grupos no Editar.
      payload.groups = formData.getAll("groups").map(Number).filter((id) => Number.isFinite(id));
      payload.is_active = formData.get("is_active") === "on";
      if (!payload.password) delete payload.password;
      delete payload.group; // evita campo residual do FormData
    }
    if (active === "grupos") {
      payload.module_permissions = groupMatrix;
    }
    Object.keys(payload).forEach((key) => {
      if (payload[key] === "") delete payload[key];
    });
    try {
      const path = active === "guias-oracle" && editing?.id
        ? `guias/${editing.id}/`
        : `${section.endpoint}/${editing ? `${editing.id}/` : ""}`;
      await api(path, {
        method: editing ? "PATCH" : "POST",
        body: JSON.stringify(payload),
      });
      setCreating(false);
      setEditing(null);
      await loadRows();
      if (active === "grupos") {
        api("me/permissions/").then(setModulePerms).catch(() => {});
      }
    } catch (reason) {
      setFormError(reason.message);
    } finally {
      setSaving(false);
    }
  }

  function applyGuideFilters(event) {
    event.preventDefault();
    const filters = Object.fromEntries(new FormData(event.currentTarget).entries());
    setGuideFilters(
      Object.fromEntries(Object.entries(filters).filter(([, value]) => value)),
    );
  }

  useEffect(() => {
    setCaixaMarks({});
    setMarksMessage({ type: "", text: "" });
  }, [active]);

  function writeCaixaMark(copy, row, next) {
    if (next.legado === Boolean(row.legado) && next.obsoleto === Boolean(row.obsoleto)) {
      delete copy[row.id];
    } else {
      copy[row.id] = next;
    }
  }

  function toggleCaixaMark(row) {
    setMarksMessage({ type: "", text: "" });
    setCaixaMarks((current) => {
      const base = current[row.id] ?? { legado: Boolean(row.legado), obsoleto: Boolean(row.obsoleto) };
      const next = base.legado || base.obsoleto
        ? { legado: false, obsoleto: false }
        : { legado: true, obsoleto: false };
      const copy = { ...current };
      writeCaixaMark(copy, row, next);
      return copy;
    });
  }

  function setCaixaMark(row, kind) {
    setMarksMessage({ type: "", text: "" });
    setCaixaMarks((current) => {
      const next = kind === "obsoleto"
        ? { legado: false, obsoleto: true }
        : { legado: true, obsoleto: false };
      const copy = { ...current };
      writeCaixaMark(copy, row, next);
      return copy;
    });
  }

  function toggleCaixaMarkColumn(_field, enabled, pageRows) {
    setMarksMessage({ type: "", text: "" });
    setCaixaMarks((current) => {
      const copy = { ...current };
      const next = enabled
        ? { legado: true, obsoleto: false }
        : { legado: false, obsoleto: false };
      for (const row of pageRows) {
        writeCaixaMark(copy, row, next);
      }
      return copy;
    });
  }

  async function saveCaixaMarks() {
    const itens = Object.entries(caixaMarks).map(([id, marks]) => ({ id: Number(id), ...marks }));
    if (!itens.length) return;
    setSavingMarks(true);
    setMarksMessage({ type: "", text: "" });
    try {
      await api("caixas/marcar/", { method: "POST", body: JSON.stringify({ itens }) });
      setCaixaMarks({});
      await loadRows();
      setMarksMessage({ type: "ok", text: `${itens.length} ${itens.length === 1 ? "caixa atualizada" : "caixas atualizadas"}.` });
    } catch (reason) {
      setMarksMessage({ type: "error", text: reason.message });
    } finally {
      setSavingMarks(false);
    }
  }

  async function deleteSelectedCaixas() {
    const ids = rows.filter((row) => selectedCaixaIds.has(row.id)).map((row) => row.id);
    if (!ids.length || deletingCaixas) return;
    setDeletingCaixas(true);
    setError("");
    try {
      await api("caixas/excluir/", { method: "POST", body: JSON.stringify({ ids }) });
      setCaixaMarks((current) => {
        const copy = { ...current };
        ids.forEach((id) => delete copy[id]);
        return copy;
      });
      setSelectedCaixaIds(new Set());
      setConfirmCaixaDelete(false);
      const page = pageInfo?.page || 1;
      if (rows.length - ids.length <= 0 && page > 1) {
        setGuideFilters((current) => ({ ...current, page: String(page - 1) }));
      } else {
        await loadRows();
      }
    } catch (reason) {
      setError(reason.message);
    } finally {
      setDeletingCaixas(false);
    }
  }

  async function deleteCaixa(row) {
    setError("");
    try {
      await api(`caixas/${row.id}/`, { method: "DELETE" });
      setCaixaMarks((current) => {
        if (!current[row.id]) return current;
        const copy = { ...current };
        delete copy[row.id];
        return copy;
      });
      await loadRows();
    } catch (reason) {
      setError(reason.message);
    }
  }

  function clearGuideFilters() {
    setGuideFormKey((current) => current + 1);
    setGuideFilters({});
  }

  function closeCreateDialog() {
    setCreating(false);
    setEditing(null);
    setFormError("");
  }

  async function deleteRecord(row) {
    const confirmed = await confirm({
      title: "Excluir registro?",
      description: `O registro sera removido de ${section.label.toLowerCase()}. Esta acao nao pode ser desfeita.`,
      confirmLabel: "Excluir",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!confirmed) {
      return;
    }
    setError("");
    try {
      await api(`${section.endpoint}/${row.id}/`, { method: "DELETE" });
      await loadRows();
    } catch (reason) {
      setError(reason.message);
    }
  }

  const guideModeKeys = ["guias-do-lote", "guias-oracle"];
  const activeGroup = navGroups.find((group) => group.keys.includes(guideModeKeys.includes(active) ? "guias" : active));
  // O menu Guias abre a busca unificada no DB_REDGED (Guia + GuiaLegado).
  const openSection = (key) => {
    const next = key === "guias" ? "guias-oracle" : key;
    setActive(next);
    setCreating(false);
    setEditing(null);
    setSearch("");
    setGuideFilters({});
  };

  function renderNavItem([key, item]) {
    const Icon = item.icon;
    const isActive = active === key || (key === "guias" && guideModeKeys.includes(active));
    return (
      <button
        aria-current={isActive ? "page" : undefined}
        className="sidebar-nav-item group relative flex w-full min-w-0 items-center gap-3 rounded-md px-3 py-2 text-left text-[13px] font-medium transition-colors"
        data-active={isActive ? "true" : "false"}
        key={key}
        onClick={() => openSection(key)}
        type="button"
      >
        {isActive ? <span aria-hidden="true" className="sidebar-nav-bar absolute inset-y-2 left-0 w-1 rounded-full" /> : null}
        <Icon className="shrink-0 opacity-90" size={18} strokeWidth={isActive ? 2.25 : 1.85} />
        <span className="min-w-0 flex-1 truncate">{item.label}</span>
      </button>
    );
  }

  return (
    <div className="min-h-screen w-full min-w-0 overflow-x-hidden bg-background">
      <aside className="sidebar-navigation fixed inset-y-0 left-0 z-20 hidden max-h-screen w-60 flex-col overflow-y-auto overscroll-contain border-r px-3 py-4 lg:flex">
        <a className="sidebar-brand mb-6 flex flex-none items-center gap-3 rounded-md px-2 py-1" href="#">
          <img alt="Grupo Redentor" className="brand-logo brand-logo-dark h-10 w-10 rounded-full object-cover ring-1 ring-white/20" src="/brand/grupo-redentor-azul.jpg" />
          <span>
            <strong className="block font-display text-xl leading-tight tracking-tight">RedGED</strong>
            <small className="block text-xs">Grupo Redentor</small>
          </span>
        </a>
        <div className="flex-1 space-y-7">
          {navGroups.map((group) => {
            const items = visibleSections.filter(([key]) => group.keys.includes(key));
            if (items.length === 0) return null;
            return (
              <nav aria-label={group.label} key={group.label}>
                <p className="sidebar-nav-label mb-2 px-3 text-[10px] font-bold uppercase tracking-[0.18em]">{group.label}</p>
                <div className="space-y-0.5">{items.map(renderNavItem)}</div>
              </nav>
            );
          })}
        </div>
        <div className="sidebar-user-block mt-6 flex-none border-t pt-4">
          <div className="flex items-center gap-3 rounded-lg px-2 py-2">
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-white/15 text-xs font-bold uppercase text-white">{(user.first_name || user.username).slice(0, 2)}</span>
            <span className="min-w-0">
              <strong className="block truncate text-sm font-semibold text-white">{user.first_name || user.username}</strong>
              <small className="block truncate text-xs text-white/65">{user.groups.join(", ") || "Usuario"}</small>
            </span>
          </div>
          <div className="mt-2 flex gap-2">
            <ThemeToggle onDarkSurface onToggle={onToggleTheme} theme={theme} />
            <Button className="flex-1 justify-center border-white/20 bg-white/10 text-white hover:bg-white/15 hover:text-white" onClick={onLogout} variant="outline">
              <LogOut size={16} /> Sair
            </Button>
          </div>
        </div>
      </aside>
      <main className="app-workspace relative min-h-screen min-w-0 max-w-full lg:pl-60">
        <header className="sticky top-0 z-10 border-b border-border bg-card/95 backdrop-blur-sm">
          <div className="flex h-14 items-center justify-between px-4 sm:px-6 lg:px-8">
            <div className="flex min-w-0 items-center gap-3">
              <img alt="Grupo Redentor" className={`brand-logo h-9 w-9 rounded-full object-cover ring-1 ring-border lg:hidden ${theme === "dark" ? "brand-logo-dark" : "brand-logo-light"}`} src={theme === "dark" ? "/brand/grupo-redentor-azul.jpg" : "/brand/grupo-redentor-claro.jpg"} />
              <div className="min-w-0">
                <p className="truncate text-[10px] font-bold uppercase tracking-[0.14em] text-muted-foreground">
                  {activeGroup?.label ?? "Area de trabalho"}
                  <span className="mx-1.5 text-border">·</span>
                  <span className="text-foreground/80">{section.label}</span>
                </p>
                <h1 className="truncate font-display text-sm font-semibold tracking-tight text-foreground">RedGED</h1>
              </div>
            </div>
            <div className="flex items-center gap-2 sm:gap-3">
              <ThemeToggle className="h-9 w-9 lg:hidden" onToggle={onToggleTheme} theme={theme} />
              <span className="hidden text-right md:block">
                <strong className="block text-xs font-semibold text-foreground">{user.first_name || user.username}</strong>
                <small className="text-[11px] text-muted-foreground">{user.groups[0] || "Conta ativa"}</small>
              </span>
              <span className="grid h-9 w-9 place-items-center rounded-lg bg-navy text-xs font-bold uppercase text-navy-foreground md:hidden">{(user.first_name || user.username).slice(0, 2)}</span>
              <Button aria-label="Sair da conta" className="h-9 w-9 rounded-lg lg:hidden" onClick={onLogout} size="icon" variant="outline">
                <LogOut size={16} />
              </Button>
            </div>
          </div>
          <nav aria-label="Navegacao movel" className="mobile-section-nav flex gap-1.5 overflow-x-auto border-t border-border px-4 py-2.5 lg:hidden">
            {visibleSections.map(([key, item]) => {
              const Icon = item.icon;
              const isActive = active === key || (key === "guias" && guideModeKeys.includes(active));
              return (
                <button
                  aria-current={isActive ? "page" : undefined}
                  className={`flex shrink-0 items-center gap-2 rounded-lg border px-3 py-2 text-xs font-semibold transition-colors ${isActive ? "border-navy bg-navy text-navy-foreground" : "border-transparent bg-muted/80 text-muted-foreground hover:text-foreground"}`}
                  key={key}
                  onClick={() => openSection(key)}
                  type="button"
                >
                  <Icon size={15} />
                  <span className="max-w-[8rem] truncate">{item.label}</span>
                </button>
              );
            })}
          </nav>
        </header>
        <div className="relative mx-auto w-full min-w-0 max-w-[1440px] space-y-5 px-4 py-5 sm:px-6 sm:py-6 lg:px-8 lg:py-7 2xl:max-w-[1680px]" key={active}>
          {active === "digitalizacao" ? (
            <>
              <StationDevicePrompt />
              <DigitalizationPanel
                canExecute={canExecute}
                canWrite={canWrite}
                isAdmin={isAdmin}
                onOpenConference={(loteId) => {
                  setBatchId(String(loteId));
                  setActive("guias-do-lote");
                }}
              />
            </>
          ) : active === "relatorios" ? (
            <ReportsPanel isAdmin={isAdmin} onNavigateSection={setActive} />
          ) : active === "integracao" ? (
            <IntegrationPanel />
          ) : active === "auditoria" ? (
            <AuditoriaPanel api={api} />
          ) : active === "departamentos" ? (
            <DepartmentsPanel api={api} />
          ) : active === "configuracoes" ? (
            <SettingsPanel isAdmin={isAdmin} onNavigateSection={setActive} />
          ) : (
            <div className="animate-fade-up space-y-6">
              <PageHeader
                actions={(
                  <>
                    <label className="relative block w-full sm:w-72">
                      <Search aria-hidden="true" className="pointer-events-none absolute left-3 top-3 text-muted-foreground" size={16} />
                      <Input
                        aria-label={`Buscar ${section.label.toLowerCase()}`}
                        className="pl-9"
                        onChange={(event) => {
                          setSearch(event.target.value);
                          // Nova busca volta para a primeira pagina.
                          setGuideFilters((current) => (current.page ? { ...current, page: "" } : current));
                        }}
                        placeholder={`Buscar ${section.label.toLowerCase()}...`}
                        value={search}
                      />
                    </label>
                    {canWrite ? (
                      <Button onClick={() => { setEditing(null); setCreating(true); }} type="button" variant="accent">
                        <span className="text-lg leading-none">+</span> Novo registro
                      </Button>
                    ) : null}
                  </>
                )}
                description={
                  active === "status"
                    ? "Rotulos e cores das guias em lote. O envio ao cadastro definitivo depende dos quatro status do fluxo abaixo."
                    : section.description
                }
                eyebrow={activeGroup?.label ?? "Acervo digital"}
                icon={section.icon}
                title={active === "status" ? "Status da conferencia" : section.label}
              />
              {active === "status" && (
                <div className="flex flex-col gap-4">
                  <StatusFlowStrip statuses={rows} />
                  <details className="rounded-xl border border-border bg-muted/10 px-4 py-3 text-sm text-muted-foreground">
                    <summary className="cursor-pointer font-medium text-foreground marker:content-none [&::-webkit-details-marker]:hidden">
                      Posso criar novos status?
                    </summary>
                    <p className="mt-2">
                      Sim — para classificar manualmente ou filtrar na conferencia. Eles <strong className="text-foreground">nao substituem</strong> os quatro do fluxo (Aguardando, Registrada, Concluida, Duplicada), usados automaticamente ao digitalizar e ao enviar lote.
                    </p>
                  </details>
                </div>
              )}
              {isGuiaLegado && pageInfo ? (
                <p className="text-sm text-muted-foreground" role="status">
                  {pageInfo.count.toLocaleString("pt-BR")} registro(s) encontrado(s)
                  {search.trim() ? ` para “${search.trim()}”` : ""}.
                </p>
              ) : null}
              {active === "usuarios" && referenceError && (
                <p className="rounded-xl border border-danger-border bg-danger-soft p-3 text-sm text-danger" role="alert">{referenceError}</p>
              )}
              {active === "guias-do-lote" && (
                <>
                  <Label className="max-w-md">
                    Filtrar por lote
                    <Select
                      onChange={(event) => setBatchId(event.target.value)}
                      value={batchId}
                    >
                      <option value="">Todos os lotes</option>
                      {lotes.map((lote) => (
                        <option key={lote.id} value={lote.id}>
                          {lote.nome_do_lote || `Lote ${lote.id}`}
                        </option>
                      ))}
                    </Select>
                  </Label>
                  {referenceError && <p className="rounded-xl border border-danger-border bg-danger-soft p-3 text-sm text-danger" role="alert">{referenceError}</p>}
                </>
              )}
              {(active === "guias" || active === "guias-do-lote") && (
                <details className="group rounded-lg border border-border bg-card p-4" open>
                  <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-foreground">
                    <Search aria-hidden="true" className="text-primary-strong" size={16} />
                    Localizar guias
                    <span aria-hidden="true" className="ml-auto text-xs font-normal text-muted-foreground group-open:hidden">Expandir</span>
                  </summary>
                  <form
                    className="mt-4 space-y-4"
                    key={guideFormKey}
                    onChange={(event) => {
                      // Busca sozinha 0,5 s depois de parar de digitar.
                      const formElement = event.currentTarget;
                      clearTimeout(guideSearchTimer.current);
                      guideSearchTimer.current = setTimeout(() => {
                        const values = Object.fromEntries(new FormData(formElement).entries());
                        setGuideFilters(Object.fromEntries(Object.entries(values).filter(([, value]) => value)));
                      }, 500);
                    }}
                    onSubmit={applyGuideFilters}
                  >
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      <Label className="text-xs text-muted-foreground sm:col-span-2 lg:col-span-3">
                        Localizar a guia pelo numero
                        <Input autoFocus defaultValue={guideFilters.guia ?? ""} inputMode="numeric" name="guia" placeholder="Ex.: 3026135843" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Data inicial
                        <Input defaultValue={guideFilters.data_inicial ?? ""} name="data_inicial" type="date" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Data final
                        <Input defaultValue={guideFilters.data_final ?? ""} name="data_final" type="date" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Linha
                        <Input defaultValue={guideFilters.linha ?? ""} name="linha" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Matricula
                        <Input defaultValue={guideFilters.matricula ?? ""} name="matricula" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Motorista
                        <Input defaultValue={guideFilters.motorista ?? ""} name="motorista" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Carro
                        <Input defaultValue={guideFilters.carro ?? ""} name="carro" />
                      </Label>
                    </div>
                    <div className="flex flex-wrap items-center justify-end gap-2">
                      <Button onClick={clearGuideFilters} type="button" variant="outline">Limpar</Button>
                      <Button type="submit">Buscar</Button>
                    </div>
                  </form>
                </details>
              )}
              {isOracleGuides && (
                <details className="group rounded-lg border border-border bg-card p-4" open>
                  <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-foreground">
                    <Search aria-hidden="true" className="text-primary-strong" size={16} />
                    Busca avancada
                    <span aria-hidden="true" className="ml-auto text-xs font-normal text-muted-foreground group-open:hidden">Expandir</span>
                  </summary>
                  <form className="mt-4 space-y-4" key={guideFormKey} onSubmit={applyGuideFilters}>
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                      <Label className="text-xs text-muted-foreground sm:col-span-2 lg:col-span-4">
                        Busca livre
                        <Input defaultValue={guideFilters.q ?? ""} name="q" placeholder="Procura em numero, caixa, arquivo, empresa, linha, carro, placa, matricula e motorista" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Numero da guia
                        <Input autoFocus defaultValue={guideFilters.guia ?? ""} name="guia" placeholder="Ex.: 3026135843" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Caixa
                        <Input defaultValue={guideFilters.caixa ?? ""} name="caixa" placeholder="Ex.: 04281" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Ano
                        <Input defaultValue={guideFilters.ano ?? ""} inputMode="numeric" name="ano" placeholder="Ex.: 2009" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Arquivo
                        <Input defaultValue={guideFilters.arquivo ?? ""} name="arquivo" placeholder="Parte do nome do arquivo" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Data inicial
                        <Input defaultValue={guideFilters.data_inicial ?? ""} name="data_inicial" type="date" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Data final
                        <Input defaultValue={guideFilters.data_final ?? ""} name="data_final" type="date" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Linha
                        <Input defaultValue={guideFilters.linha ?? ""} name="linha" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Carro
                        <Input defaultValue={guideFilters.carro ?? ""} name="carro" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Empresa
                        <Input defaultValue={guideFilters.empresa ?? ""} name="empresa" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Placa
                        <Input defaultValue={guideFilters.placa ?? ""} name="placa" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Matricula do motorista
                        <Input defaultValue={guideFilters.matricula ?? ""} name="matricula" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Nome do motorista
                        <Input defaultValue={guideFilters.motorista ?? ""} name="motorista" />
                      </Label>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-xs text-muted-foreground">
                        Informe ao menos: busca livre, numero da guia, periodo, ano, caixa, matricula ou carro. Os demais campos refinam a busca.
                      </p>
                      <div className="flex gap-2">
                        <Button onClick={clearGuideFilters} type="button" variant="outline">Limpar</Button>
                        <Button type="submit">Buscar</Button>
                      </div>
                    </div>
                  </form>
                </details>
              )}
              {isGuiaLegado && (
                <details className="group rounded-lg border border-border bg-card p-4" open>
                  <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-foreground">
                    <Search aria-hidden="true" className="text-primary-strong" size={16} />
                    Busca avancada
                    <span aria-hidden="true" className="ml-auto text-xs font-normal text-muted-foreground group-open:hidden">Expandir</span>
                  </summary>
                  <form className="mt-4 space-y-4" key={guideFormKey} onSubmit={applyGuideFilters}>
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                      <Label className="text-xs text-muted-foreground">
                        Numero da guia
                        <Input defaultValue={guideFilters.guia ?? ""} name="guia" placeholder="Ex.: 4725796708" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Caixa
                        <Input defaultValue={guideFilters.caixa ?? ""} name="caixa" placeholder="Ex.: 04281" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Ano
                        <Input defaultValue={guideFilters.ano ?? ""} inputMode="numeric" name="ano" placeholder="Ex.: 2009" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Arquivo
                        <Input defaultValue={guideFilters.arquivo ?? ""} name="arquivo" placeholder="Parte do nome do arquivo" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Data inicial
                        <Input defaultValue={guideFilters.data_inicial ?? ""} name="data_inicial" type="date" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Data final
                        <Input defaultValue={guideFilters.data_final ?? ""} name="data_final" type="date" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Linha
                        <Input defaultValue={guideFilters.linha ?? ""} name="linha" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Carro
                        <Input defaultValue={guideFilters.carro ?? ""} name="carro" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Empresa
                        <Input defaultValue={guideFilters.empresa ?? ""} name="empresa" />
                      </Label>
                      <Label className="text-xs text-muted-foreground">
                        Matricula do motorista
                        <Input defaultValue={guideFilters.matricula ?? ""} name="matricula" />
                      </Label>
                      <Label className="text-xs text-muted-foreground sm:col-span-2">
                        Nome do motorista
                        <Input defaultValue={guideFilters.motorista ?? ""} name="motorista" />
                      </Label>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-xs text-muted-foreground">
                        Os campos preenchidos se combinam. Guias antigas de 2009 sao localizadas pela caixa ou pelo arquivo.
                      </p>
                      <div className="flex gap-2">
                        <Button onClick={clearGuideFilters} type="button" variant="outline">Limpar</Button>
                        <Button type="submit">Buscar</Button>
                      </div>
                    </div>
                  </form>
                </details>
              )}
              <div className="flex items-center justify-between gap-3">
                <div>
                  <CardTitle>{isOracleGuides ? "Guias encontradas" : `${section.label} recentes`}</CardTitle>
                  <p aria-live="polite" className="mt-1 text-xs text-muted-foreground">
                    {loading
                      ? (isOracleGuides ? "Consultando..." : "Atualizando registros...")
                      : isOracleGuides && oracleMeta
                        ? `${oracleMeta.total} ${oracleMeta.total === 1 ? "guia encontrada" : "guias encontradas"} · ${oracleMeta.digitalizadas} digitalizada(s) · pagina ${oracleMeta.page} de ${oracleMeta.pages}`
                        : pageInfo
                          ? `${pageInfo.count.toLocaleString("pt-BR")} ${pageInfo.count === 1 ? "registro" : "registros"} · pagina ${pageInfo.page} de ${Math.max(1, Math.ceil(pageInfo.count / pageInfo.size))}`
                          : `${rows.length} ${rows.length === 1 ? "registro" : "registros"} nesta lista`}
                  </p>
                  {isOracleGuides && oracleMeta?.truncated && !loading && (
                    <p className="mt-1 text-xs text-warning" role="status">
                      Resultado limitado a {oracleMeta.limit} registros por base. Refine os filtros para ver as demais.
                    </p>
                  )}
                  {isOracleGuides && oracleMeta?.parcial && !loading && (
                    <p className="mt-1 text-xs text-warning" role="status">
                      Busca livre sem outros filtros: nas guias digitalizadas procura so por numero, matricula e carro. Combine com Ano, Periodo ou Caixa para procurar em todos os campos.
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {active === "guias" && rows.length > 0 && (
                    <>
                      <Button
                        className="rounded-xl"
                        disabled={loading}
                        onClick={() => {
                          const allSelected = rows.every((row) => selectedGuideIds.has(row.id));
                          toggleAllGuides(rows.map((row) => row.id), !allSelected);
                        }}
                        size="sm"
                        variant="outline"
                      >
                        {rows.every((row) => selectedGuideIds.has(row.id)) ? "Limpar selecao" : "Selecionar tudo"}
                      </Button>
                      {canExecute ? (
                        <Button
                          className="rounded-xl"
                          disabled={loading || selectedGuideIds.size === 0}
                          onClick={mergeSelectedGuides}
                          size="sm"
                          title="Junta os PDFs das guias marcadas em um unico documento (botao Enviar do GED antigo)"
                        >
                          <Files aria-hidden="true" size={14} /> Juntar PDFs{selectedGuideIds.size ? ` (${selectedGuideIds.size})` : ""}
                        </Button>
                      ) : null}
                    </>
                  )}
                  {active === "caixas" && canWrite && selectedCaixaIds.size > 0 ? (
                    confirmCaixaDelete ? (
                      <span className="inline-flex items-center gap-2 text-sm">
                        <span>
                          {selectedCaixaIds.size === 1
                            ? "Excluir 1 caixa?"
                            : `Excluir ${selectedCaixaIds.size} caixas?`}
                        </span>
                        <button
                          className="font-medium text-danger hover:underline disabled:opacity-50"
                          disabled={deletingCaixas}
                          onClick={deleteSelectedCaixas}
                          type="button"
                        >
                          {deletingCaixas ? "Excluindo..." : "Confirmar"}
                        </button>
                        <button
                          className="text-muted-foreground hover:text-foreground hover:underline"
                          disabled={deletingCaixas}
                          onClick={() => setConfirmCaixaDelete(false)}
                          type="button"
                        >
                          Cancelar
                        </button>
                      </span>
                    ) : (
                      <Button
                        className="rounded-xl"
                        onClick={() => setConfirmCaixaDelete(true)}
                        size="sm"
                        type="button"
                        variant="destructive"
                      >
                        Excluir selecionados ({selectedCaixaIds.size})
                      </Button>
                    )
                  ) : null}
                  <Button className="rounded-xl" disabled={isOracleGuides && !hasOracleGuideFilter} onClick={loadRows} size="sm" variant="outline">Atualizar</Button>
                  {active === "caixas" && canWrite ? (
                    <>
                      <Button
                        className="rounded-xl"
                        disabled={savingMarks || Object.keys(caixaMarks).length === 0}
                        onClick={() => setCaixaMarks({})}
                        size="sm"
                        variant="outline"
                      >
                        Descartar
                      </Button>
                      <Button
                        className="rounded-xl"
                        disabled={savingMarks || Object.keys(caixaMarks).length === 0}
                        onClick={saveCaixaMarks}
                        size="sm"
                        variant="accent"
                      >
                        {savingMarks ? "Salvando..." : `Salvar marcacoes${Object.keys(caixaMarks).length ? ` (${Object.keys(caixaMarks).length})` : ""}`}
                      </Button>
                    </>
                  ) : null}
                </div>
              </div>
              {active === "caixas" && (
                marksMessage.text ? (
                  <p
                    className={`rounded-xl border p-3 text-sm ${marksMessage.type === "error" ? "border-danger-border bg-danger-soft text-danger" : "border-success-border bg-success-soft text-success"}`}
                    role={marksMessage.type === "error" ? "alert" : "status"}
                  >
                    {marksMessage.text}
                  </p>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    A primeira coluna seleciona as caixas desta pagina para excluir juntas. Legado/Obsoleto só marca a caixa: marque para Legado, troque para Obsoleto no controle ao lado e clique em Salvar marcacoes.
                  </p>
                )
              )}
              <DataTable
                marks={active === "caixas" ? caixaMarks : undefined}
                onSetMark={active === "caixas" ? setCaixaMark : undefined}
                onToggleMark={active === "caixas" ? toggleCaixaMark : undefined}
                onToggleMarkColumn={active === "caixas" ? toggleCaixaMarkColumn : undefined}
                canEditGuide={
                  (active === "guias" || isOracleGuides) ? canEditGuides : false
                }
                canWrite={isGuiaLegado ? false : canWrite}
                emptyDescription={isOracleGuides
                  ? oracleMeta?.aviso
                    ? "Confira o numero informado em Caixa e tente novamente."
                    : hasOracleGuideFilter
                      ? "Nenhuma guia corresponde aos filtros informados."
                      : "Informe o numero da guia, periodo, ano, caixa, matricula ou carro e clique em Buscar."
                  : isGuiaLegado
                    ? "Importe os metadados com o comando import_guias_legado ou ajuste a busca."
                    : undefined}
                emptyTitle={isOracleGuides
                  ? oracleMeta?.aviso
                    ? oracleMeta.aviso
                    : hasOracleGuideFilter ? "Nenhuma guia encontrada" : "Consulte as guias"
                  : isGuiaLegado
                    ? "Nenhuma guia legado encontrada"
                    : undefined}
                error={error}
                loading={loading}
                onDelete={
                  isGuiaLegado
                    ? undefined
                    : active === "caixas"
                      ? deleteCaixa
                      : isOracleGuides
                        ? deleteOracleGuide
                        : deleteRecord
                }
                onEdit={
                  isGuiaLegado
                    ? undefined
                    : active === "guias"
                      ? editGuide
                      : isOracleGuides
                        ? editOracleGuide
                        : (row) => {
                            setFormError("");
                            setEditing(row);
                            setCreating(true);
                          }
                }
                onCreate={isGuiaLegado ? undefined : () => { setEditing(null); setCreating(true); }}
                onRetry={loadRows}
                onView={
                  active === "guias"
                    ? viewGuide
                    : isOracleGuides
                      ? viewOracleGuide
                      : isGuiaLegado
                        ? viewGuiaLegado
                        : undefined
                }
                rows={rows}
                search={isGuiaLegado || active === "caixas" ? "" : search}
                section={active}
                selection={active === "guias"
                  ? { selected: selectedGuideIds, onToggle: toggleGuideSelection, onToggleAll: toggleAllGuides }
                  : active === "caixas" && canWrite
                    ? { selected: selectedCaixaIds, onToggle: toggleCaixaSelection, onToggleAll: toggleAllCaixas }
                    : undefined}
              />
              {isOracleGuides && oracleMeta && oracleMeta.pages > 1 && (
                <div className="flex items-center justify-end gap-2">
                  <Button
                    disabled={loading || oracleMeta.page <= 1}
                    onClick={() => setGuideFilters((current) => ({ ...current, page: String(oracleMeta.page - 1) }))}
                    size="sm"
                    variant="outline"
                  >
                    Anterior
                  </Button>
                  <Button
                    disabled={loading || oracleMeta.page >= oracleMeta.pages}
                    onClick={() => setGuideFilters((current) => ({ ...current, page: String(oracleMeta.page + 1) }))}
                    size="sm"
                    variant="outline"
                  >
                    Proxima
                  </Button>
                </div>
              )}
              {(active === "guias" || active === "caixas" || isGuiaLegado) && pageInfo && pageInfo.count > pageInfo.size && (
                <div className="flex items-center justify-end gap-2">
                  <Button
                    disabled={loading || pageInfo.page <= 1}
                    onClick={() => setGuideFilters((current) => ({ ...current, page: String(pageInfo.page - 1) }))}
                    size="sm"
                    variant="outline"
                  >
                    Anterior
                  </Button>
                  <Button
                    disabled={loading || pageInfo.page * pageInfo.size >= pageInfo.count}
                    onClick={() => setGuideFilters((current) => ({ ...current, page: String(pageInfo.page + 1) }))}
                    size="sm"
                    variant="outline"
                  >
                    Proxima
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      </main>
      {guideViewer && (
        <GuideFileViewer
          canEdit={guideViewer.mode === "edit" && canEditGuides}
          caixas={caixas}
          onClose={closeGuideViewer}
          onSaved={(saved, localId) => {
            setRows((current) =>
              current.map((row) => {
                const matches =
                  row.guia_id === localId
                  || row.id === localId
                  || String(row.guia_id) === String(localId)
                  || String(row.id) === String(localId);
                if (!matches) return row;
                return {
                  ...row,
                  guia: saved.guia ?? row.guia,
                  data_guia: saved.data_guia ?? row.data_guia,
                  empresa: saved.empresa ?? row.empresa,
                  linha: saved.linha ?? row.linha,
                  carro: saved.carro ?? row.carro,
                  placa: saved.placa ?? row.placa,
                  matricula_motorista: saved.matricula_motorista ?? row.matricula_motorista,
                  nome_motorista: saved.nome_motorista ?? row.nome_motorista,
                  arquivo: saved.arquivo ?? row.arquivo,
                  caixa: saved.caixa ?? row.caixa,
                  caixa_nome: saved.caixa_nome ?? row.caixa_nome,
                };
              }),
            );
            setGuideViewer((current) =>
              current
                ? {
                    ...current,
                    title: `Guia ${saved.guia || localId}`,
                    subtitle: saved.arquivo || current.subtitle,
                    guide: {
                      ...current.guide,
                      ...saved,
                      guia_id: current.guide?.guia_id ?? localId,
                    },
                  }
                : current,
            );
          }}
          viewer={guideViewer}
        />
      )}
      {creating && (
        <div
          className="fixed inset-0 z-40 grid animate-fade-in place-items-center bg-navy/55 p-4 backdrop-blur-sm"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeCreateDialog();
          }}
        >
          <Card aria-labelledby="create-title" aria-modal="true" className="max-h-[90vh] w-full max-w-lg animate-dialog-in overflow-y-auto shadow-elevated" role="dialog">
            <CardHeader>
              <CardTitle id="create-title">{editing ? "Editar" : "Novo registro"}: {section.label}</CardTitle>
              <p className="text-sm text-muted-foreground">Preencha os dados para incluir no acervo.</p>
            </CardHeader>
            <CardContent>
              <form className="space-y-4" key={`${active}-${editing?.id ?? "new"}`} onSubmit={saveRecord}>
                {active === "caixas" && (
                  <>
                    <Label>Caixa<Input defaultValue={editing?.caixa ?? ""} name="caixa" /></Label>
                    <Label>Localidade<Input defaultValue={editing?.localidade ?? ""} name="localidade" /></Label>
                    <Label>Prateleira<Input defaultValue={editing?.prateleira ?? ""} name="prateleira" /></Label>
                  </>
                )}
                {active === "lotes" && (
                  <>
                    <LoteDepartmentFields
                      departments={(access?.departments ?? []).filter(
                        (item) => item.ativo && item.acoes.includes("criar"),
                      )}
                      editing={editing}
                    />
                    <Label>Nome do lote<Input defaultValue={editing?.nome_do_lote ?? ""} name="nome_do_lote" /></Label>
                    <Label>
                      Caixa
                      <Select defaultValue={editing?.caixa ?? ""} name="caixa">
                        <option value="">Sem caixa</option>
                        {caixas.map((caixa) => (
                          <option key={caixa.id} value={caixa.id}>{caixa.caixa || `Caixa ${caixa.id}`}</option>
                        ))}
                      </Select>
                    </Label>
                  </>
                )}
                {active === "guias-do-lote" && (
                  <>
                    <Label>
                      Numero da guia
                      <Input defaultValue={editing?.guia ?? ""} name="guia" required />
                    </Label>
                    <Label>
                      Lote
                      <Select defaultValue={editing?.lote ?? batchId} name="lote">
                        <option value="">Sem lote</option>
                        {lotes.map((lote) => <option key={lote.id} value={lote.id}>{lote.nome_do_lote || `Lote ${lote.id}`}</option>)}
                      </Select>
                    </Label>
                    <Label>
                      Status
                      <Select defaultValue={editing?.status ?? ""} name="status">
                        <option value="">Sem status</option>
                        {statuses.map((status) => <option key={status.id} value={status.id}>{status.name}</option>)}
                      </Select>
                    </Label>
                    <Label>Data da guia<Input defaultValue={editing?.data_guia ?? ""} name="data_guia" type="date" /></Label>
                    <Label>Empresa<Input defaultValue={editing?.empresa ?? ""} name="empresa" /></Label>
                    <Label>Linha<Input defaultValue={editing?.linha ?? ""} name="linha" /></Label>
                    <Label>Carro<Input defaultValue={editing?.carro ?? ""} name="carro" /></Label>
                    <Label>Placa<Input defaultValue={editing?.placa ?? ""} name="placa" /></Label>
                    <Label>Matricula motorista<Input defaultValue={editing?.matricula_motorista ?? ""} name="matricula_motorista" /></Label>
                    <Label>Nome do motorista<Input defaultValue={editing?.nome_motorista ?? ""} name="nome_motorista" /></Label>
                    <Button
                      disabled={saving || !editing?.guia}
                      onClick={async () => {
                        setFormError("");
                        try {
                          const result = await api(`oracle/guias/?guia=${encodeURIComponent(editing.guia)}`);
                          const row = result.results?.[0];
                          if (!row) {
                            setFormError("Guia nao encontrada no Oracle.");
                            return;
                          }
                          setEditing({
                            ...editing,
                            data_guia: row.data_guia ? String(row.data_guia).slice(0, 10) : editing.data_guia,
                            empresa: row.empresa || editing.empresa,
                            linha: row.linha || editing.linha,
                            carro: row.carro || editing.carro,
                            placa: row.placa || editing.placa,
                            matricula_motorista: row.matricula_motorista || editing.matricula_motorista,
                            nome_motorista: row.nome_motorista || editing.nome_motorista,
                          });
                        } catch (reason) {
                          setFormError(reason.message);
                        }
                      }}
                      type="button"
                      variant="outline"
                    >
                      Buscar no Oracle
                    </Button>
                  </>
                )}
                {(active === "guias" || (active === "guias-oracle" && editing)) && (
                  <>
                    <Label>Número da guia<Input defaultValue={editing?.guia ?? ""} name="guia" required /></Label>
                    <Label>Data da guia<Input defaultValue={editing?.data_guia ? String(editing.data_guia).slice(0, 10) : ""} name="data_guia" type="date" /></Label>
                    <Label>Empresa<Input defaultValue={editing?.empresa ?? ""} name="empresa" /></Label>
                    <Label>Linha<Input defaultValue={editing?.linha ?? ""} name="linha" /></Label>
                    <Label>Carro<Input defaultValue={editing?.carro ?? ""} name="carro" /></Label>
                    <Label>Placa<Input defaultValue={editing?.placa ?? ""} name="placa" /></Label>
                    <Label>Matrícula do motorista<Input defaultValue={editing?.matricula_motorista ?? ""} name="matricula_motorista" /></Label>
                    <Label>Nome do motorista<Input defaultValue={editing?.nome_motorista ?? ""} name="nome_motorista" /></Label>
                    <Label>
                      Caixa
                      <Select defaultValue={editing?.caixa ?? ""} name="caixa">
                        <option value="">Sem caixa</option>
                        {caixas.map((caixa) => (
                          <option key={caixa.id} value={caixa.id}>{caixa.caixa || `Caixa ${caixa.id}`}</option>
                        ))}
                      </Select>
                    </Label>
                  </>
                )}
                {active === "status" && (
                  <>
                    <Label>
                      Nome do status
                      <Input
                        defaultValue={editing?.name ?? ""}
                        disabled={Boolean(editing?.sistema)}
                        name="name"
                        readOnly={Boolean(editing?.sistema)}
                        required
                        title={editing?.sistema ? "Status do sistema: apenas a cor pode ser alterada" : undefined}
                      />
                    </Label>
                    {editing?.sistema ? (
                      <p className="text-xs text-muted-foreground">Status do sistema: o nome e fixo no fluxo de envio de lote.</p>
                    ) : null}
                    <StatusColorField defaultValue={editing?.highlight_color || "#64748b"} key={editing?.id ?? "new-status"} />
                  </>
                )}
                {active === "grupos" && (
                  <>
                    <Label>
                      Nome do grupo
                      <Input
                        defaultValue={editing?.name ?? ""}
                        disabled={Boolean(editing?.is_locked || editing?.name === "Administradores")}
                        name="name"
                        required
                      />
                    </Label>
                    <GroupPermissionMatrix
                      locked={Boolean(editing?.is_locked || editing?.name === "Administradores")}
                      onChange={setGroupMatrix}
                      value={groupMatrix}
                    />
                  </>
                )}
                {active === "usuarios" && (
                  <>
                    <Label>
                      Usuário
                      <Input defaultValue={editing?.username ?? ""} name="username" required />
                    </Label>
                    <Label>
                      Senha {editing && <span className="font-normal text-muted-foreground">(deixe em branco para manter)</span>}
                      <Input autoComplete="new-password" name="password" required={!editing} type="password" />
                    </Label>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <Label>
                        Nome
                        <Input defaultValue={editing?.first_name ?? ""} name="first_name" />
                      </Label>
                      <Label>
                        Sobrenome
                        <Input defaultValue={editing?.last_name ?? ""} name="last_name" />
                      </Label>
                    </div>
                    <fieldset className="space-y-2">
                      <legend className="text-sm font-medium text-foreground">Grupos de acesso</legend>
                      <p className="text-xs text-muted-foreground">
                        Marque apenas os grupos desejados. Ex.: so Administradores — desmarque os demais e salve.
                      </p>
                      <div className="max-h-40 space-y-2 overflow-y-auto rounded-xl border border-border p-3">
                        {groups.length === 0 ? (
                          <p className="text-sm text-muted-foreground">Nenhum grupo cadastrado.</p>
                        ) : (
                          groups.map((group) => {
                            const selected = (editing?.groups ?? []).map(String).includes(String(group.id));
                            return (
                              <label className="flex items-center gap-2 text-sm font-medium text-foreground" key={group.id}>
                                <input
                                  className="h-4 w-4 accent-primary-strong"
                                  defaultChecked={selected}
                                  name="groups"
                                  type="checkbox"
                                  value={group.id}
                                />
                                {group.name}
                              </label>
                            );
                          })
                        )}
                      </div>
                    </fieldset>
                    <label className="flex items-center gap-2 text-sm font-medium text-foreground">
                      <input className="h-4 w-4 accent-primary-strong" defaultChecked={editing?.is_active ?? true} name="is_active" type="checkbox" />
                      Conta ativa
                    </label>
                  </>
                )}
                {formError && <p className="rounded-xl border border-danger-border bg-danger-soft p-3 text-sm text-danger" role="alert">{formError}</p>}
                <div className="flex justify-end gap-2 pt-2">
                  <Button onClick={closeCreateDialog} type="button" variant="outline">Cancelar</Button>
                  <Button disabled={saving} type="submit">{saving ? "Salvando..." : editing ? "Salvar alteracoes" : "Salvar"}</Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState(null);
  const [checking, setChecking] = useState(true);
  const [theme, setTheme] = useState(() => {
    const savedTheme = window.localStorage.getItem("redged-theme");
    const initialTheme = savedTheme === "light" || savedTheme === "dark"
      ? savedTheme
      : window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.classList.toggle("dark", initialTheme === "dark");
    document.documentElement.style.colorScheme = initialTheme;
    return initialTheme;
  });

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.style.colorScheme = theme;
    window.localStorage.setItem("redged-theme", theme);
  }, [theme]);

  useEffect(() => {
    api("auth/me/")
      .then((result) => setUser(result.authenticated === false ? null : result))
      .catch(() => setUser(null))
      .finally(() => setChecking(false));
  }, []);

  async function logout() {
    try {
      const { csrfToken } = await api("auth/csrf/");
      await api("auth/logout/", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
      });
      setUser(null);
    } catch {
      setUser(null);
    }
  }

  function toggleTheme() {
    setTheme((current) => current === "dark" ? "light" : "dark");
  }

  if (checking) {
    return <main className="grid min-h-screen place-items-center text-sm text-muted-foreground">Carregando RedGED...</main>;
  }
  return user
    ? <Dashboard onLogout={logout} onToggleTheme={toggleTheme} theme={theme} user={user} />
    : <Login onLogin={setUser} onToggleTheme={toggleTheme} theme={theme} />;
}
