# Instala el agente de navegador de Multiagent Core en Windows y lo deja arrancando solo.
# Uso (PowerShell):  powershell -ExecutionPolicy Bypass -File install.ps1 -Code CODIGO
param([Parameter(Mandatory=$true)][string]$Code)
$ErrorActionPreference = "Stop"
$dir = Join-Path $env:USERPROFILE ".multiagent-browser"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Invoke-WebRequest "https://raw.githubusercontent.com/ernestosgalloni-hash/multiagent-compute/main/browser-agent/agent.py" -OutFile (Join-Path $dir "agent.py")
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  $env:Path = [Environment]::GetEnvironmentVariable("Path","User") + ";" + [Environment]::GetEnvironmentVariable("Path","Machine")
}
python -m pip install --user --quiet playwright
python -m playwright install chromium
python (Join-Path $dir "agent.py") pair $Code
$pyw = (Get-Command pythonw).Source
$startup = [Environment]::GetFolderPath("Startup")
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $startup "Multiagent browser agent.lnk"))
$link.TargetPath = $pyw
$link.Arguments = '"' + (Join-Path $dir "agent.py") + '" run'
$link.WorkingDirectory = $dir
$link.Save()
Write-Host "Listo. Ahora se abre Chrome: iniciá sesión en cada pestaña y cerrá la ventana."
python (Join-Path $dir "agent.py") login
Start-Process $pyw -ArgumentList ('"' + (Join-Path $dir "agent.py") + '" run') -WorkingDirectory $dir
Write-Host "El agente ya está corriendo y va a arrancar solo con Windows."
