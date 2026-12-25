@echo off
REM Rebuild the engine exe with the custom Lain chess knight icon and refresh
REM the copy on the Desktop. Zero numpy/PIL bundled in the exe.
setlocal
set PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe
if not exist "%PY%" set PY=python

"%PY%" -m PyInstaller --noconfirm --onefile --name EliLainChessEng ^
  --icon "assets\elilain.ico" ^
  --distpath dist --workpath build --specpath . ^
  --exclude-module numpy --exclude-module PIL --exclude-module matplotlib ^
  --exclude-module scipy --exclude-module pandas ^
  --add-data "weights\nnue_tiny.json;weights" ^
  --add-data "nnue\nnue.c;nnue" ^
  --add-data "assets\elilain.ico;assets" ^
  --add-data "coach\web_ui\index.html;coach\web_ui" ^
  --add-data "coach\web_ui\bg.jpg;coach\web_ui" ^
  --add-data "coach\web_ui\icon.png;coach\web_ui" ^
  launcher.py
if errorlevel 1 (
  echo Build failed.
  exit /b 1
)

set DESKTOP=%USERPROFILE%\Desktop
if exist "D:\Desktop" set DESKTOP=D:\Desktop
if not exist "%DESKTOP%" set DESKTOP=%USERPROFILE%\OneDrive\Desktop
copy /Y "dist\EliLainChessEng.exe" "%DESKTOP%\EliLainChessEng.exe" >nul
if errorlevel 1 (
  echo Could not overwrite "%DESKTOP%\EliLainChessEng.exe" -- close any running copy first.
  exit /b 1
)
echo Refreshed "%DESKTOP%\EliLainChessEng.exe"
