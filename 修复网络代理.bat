@echo off
setlocal
set "KEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
reg add "%KEY%" /v ProxyEnable /t REG_DWORD /d 0 /f >nul
reg delete "%KEY%" /v ProxyServer /f >nul 2>&1
echo [OK] System proxy disabled.
echo [INFO] Checking internet...
curl.exe --noproxy * --ssl-no-revoke -I -s -S --max-time 8 https://www.baidu.com >nul 2>&1
if not errorlevel 1 (
  echo [OK] Internet reachable.
) else (
  echo [WARN] Internet check failed, please check adapter or DNS.
)
echo.
pause
