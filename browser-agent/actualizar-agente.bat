@echo off
echo Actualizando el agente de navegador de Multiagent Core...
taskkill /im pythonw.exe /f >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"name='chrome.exe'\" | Where-Object { $_.CommandLine -like '*multiagent-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 >nul
powershell -NoProfile -Command "iwr (\"https://raw.githubusercontent.com/ernestosgalloni-hash/multiagent-compute/main/browser-agent/agent.py?t=\" + (Get-Random)) -OutFile \"$env:USERPROFILE\.multiagent-browser\agent.py\""
start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%USERPROFILE%\.multiagent-browser\agent.py" run
echo Listo: el agente esta actualizado y corriendo.
timeout /t 4 >nul
