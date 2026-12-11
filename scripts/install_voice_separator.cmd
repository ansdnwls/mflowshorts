@echo off
rem mflowshorts AI voice separation (keep background sound under Korean dubs). Usage: scripts\install_voice_separator.cmd [-CheckOnly] [-Cpu]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_voice_separator.ps1" %*
exit /b %ERRORLEVEL%
