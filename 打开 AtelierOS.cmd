@echo off
cd /d "%~dp0"
node scripts\workbench.cjs start
if errorlevel 1 pause
