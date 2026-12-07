@echo off
echo Actualizando el agente de navegador de Multiagent Core...
taskkill /im pythonw.exe /f >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"name='chrome.exe'\" | Where-Object { $_.CommandLine -like '*multiagent-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 >nul
curl.exe -fsSL --max-time 60 -o "%USERPROFILE%\.multiagent-browser\agent.new" "https://raw.githubusercontent.com/ernestosgalloni-hash/multiagent-compute/main/browser-agent/agent.py?t=%RANDOM%" && move /y "%USERPROFILE%\.multiagent-browser\agent.new" "%USERPROFILE%\.multiagent-browser\agent.py"
start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%USERPROFILE%\.multiagent-browser\agent.py" run
echo Listo: el agente esta actualizado y corriendo.
timeout /t 4 >nul
