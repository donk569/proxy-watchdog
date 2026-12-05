@echo off
setlocal
set "PYW="
set "PYARGS="
for %%P in (pythonw.exe) do set "PYW=%%~$PATH:P"
if defined PYW goto launch
for %%P in (pyw.exe) do set "PYW=%%~$PATH:P"
if defined PYW (
    set "PYARGS=-3"
    goto launch
)
echo [ERROR] Install Python and add it to PATH.
pause
exit /b 1

:launch
start "" /min "%PYW%" %PYARGS% "%~dp0proxy-watchdog.py"
echo Proxy Watchdog started in background.
echo Log: %~dp0proxy-watchdog.log
ping -n 3 127.0.0.1 >nul
exit /b 0
