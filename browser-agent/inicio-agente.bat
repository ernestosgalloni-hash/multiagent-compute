@echo off
rem Arranque con Windows: baja la ultima version del agente y lo inicia.
rem Si no hay internet o la descarga falla o tarda, arranca la version que ya estaba.
set "DIR=%USERPROFILE%\.multiagent-browser"
timeout /t 20 >nul
del "%DIR%\agent.new" >nul 2>&1
curl.exe -fsSL --max-time 60 -o "%DIR%\agent.new" "https://raw.githubusercontent.com/ernestosgalloni-hash/multiagent-compute/main/browser-agent/agent.py?t=%RANDOM%%RANDOM%"
if exist "%DIR%\agent.new" (
  for %%A in ("%DIR%\agent.new") do if %%~zA GTR 10000 move /y "%DIR%\agent.new" "%DIR%\agent.py" >nul
)
start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%DIR%\agent.py" run
