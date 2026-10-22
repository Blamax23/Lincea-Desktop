@echo off
setlocal EnableExtensions DisableDelayedExpansion

rem Build Windows de Lincea Desktop : exe (PyInstaller) + installateur (Inno Setup).
rem Meme principe que classifier\build_windows_exe.bat (RallyeClassifier).
rem
rem   build_windows.bat            edition vendue (connexion + licence)
rem   build_windows.bat free       edition libre (sans connexion)
rem
rem Resultat : dist\LinceaSetup.exe (ou dist\LinceaSetup_libre.exe)

cd /d "%~dp0"

set EDITION=%1
if "%EDITION%"=="" set EDITION=licensed
if /I not "%EDITION%"=="licensed" if /I not "%EDITION%"=="free" (
  echo ERREUR: edition invalide "%EDITION%" ^(attendu: licensed ou free^)
  echo Usage: build_windows.bat [licensed^|free]
  pause
  exit /b 1
)

if not exist "..\classifier\src\requirements.txt" (
  echo ERREUR: ..\classifier\src introuvable : lance ce script depuis le depot complet.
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

echo [1/10] Creation du venv de build...
if not exist ".venv_build_exe\Scripts\python.exe" (
  py -3.11 -m venv .venv_build_exe
  if errorlevel 1 (
    echo ERREUR: Python 3.11 est requis pour construire l'exe.
    pause
    exit /b 1
  )
)
call .venv_build_exe\Scripts\activate.bat
if errorlevel 1 goto :fail

echo [2/10] Installation des dependances de build...
python -m pip install --upgrade pip wheel
if errorlevel 1 goto :fail
python -m pip install -r requirements.txt pyinstaller pyinstaller-hooks-contrib
if errorlevel 1 goto :fail

echo [3/10] ffmpeg (a embarquer)...
if not exist "bin" mkdir "bin"
if not exist "bin\ffmpeg.exe" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile $env:TEMP\ffmpeg_dl.zip"
  if errorlevel 1 (
    echo ERREUR: telechargement de ffmpeg impossible. Verifie ta connexion.
    goto :fail
  )
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path $env:TEMP\ffmpeg_dl.zip -DestinationPath $env:TEMP\ffmpeg_dl -Force"
  for /r "%TEMP%\ffmpeg_dl" %%F in (ffmpeg.exe) do copy /y "%%F" "bin\ffmpeg.exe" >nul
  for /r "%TEMP%\ffmpeg_dl" %%F in (ffprobe.exe) do copy /y "%%F" "bin\ffprobe.exe" >nul
)
if not exist "bin\ffprobe.exe" (
  echo ERREUR: ffmpeg.exe / ffprobe.exe introuvables apres telechargement.
  goto :fail
)

echo [4/10] Installateur Microsoft Edge WebView2 (moteur de la fenetre)...
if not exist "bin\MicrosoftEdgeWebview2Setup.exe" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile bin\MicrosoftEdgeWebview2Setup.exe"
  if errorlevel 1 goto :fail
)

echo [5/10] Nettoyage ancien build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

rem Edition figee dans lincea_desktop\edition.py le temps du build, puis restauree
rem (voir :restore_edition). classifier\ n'est jamais modifie.
copy /y lincea_desktop\edition.py lincea_desktop\edition.py.bak >nul
set OUTPUT_NAME=LinceaSetup
if /I "%EDITION%"=="free" (
  echo [6/10] Edition LIBRE ^(sans connexion^)
  > lincea_desktop\edition.py echo LICENSE_REQUIRED = False
  set OUTPUT_NAME=LinceaSetup_libre
) else (
  echo [6/10] Edition vendue ^(connexion + licence^)
  > lincea_desktop\edition.py echo LICENSE_REQUIRED = True
)

echo [7/10] Tests...
python -m pytest tests -q
if errorlevel 1 goto :cleanup_fail

echo [8/10] Build de l'exe (peut prendre du temps)...
pyinstaller --noconfirm --clean Lincea.spec
if errorlevel 1 goto :cleanup_fail

echo [9/10] Verification de l'exe compile (--autotest)...
if exist autotest.json del autotest.json
start "" /wait "dist\Lincea\Lincea.exe" --autotest "%CD%\autotest.json"
if errorlevel 1 (
  echo ERREUR: l'exe compile ne charge pas tout. Detail : autotest.json
  type autotest.json
  goto :cleanup_fail
)

echo [10/10] Installateur (%OUTPUT_NAME%.exe)...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Lincea\*' -DestinationPath 'dist\Lincea_windows.zip' -Force"
where ISCC >nul 2>&1
if errorlevel 1 (
  echo ATTENTION: Inno Setup ^(ISCC.exe^) introuvable dans le PATH.
  echo Installe-le depuis https://jrsoftware.org/isdl.php puis relance ce script,
  echo ou compile installer.iss depuis l'app Inno Setup ^(/DOutputName=%OUTPUT_NAME%^).
  echo Le zip reste disponible : dist\Lincea_windows.zip
  goto :cleanup_done
)
ISCC /DOutputName=%OUTPUT_NAME% installer.iss
if errorlevel 1 goto :cleanup_fail

:cleanup_done
call :restore_edition
echo.
echo SUCCES: Build termine ^(edition: %EDITION%^).
echo Installateur (a envoyer) : dist\%OUTPUT_NAME%.exe
echo Zip (sans installateur)  : dist\Lincea_windows.zip
pause
exit /b 0

:cleanup_fail
call :restore_edition
goto :fail

:restore_edition
if exist lincea_desktop\edition.py.bak move /y lincea_desktop\edition.py.bak lincea_desktop\edition.py >nul
exit /b 0

:fail
echo.
echo ERREUR pendant le build.
pause
exit /b 1
