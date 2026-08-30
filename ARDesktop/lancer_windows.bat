@echo off
setlocal EnableExtensions DisableDelayedExpansion

cd /d "%~dp0"

set "LOG_FILE=%~dp0launcher_windows.log"
echo ===== Lancement %date% %time% ===== > "%LOG_FILE%"

echo.
echo Classificateur Rallye - Lanceur Windows
echo Le journal sera ecrit dans: %LOG_FILE%
echo.

if not exist "src\app_ctk.py" (
  echo ERREUR: src\app_ctk.py introuvable
  echo ERREUR: src\app_ctk.py introuvable>> "%LOG_FILE%"
  pause
  exit /b 1
)

if not exist "src\requirements.txt" (
  echo ERREUR: src\requirements.txt introuvable
  echo ERREUR: src\requirements.txt introuvable>> "%LOG_FILE%"
  pause
  exit /b 1
)

echo [1/4] Verification de l'environnement Python...
set "PY_CMD="
set "PYTHON_PATH="
set "HAS_WINDOWS_ALIAS=0"

where py >> "%LOG_FILE%" 2>&1
if not errorlevel 1 (
  py -3.11 -c "import sys" >> "%LOG_FILE%" 2>&1
  if not errorlevel 1 set "PY_CMD=py -3.11"
)

if "%PY_CMD%"=="" (
  for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | find /I "\WindowsApps\python.exe" >nul
    if errorlevel 1 (
      if not defined PYTHON_PATH set "PYTHON_PATH=%%P"
    ) else (
      set "HAS_WINDOWS_ALIAS=1"
    )
  )
)

:python_found
if "%PY_CMD%"=="" (
  if "%PYTHON_PATH%"=="" (
    echo Python 3.11 introuvable. Tentative d'installation automatique...
    echo INFO: Installation automatique Python 3.11...>> "%LOG_FILE%"

    where winget >> "%LOG_FILE%" 2>&1
    if not errorlevel 1 (
      echo - Tentative via winget...
      winget install -e --id Python.Python.3.11 --accept-source-agreements --accept-package-agreements --silent >> "%LOG_FILE%" 2>&1
    ) else (
      echo - winget indisponible, tentative via installateur python.org...
      set "PY_INSTALLER=%TEMP%\python-3.11.9-amd64.exe"
      powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' -OutFile $env:TEMP\\python-3.11.9-amd64.exe" >> "%LOG_FILE%" 2>&1
      if not errorlevel 1 (
        start /wait "" "%PY_INSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=1 >> "%LOG_FILE%" 2>&1
      )
    )

    set "PY_CMD="
    set "PYTHON_PATH="
    set "HAS_WINDOWS_ALIAS=0"

    where py >> "%LOG_FILE%" 2>&1
    if not errorlevel 1 (
      py -3.11 -c "import sys" >> "%LOG_FILE%" 2>&1
      if not errorlevel 1 set "PY_CMD=py -3.11"
    )

    if "%PY_CMD%"=="" (
      for /f "delims=" %%P in ('where python 2^>nul') do (
        echo %%P | find /I "\WindowsApps\python.exe" >nul
        if errorlevel 1 (
          if not defined PYTHON_PATH set "PYTHON_PATH=%%P"
        ) else (
          set "HAS_WINDOWS_ALIAS=1"
        )
      )
    )

    if "%PY_CMD%"=="" if "%PYTHON_PATH%"=="" (
      echo ERREUR: Python 3.11 reste introuvable apres tentative d'installation.
      echo Installe Python 3.11 depuis python.org puis relance ce script.
      echo ERREUR: Aucun Python utilisable trouve apres auto-install>> "%LOG_FILE%"
      pause
      exit /b 1
    )
  )

  if not "%PYTHON_PATH%"=="" (
    "%PYTHON_PATH%" -c "import sys; raise SystemExit(0 if sys.version_info[:2]==(3, 11) else 1)" >> "%LOG_FILE%" 2>&1
    if errorlevel 1 (
      echo ERREUR: Python detecte mais pas en version 3.11.
      echo Installe Python 3.11 puis relance ce script.
      echo ERREUR: Python detecte hors version 3.11 (%PYTHON_PATH%)>> "%LOG_FILE%"
      pause
      exit /b 1
    )

    set "PY_CMD="%PYTHON_PATH%""
  )

  if "%PY_CMD%"=="" if "%HAS_WINDOWS_ALIAS%"=="1" (
    echo ERREUR: Seul l'alias Microsoft Store est detecte.
    echo Desactive l'alias "python.exe" dans:
    echo Parametres Windows ^> Applications ^> Alias d'execution d'application.
    echo ERREUR: Alias WindowsApps detecte sans Python reel>> "%LOG_FILE%"
    pause
    exit /b 1
  )
)

if not exist ".venv\Scripts\python.exe" (
  echo Creation de .venv (Python 3.11)...
  %PY_CMD% -m venv .venv >> "%LOG_FILE%" 2>&1
  if errorlevel 1 (
    echo ERREUR: Creation du venv impossible en Python 3.11.
    echo ERREUR: Creation du venv en 3.11 impossible>> "%LOG_FILE%"
    pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info[:2]==(3, 11) else 1)" >> "%LOG_FILE%" 2>&1
if errorlevel 1 (
  echo ERREUR: Le venv n'est pas en Python 3.11.
  echo Supprime le dossier .venv puis relance ce script.
  echo ERREUR: Mauvaise version Python dans .venv>> "%LOG_FILE%"
  pause
  exit /b 1
)

echo [2/4] Activation du venv...
call .venv\Scripts\activate.bat
if errorlevel 1 (
  echo ERREUR: Activation du venv impossible.
  echo ERREUR: Activation du venv impossible>> "%LOG_FILE%"
  pause
  exit /b 1
)

echo [3/4] Installation des dependances...
python -m pip install --upgrade pip >> "%LOG_FILE%" 2>&1
if errorlevel 1 goto :fail

python -m pip install -r src\requirements.txt >> "%LOG_FILE%" 2>&1
if errorlevel 1 goto :fail

echo [4/4] Lancement de l'application...
python src\app_ctk.py >> "%LOG_FILE%" 2>&1
if errorlevel 1 goto :fail

pause
exit /b 0

:fail
echo.
echo ERREUR pendant le lancement. Consulte le journal:
echo %LOG_FILE%
echo.
type "%LOG_FILE%"
echo.
pause
exit /b 1
