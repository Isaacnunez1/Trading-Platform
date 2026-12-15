@echo off
rem Starts the app's local live-data server and opens it in your browser. Close this window to stop it.
cd /d "%~dp0"
start "" http://127.0.0.1:8181
py server.py
pause
