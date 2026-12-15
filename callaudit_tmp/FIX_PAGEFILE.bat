@echo off
chcp 65001 >nul
title FIX PAGEFILE - CallAudit
net session >nul 2>&1 && powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0FIX_PAGEFILE.ps1" || powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
