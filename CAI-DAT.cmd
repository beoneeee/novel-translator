@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto install
echo Tao moi truong Python cho Novel Translator...
py -3.11 -m venv .venv
if not errorlevel 1 goto install
python -c "import sys; sys.exit(sys.version_info[:2] != (3,11))"
if errorlevel 1 goto missing
python -m venv .venv
if errorlevel 1 goto failed
:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
if not exist ".env" (
    copy /-y ".env.example" ".env" >nul
    if errorlevel 1 goto failed
)
echo Da cai xong. Mo CHAY.cmd de bat dau. Chon Mock de thu khong can API key.
pause
exit /b 0
:missing
echo Can Python 3.11 64-bit. Xem README.md roi chay lai CAI-DAT.cmd.
goto done
:failed
echo Cai dat chua xong. Kiem tra ket noi mang va thong bao loi o tren.
:done
pause
exit /b 1
