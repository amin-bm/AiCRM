@echo off
chcp 65001 >nul
title CallAudit - End-to-End Test
cd /d D:\AICRM\AiCRM
echo Running end-to-end test (Whisper CPU + analysis via Studio server)...
python -X utf8 callaudit_tmp\run_e2e.py %*
echo.
pause
