@echo off
REM Rebuild the engine exe from the current checkout and refresh the copy
REM on the Desktop. No re-download needed: update the repo (git pull) or
REM edit files, then run this script again.
setlocal
set PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe
if not exist "%PY%" set PY=python

"%PY%" -m PyInstaller --noconfirm --onefile --name EliLainChessEng ^
  --distpath dist --workpath build --specpath . ^
  --add-data "weights\nnue_tiny.json;weights" ^
  --add-data "nnue\nnue.c;nnue" ^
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
