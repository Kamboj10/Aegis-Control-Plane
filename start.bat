@echo off
REM One-click start for Aegis-CP (Windows).
REM Runs backend venv setup, builds the frontend, starts everything on http://localhost:8000
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
