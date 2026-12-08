@echo off
rem Double-click: starts Buddy and creates a public https link.
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate
pip install -q -r requirements.txt
where cloudflared >nul 2>nul || winget install --id Cloudflare.cloudflared
where cloudflared >nul 2>nul || (echo Close this window and double-click the file again. & pause & exit /b)
start "Buddy - keep open" cmd /k python run.py
timeout /t 8 >nul
start http://127.0.0.1:8000
echo.
echo YOUR OWNER ACCESS CODE:
type data\OWNER-CODE.txt
echo.
echo YOUR LINK is the https://....trycloudflare.com address printed below.
echo.
cloudflared tunnel --url http://127.0.0.1:8000
pause
