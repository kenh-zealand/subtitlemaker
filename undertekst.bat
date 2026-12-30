@echo off
chcp 65001 >nul
if exist "%~dp0.venv\klar" goto start
echo Goer klar foerste gang ...
python -m venv --clear "%~dp0.venv" || goto fejl
"%~dp0.venv\Scripts\python.exe" -m pip install --quiet -r "%~dp0requirements.txt" || goto fejl
type nul > "%~dp0.venv\klar"
:start
"%~dp0.venv\Scripts\python.exe" "%~dp0undertekst.py" %*
echo.
pause
exit /b
:fejl
echo Klargoeringen mislykkedes. Er Python 3.10 eller nyere installeret?
pause
exit /b 1
