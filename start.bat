@echo off
setlocal
cd /d "%~dp0"

set PYTHON=py -3
%PYTHON% --version >nul 2>&1
if errorlevel 1 set PYTHON=python
%PYTHON% --version >nul 2>&1
if errorlevel 1 (
  echo Python 3 not found. Install it from https://python.org ^(check "Add
  echo Python to PATH" during setup^) and try again.
  exit /b 1
)
%PYTHON% -c "import sys; sys.exit(sys.version_info < (3, 11))"
if errorlevel 1 (
  echo Python 3.11 or newer is required. Install it from https://python.org and try again.
  exit /b 1
)

venv\Scripts\python.exe -c "" >nul 2>&1
if errorlevel 1 (
  echo Creating virtual environment...
  if exist venv rmdir /s /q venv
  %PYTHON% -m venv venv
  if errorlevel 1 (
    if exist venv rmdir /s /q venv
    echo Could not create the virtual environment.
    exit /b 1
  )
)

set STAMP=venv\.requirements-stamp
set NEEDINSTALL=0
if not exist "%STAMP%" set NEEDINSTALL=1
if exist "%STAMP%" (
  xcopy /d /y /l requirements.txt "%STAMP%" 2>nul | findstr /i "requirements.txt" >nul && set NEEDINSTALL=1
)

if "%NEEDINSTALL%"=="1" (
  echo Installing dependencies...
  venv\Scripts\python.exe -m pip install --quiet --upgrade pip
  venv\Scripts\python.exe -m pip install --quiet -r requirements.txt
  if errorlevel 1 exit /b 1
  echo.> "%STAMP%"
)

venv\Scripts\python.exe bot.py
