@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore::SyntaxWarning
if exist ".runtime\Scripts\python.exe" (
    ".runtime\Scripts\python.exe" -B -m wecom_export.probe %*
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -m wecom_export.probe %*
) else (
    python -B -m wecom_export.probe %*
)
pause
