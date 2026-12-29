@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
if not exist .env (
  copy .env.example .env >nul
  echo Впиши токен и свой id в файл .env, потом запусти этот файл ещё раз.
  notepad .env
  pause
  exit /b
)
.venv\Scripts\python -m shtab_bot
pause
