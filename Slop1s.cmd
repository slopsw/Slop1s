@echo off
setlocal
set "PY_EXE=%~dp0..\tools\python32\python.exe"
if exist "%PY_EXE%" (
    "%PY_EXE%" "%~dp0slop1s.py" %*
) else (
    python "%~dp0slop1s.py" %*
)
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
