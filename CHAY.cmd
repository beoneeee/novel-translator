@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "NT_HOST=127.0.0.1"
set "NT_RELOAD=0"
if not exist ".venv\Scripts\python.exe" (
    echo Hay chay CAI-DAT.cmd truoc.
    pause
    exit /b 1
)
echo Khi thay "Uvicorn running on", mo dia chi tren dong do.
echo Mac dinh la http://127.0.0.1:8000
echo Giu cua so nay mo. Nhan Ctrl+C de dung server.
".venv\Scripts\python.exe" -m app
if errorlevel 1 (
    echo Kiem tra loi o tren va muc Xu ly su co trong HUONG-DAN-SU-DUNG.md.
    pause
    exit /b 1
)
