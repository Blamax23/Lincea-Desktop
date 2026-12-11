@echo off
setlocal EnableExtensions DisableDelayedExpansion

cd /d "%~dp0"

rem ── Edition : "licensed" (par defaut) ou "free" (sans connexion/licence,
rem    pour un usage de confiance type ami/beta) ─────────────────────────
set EDITION=%1
if "%EDITION%"=="" set EDITION=licensed
if /I not "%EDITION%"=="licensed" if /I not "%EDITION%"=="free" (
  echo ERREUR: edition invalide "%EDITION%" ^(attendu: licensed ou free^)
  echo Usage: build_windows_exe.bat [licensed^|free]
  pause
  exit /b 1
)

if not exist "src\app_ctk.py" (
  echo ERREUR: src\app_ctk.py introuvable
  pause
  exit /b 1
)

if not exist "src\requirements.txt" (
  echo ERREUR: src\requirements.txt introuvable
  pause
  exit /b 1
)

where py >nul 2>&1
if errorlevel 1 (
  echo ERREUR: le lanceur Python 'py' est introuvable.
  echo Installe Python 3.11 puis relance ce script.
  pause
  exit /b 1
)

echo [1/9] Creation du venv de build...
if not exist ".venv_build_exe\Scripts\python.exe" (
  py -3.11 -m venv .venv_build_exe
  if errorlevel 1 (
    echo ERREUR: Python 3.11 est requis pour construire l'exe.
    pause
    exit /b 1
  )
)

echo [2/9] Activation du venv de build...
call .venv_build_exe\Scripts\activate.bat
if errorlevel 1 (
  echo ERREUR: activation du venv impossible.
  pause
  exit /b 1
)

echo [3/9] Installation des dependances de build...
python -m pip install --upgrade pip wheel
if errorlevel 1 goto :fail
python -m pip install -r src\requirements.txt pyinstaller pyinstaller-hooks-contrib
if errorlevel 1 goto :fail

echo [4/9] Telechargement de ffmpeg (a embarquer dans l'exe)...
if not exist "src\bin\ffmpeg.exe" (
  if not exist "src\bin" mkdir "src\bin"
  echo - Telechargement depuis gyan.dev...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile $env:TEMP\ffmpeg_dl.zip"
  if errorlevel 1 (
    echo ERREUR: telechargement de ffmpeg impossible. Verifie ta connexion.
    goto :fail
  )
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path $env:TEMP\ffmpeg_dl.zip -DestinationPath $env:TEMP\ffmpeg_dl -Force"
  for /r "%TEMP%\ffmpeg_dl" %%F in (ffmpeg.exe) do copy /y "%%F" "src\bin\ffmpeg.exe" >nul
  for /r "%TEMP%\ffmpeg_dl" %%F in (ffprobe.exe) do copy /y "%%F" "src\bin\ffprobe.exe" >nul
)
if not exist "src\bin\ffmpeg.exe" (
  echo ERREUR: ffmpeg.exe introuvable apres telechargement.
  goto :fail
)
echo - ffmpeg pret dans src\bin

echo [5/9] Nettoyage ancien build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

rem ── Bascule LICENSE_REQUIRED selon l'edition demandee. TOUJOURS restaure
rem    a True en sortie (voir :cleanup) - le depot reste commite avec
rem    LICENSE_REQUIRED = True quoi qu'il arrive pendant le build. ───────
set OUTPUT_NAME=RallyeClassifierSetup
if /I "%EDITION%"=="free" (
  echo [6/9] Edition LIBRE : desactivation de la licence dans src\edition.py...
  powershell -NoProfile -Command "(Get-Content src\edition.py) -replace 'LICENSE_REQUIRED = True', 'LICENSE_REQUIRED = False' | Set-Content src\edition.py"
  if errorlevel 1 goto :fail
  set OUTPUT_NAME=RallyeClassifierSetup_libre
) else (
  echo [6/9] Edition LICENCE ^(par defaut^) : src\edition.py inchange.
)

echo [7/9] Build de l'exe (peut prendre du temps)...
pyinstaller ^
  --noconfirm ^
  --clean ^
  --name RallyeClassifier ^
  --onedir ^
  --windowed ^
  --paths src ^
  --add-data "src\models;models" ^
  --add-data "src\assets;assets" ^
  --add-binary "src\bin\ffmpeg.exe;bin" ^
  --add-binary "src\bin\ffprobe.exe;bin" ^
  --collect-all customtkinter ^
  --collect-all ultralytics ^
  --collect-all paddleocr ^
  --collect-all paddlex ^
  --collect-all paddle ^
  --collect-all onnxruntime ^
  --copy-metadata onnxruntime ^
  --hidden-import sort_workers ^
  --collect-all torch ^
  --collect-all torchvision ^
  --hidden-import PIL._tkinter_finder ^
  --copy-metadata paddlex ^
  --copy-metadata paddleocr ^
  --copy-metadata paddlepaddle ^
  --copy-metadata beautifulsoup4 ^
  --copy-metadata einops ^
  --copy-metadata ftfy ^
  --copy-metadata imagesize ^
  --copy-metadata Jinja2 ^
  --copy-metadata latex2mathml ^
  --copy-metadata lxml ^
  --copy-metadata opencv-contrib-python ^
  --copy-metadata openpyxl ^
  --copy-metadata premailer ^
  --copy-metadata pyclipper ^
  --copy-metadata pypdfium2 ^
  --copy-metadata python-bidi ^
  --copy-metadata regex ^
  --copy-metadata safetensors ^
  --copy-metadata scikit-learn ^
  --copy-metadata scipy ^
  --copy-metadata sentencepiece ^
  --copy-metadata shapely ^
  --copy-metadata tiktoken ^
  --copy-metadata tokenizers ^
  src\app_ctk.py
if errorlevel 1 goto :cleanup_fail

echo [8/9] Creation du zip de distribution (utile pour un envoi manuel a l'ancienne)...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\RallyeClassifier\*' -DestinationPath 'dist\RallyeClassifier_windows.zip' -Force"
if errorlevel 1 goto :cleanup_fail

echo [9/9] Creation de l'installateur (%OUTPUT_NAME%.exe)...
where ISCC >nul 2>&1
if errorlevel 1 (
  echo ATTENTION: Inno Setup ^(ISCC.exe^) introuvable dans le PATH.
  echo Installe-le depuis https://jrsoftware.org/isdl.php puis relance ce script,
  echo ou compile manuellement installer.iss depuis l'app Inno Setup
  echo ^(/DOutputName=%OUTPUT_NAME%^).
  echo Le zip reste disponible : dist\RallyeClassifier_windows.zip
  goto :cleanup_done
)
ISCC /DOutputName=%OUTPUT_NAME% installer.iss
if errorlevel 1 goto :cleanup_fail

:cleanup_done
call :restore_edition
echo.
echo SUCCES: Build termine ^(edition: %EDITION%^).
echo Dossier: dist\RallyeClassifier
echo Zip (ancien mode, sans installeur) : dist\RallyeClassifier_windows.zip
echo Installateur (a envoyer) : dist\%OUTPUT_NAME%.exe
pause
exit /b 0

:cleanup_fail
call :restore_edition
goto :fail

:restore_edition
if /I "%EDITION%"=="free" (
  powershell -NoProfile -Command "(Get-Content src\edition.py) -replace 'LICENSE_REQUIRED = False', 'LICENSE_REQUIRED = True' | Set-Content src\edition.py"
)
exit /b 0

:fail
echo.
echo ERREUR pendant le build.
pause
exit /b 1
