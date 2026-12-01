@echo off
REM Demo sin claves (WP-23): sin MEXC, sin Ollama, sin .env. Abre http://127.0.0.1:8000
REM La API_KEY temporal aparece en la ventana "Bot demo".
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%.venv\Scripts\python.exe" (
    echo [..] Creando entorno .venv
    python -m venv "%ROOT%.venv" || (echo [ERROR] Instala Python 3.12 & pause & exit /b 1)
)
"%ROOT%.venv\Scripts\python.exe" -m pip install -q -r "%ROOT%backend\requirements.txt"
if not exist "%ROOT%frontend\dist\index.html" (
    echo [..] Compilando la interfaz
    pushd "%ROOT%frontend" & (if not exist node_modules call npm ci) & call npm run build & popd
)
start "Bot demo" /D "%ROOT%backend" cmd /k "set DEMO_MODE=1&& "%ROOT%.venv\Scripts\python.exe" -m uvicorn app.main:create_app --factory --port 8000"
echo Esperando al backend...
:wait
timeout /t 1 /nobreak >nul
curl -s -m 2 http://127.0.0.1:8000/api/health >nul 2>&1 || goto wait
start "" http://127.0.0.1:8000
echo [ok] Demo en http://127.0.0.1:8000 - copia la API_KEY de la ventana "Bot demo".
pause
