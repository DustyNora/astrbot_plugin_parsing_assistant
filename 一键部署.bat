@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if not errorlevel 1 (
  py -3 deploy_local.py %*
  goto :done
)

where python >nul 2>nul
if not errorlevel 1 (
  python deploy_local.py %*
  goto :done
)

echo 未找到 Python 3，请先安装 Python 3.10 及以上版本：https://www.python.org/downloads/
pause
exit /b 2

:done
if errorlevel 1 pause
endlocal