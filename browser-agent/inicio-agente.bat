@echo off
rem Arranque con Windows: baja la ultima version del agente y lo inicia.
rem Si no hay internet o la descarga falla, arranca la version que ya estaba.
set "DIR=%USERPROFILE%\.multiagent-browser"
timeout /t 20 >nul
powershell -NoProfile -WindowStyle Hidden -Command "try { iwr ('https://raw.githubusercontent.com/ernestosgalloni-hash/multiagent-compute/main/browser-agent/agent.py?t=' + (Get-Random)) -OutFile \"$env:USERPROFILE\.multiagent-browser\agent.new\" -TimeoutSec 60; if ((Get-Item \"$env:USERPROFILE\.multiagent-browser\agent.new\").Length -gt 10000) { Move-Item -Force \"$env:USERPROFILE\.multiagent-browser\agent.new\" \"$env:USERPROFILE\.multiagent-browser\agent.py\" } } catch {}"
start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%DIR%\agent.py" run
