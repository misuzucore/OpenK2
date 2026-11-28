@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "%~dp0dist\OpenK2\OpenK2.exe" (
    start "" "%~dp0dist\OpenK2\OpenK2.exe"
) else if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0openk2_app.py"
) else (
    python openk2_app.py
)
