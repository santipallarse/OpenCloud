@echo off
REM Lanza Optimizador PC en modo desarrollo.
REM El entorno virtual esta fuera de OneDrive para que no se sincronicen miles de archivos.
set VENV=%USERPROFILE%\.venvs\optimizadorpc
if not exist "%VENV%\Scripts\python.exe" (
    echo Creando entorno virtual en %VENV% ...
    python -m venv "%VENV%" || goto :error
    "%VENV%\Scripts\python.exe" -m pip install --no-cache-dir -r "%~dp0requirements.txt" || goto :error
)
cd /d "%~dp0"
start "" "%VENV%\Scripts\pythonw.exe" main.py %*
exit /b 0
:error
echo No se pudo preparar el entorno. Comprueba que Python 3.12 esta instalado.
pause
exit /b 1
