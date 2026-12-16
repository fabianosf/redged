<#
.SYNOPSIS
  Instala o RedGED Scan Agent no PC do operador (Windows).

.DESCRIPTION
  - Copia o agente e o codigo de scanners para %LOCALAPPDATA%\RedGEDAgent
  - Cria venv e instala dependencias
  - Grava agent.env com as origens permitidas do RedGED
  - Registra uma Tarefa Agendada (ao logon do usuario) e inicia o agente

  Requisitos: Python 3.10+ no PATH. Para scanners USB (TWAIN/WIA) instale tambem o
  NAPS2 (https://www.naps2.com/) - o agente usa NAPS2.Console.exe.

.EXAMPLE
  .\install-windows.ps1 -Origins "https://redged.suaempresa.com.br"
#>
param(
    [string]$Origins = "http://localhost:5173",
    [int]$Port = 8765,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "RedGEDAgent"),
    [string]$TaskName = "RedGEDScanAgent",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*redged_scan_agent.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Write-Host "Agente removido (arquivos em $InstallDir foram mantidos)."
    return
}

$python = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $python) { throw "Python 3.10+ nao encontrado no PATH." }

$backendSrc = Join-Path $here "..\backend\core\scanner_backends"
if (-not (Test-Path (Join-Path $backendSrc "registry.py"))) {
    $backendSrc = Join-Path $here "vendor\core\scanner_backends"
}
if (-not (Test-Path (Join-Path $backendSrc "registry.py"))) {
    throw "Codigo dos scanners nao encontrado (esperado em ..\backend\core\scanner_backends ou vendor\)."
}

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item (Join-Path $here "redged_scan_agent.py") $InstallDir -Force
Copy-Item (Join-Path $here "backends_shim.py") $InstallDir -Force
if (Test-Path (Join-Path $here "printing.py")) {
    Copy-Item (Join-Path $here "printing.py") $InstallDir -Force
}
Copy-Item (Join-Path $here "requirements.txt") $InstallDir -Force

$vendorCore = Join-Path $InstallDir "vendor\core"
New-Item -ItemType Directory -Force -Path $vendorCore | Out-Null
if (Test-Path (Join-Path $vendorCore "scanner_backends")) {
    Remove-Item (Join-Path $vendorCore "scanner_backends") -Recurse -Force
}
Copy-Item $backendSrc (Join-Path $vendorCore "scanner_backends") -Recurse -Force
Get-ChildItem (Join-Path $vendorCore "scanner_backends") -Recurse -Directory -Filter "__pycache__" |
    Remove-Item -Recurse -Force

$venv = Join-Path $InstallDir ".venv"
if (-not (Test-Path $venv)) { & python -m venv $venv }
$venvPython = Join-Path $venv "Scripts\python.exe"
$venvPythonw = Join-Path $venv "Scripts\pythonw.exe"
& $venvPython -m pip install --quiet --upgrade pip
& $venvPython -m pip install --quiet -r (Join-Path $InstallDir "requirements.txt")

$configDir = Join-Path $env:USERPROFILE ".redged-agent"
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
function Merge-Origins([string]$Existing, [string]$New) {
    $set = @{}
    foreach ($part in @($Existing, $New)) {
        foreach ($item in ($part -split ",")) {
            $value = $item.Trim().TrimEnd("/")
            if ($value) { $set[$value] = $true }
        }
    }
    return ($set.Keys -join ",")
}

$envFile = Join-Path $configDir "agent.env"
$mergedOrigins = $Origins
if (Test-Path $envFile) {
    $current = Get-Content $envFile -Raw
    if ($current -match "(?m)^AGENT_ALLOWED_ORIGINS=(.+)$") {
        $mergedOrigins = Merge-Origins $Matches[1] $Origins
    }
}
@(
    "# Configuracao do RedGED Scan Agent",
    "AGENT_ALLOWED_ORIGINS=$mergedOrigins",
    "AGENT_PORT=$Port",
    "# IPs de multifuncionais na rede da estacao (opcional): REDGED_ESCL_NETWORK_HOSTS=192.168.0.50",
    "# REDGED_NAPS2_CONSOLE=C:\Program Files\NAPS2\NAPS2.Console.exe"
) | Set-Content -Path $envFile -Encoding UTF8
Write-Host "Origens permitidas: $mergedOrigins"

$script = Join-Path $InstallDir "redged_scan_agent.py"
$action = New-ScheduledTaskAction -Execute $venvPythonw -Argument "`"$script`"" -WorkingDirectory $InstallDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "RedGED Scan Agent (127.0.0.1:$Port)" -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Start-Sleep -Seconds 2
$token = & $venvPython $script --show-token
Write-Host ""
Write-Host "Agente instalado e iniciado em http://127.0.0.1:$Port"
Write-Host "Token de pareamento (cole em RedGED > Digitalizacao > Agente local):"
Write-Host "  $token"
