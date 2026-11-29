@echo off
REM ==========================================================================
REM  Start the paper-trading bot: Ollama + backend + frontend, then open the UI.
REM  The bot always starts PAUSED. Review events in the UI, then press Iniciar.
REM  To stop: close the three windows (or Ctrl+C in each).
REM ==========================================================================
setlocal
set "ROOT=%~dp0"
set "OLLAMA_EXE=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
REM The default CUDA 13 backend crashes on this GPU; CUDA 12 works.
set "OLLAMA_LLM_LIBRARY=cuda_v12"

echo.
echo === Bot de trading (paper) ===
echo.

REM ---- 1. Ollama ----------------------------------------------------------
curl -s -m 3 http://127.0.0.1:11434/api/version >nul 2>&1
if %errorlevel%==0 (
    echo [ok] Ollama ya esta corriendo.
) else (
    if not exist "%OLLAMA_EXE%" (
        echo [ERROR] No se encontro Ollama en "%OLLAMA_EXE%".
        pause
        exit /b 1
    )
    echo [..] Iniciando Ollama...
    start "Ollama" cmd /k ""%OLLAMA_EXE%" serve"
)

REM ---- 2. Backend ---------------------------------------------------------
curl -s -m 3 http://127.0.0.1:8000/api/health >nul 2>&1
if %errorlevel%==0 (
    echo [ok] Backend ya esta corriendo.
) else (
    if not exist "%ROOT%.venv\Scripts\python.exe" (
        echo [ERROR] Falta el entorno .venv en "%ROOT%".
        pause
        exit /b 1
    )
    echo [..] Iniciando backend en el puerto 8000...
    start "Bot backend" /D "%ROOT%backend" cmd /k ""%ROOT%.venv\Scripts\python.exe" -m uvicorn app.main:create_app --factory --port 8000"
)

REM ---- 3. Frontend --------------------------------------------------------
curl -s -m 3 http://localhost:5173 >nul 2>&1
if %errorlevel%==0 (
    echo [ok] Interfaz ya esta corriendo.
) else (
    echo [..] Iniciando interfaz en el puerto 5173...
    start "Bot interfaz" /D "%ROOT%frontend" cmd /k "npm run dev"
)

REM ---- 4. Wait for both servers, then open the browser ---------------------
echo.
echo Esperando a que el backend y la interfaz respondan (puede tardar ~1 min)...
set /a TRIES=0
:wait
set /a TRIES+=1
if %TRIES% gtr 120 (
    echo [ERROR] No respondieron en 2 minutos. Revisa las ventanas "Bot backend" y "Bot interfaz".
    pause
    exit /b 1
)
curl -s -m 2 http://127.0.0.1:8000/api/health >nul 2>&1 || (timeout /t 1 /nobreak >nul & goto wait)
curl -s -m 2 http://localhost:5173 >nul 2>&1 || (timeout /t 1 /nobreak >nul & goto wait)

echo [ok] Todo listo. Abriendo http://localhost:5173
start "" http://localhost:5173
echo.
echo  - Entra con la API_KEY que esta en el archivo .env
echo  - El bot arranca EN PAUSA: revisa los eventos y luego pulsa "Iniciar".
echo  - Para apagarlo, cierra las ventanas "Ollama", "Bot backend" y "Bot interfaz".
echo.
pause
