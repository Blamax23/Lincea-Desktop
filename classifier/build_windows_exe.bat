@echo off
setlocal EnableExtensions DisableDelayedExpansion

cd /d "%~dp0"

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

echo [1/6] Creation du venv de build...
if not exist ".venv_build_exe\Scripts\python.exe" (
  py -3.11 -m venv .venv_build_exe
  if errorlevel 1 (
    echo ERREUR: Python 3.11 est requis pour construire l'exe.
    pause
    exit /b 1
  )
)

echo [2/6] Activation du venv de build...
call .venv_build_exe\Scripts\activate.bat
if errorlevel 1 (
  echo ERREUR: activation du venv impossible.
  pause
  exit /b 1
)

echo [3/6] Installation des dependances de build...
python -m pip install --upgrade pip wheel
if errorlevel 1 goto :fail
python -m pip install -r src\requirements.txt pyinstaller pyinstaller-hooks-contrib
if errorlevel 1 goto :fail

echo [4/7] Telechargement de ffmpeg (a embarquer dans l'exe)...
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

echo [5/7] Nettoyage ancien build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo [6/8] Build de l'exe (peut prendre du temps)...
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
if errorlevel 1 goto :fail

echo [7/8] Creation du zip de distribution (utile pour un envoi manuel a l'ancienne)...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\RallyeClassifier\*' -DestinationPath 'dist\RallyeClassifier_windows.zip' -Force"
if errorlevel 1 goto :fail

echo [8/8] Creation de l'installateur (RallyeClassifierSetup.exe)...
where ISCC >nul 2>&1
if errorlevel 1 (
  echo ATTENTION: Inno Setup ^(ISCC.exe^) introuvable dans le PATH.
  echo Installe-le depuis https://jrsoftware.org/isdl.php puis relance ce script,
  echo ou compile manuellement installer.iss depuis l'app Inno Setup.
  echo Le zip reste disponible : dist\RallyeClassifier_windows.zip
  goto :done
)
ISCC installer.iss
if errorlevel 1 goto :fail

:done
echo.
echo SUCCES: Build termine.
echo Dossier: dist\RallyeClassifier
echo Zip (ancien mode, sans installeur) : dist\RallyeClassifier_windows.zip
echo Installateur (a envoyer au client) : dist\RallyeClassifierSetup.exe
pause
exit /b 0

:fail
echo.
echo ERREUR pendant le build.
pause
exit /b 1
