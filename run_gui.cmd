@echo off
rem task_manage GUI 启动器：优先用 manager.json 里声明的 python
setlocal
cd /d "%~dp0"
set "PY=E:\conda\envs\sdenv\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -X utf8 "%~dp0task_manage_gui.py" %*
if errorlevel 1 pause
