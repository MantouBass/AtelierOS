@echo off
cd /d "%~dp0"
node scripts\workbench.cjs stop
if errorlevel 1 pause
