@echo off
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore::SyntaxWarning
if exist ".runtime\Scripts\pythonw.exe" (
    start "" ".runtime\Scripts\pythonw.exe" -B -m wecom_bulk %*
) else if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -B -m wecom_bulk %*
) else (
    start "" pythonw -B -m wecom_bulk %*
)
