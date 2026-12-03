# Instala el agente de navegador de Multiagent Core en Windows y lo deja arrancando solo.
# Uso (PowerShell):  powershell -ExecutionPolicy Bypass -File install.ps1 -Code CODIGO
param([Parameter(Mandatory=$true)][string]$Code)
$ErrorActionPreference = "Stop"
$dir = Join-Path $env:USERPROFILE ".multiagent-browser"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$agent = Join-Path $dir "agent.py"

# Vincula la PC primero (el código vence a los 10 minutos y la instalación tarda).
$config = Join-Path $dir "config.json"
if (-not (Test-Path $config)) {
  $pair = Invoke-RestMethod -Method Post -ContentType "application/json" `
    -Uri "https://multiagent-core-mcp.ernesto-s-galloni.workers.dev/browser/pair" `
    -Body (@{ code = $Code; name = $env:COMPUTERNAME } | ConvertTo-Json)
  Set-Content -Path $config -Value (@{ token = $pair.token } | ConvertTo-Json) -Encoding ascii
  Write-Host "PC vinculada."
}
Invoke-WebRequest "https://raw.githubusercontent.com/ernestosgalloni-hash/multiagent-compute/main/browser-agent/agent.py" -OutFile $agent

function Find-Python {
  # Ignora el acceso directo falso de la Microsoft Store: busca un python.exe real.
  $candidates = @(
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"),
    "C:\Program Files\Python312\python.exe",
    "C:\Program Files\Python313\python.exe"
  )
  foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
  $py = Get-Command py -ErrorAction SilentlyContinue
  if ($py) { $p = & py -3 -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() } }
  return $null
}

$python = Find-Python
if (-not $python) {
  Write-Host "Instalando Python (unos minutos)..."
  winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements --silent
  $python = Find-Python
  if (-not $python) { throw "No se pudo instalar Python. Instalalo desde python.org y volvé a correr este comando." }
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"

function Run($exe, [string[]]$arguments) {
  & $exe @arguments
  if ($LASTEXITCODE -ne 0) { throw ("Falló: " + $exe + " " + ($arguments -join " ")) }
}

Write-Host "Instalando Playwright..."
Run $python @("-m", "pip", "install", "--user", "--quiet", "--upgrade", "playwright")
Run $python @("-m", "playwright", "install", "chromium")

$startup = [Environment]::GetFolderPath("Startup")
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $startup "Multiagent browser agent.lnk"))
$link.TargetPath = $pythonw
$link.Arguments = '"' + $agent + '" run'
$link.WorkingDirectory = $dir
$link.Save()

Write-Host "Listo. Ahora se abre Chrome: iniciá sesión en cada pestaña y cerrá la ventana."
& $python $agent login
Start-Process $pythonw -ArgumentList ('"' + $agent + '" run') -WorkingDirectory $dir
Write-Host "El agente ya está corriendo y va a arrancar solo con Windows."
