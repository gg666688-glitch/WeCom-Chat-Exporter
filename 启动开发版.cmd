@echo off
cd /d "%~dp0"
set WECOM_DISABLE_HOTKEYS=0
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore::SyntaxWarning
if "%WECOM_EXPORTER_HOME%"=="" set WECOM_EXPORTER_HOME=%LOCALAPPDATA%\WeComChatExporter-Dev
if exist ".runtime\Scripts\pythonw.exe" (
    start "" ".runtime\Scripts\pythonw.exe" -B -m wecom_bulk %*
) else if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -B -m wecom_bulk %*
) else (
    start "" pythonw -B -m wecom_bulk %*
)
