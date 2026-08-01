@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo 未检测到 Python。请优先使用“缺失汇总查询软件.exe”，或联系IT安装 Python 3.10+。
  pause
  exit /b 1
)
python app.py
pause
