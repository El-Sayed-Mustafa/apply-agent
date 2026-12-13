@echo off
REM Apply Agent daily run on the PC (task ApplyAgent-Daily, 10:09).
REM The steps are fixed commands, so they run here in order without Claude.
REM Claude only comes in at the end: it reads logs\daily, judges, and writes
REM logs\daily-report.txt, which src.report sends to Telegram.
REM No command can stall on a permission prompt, and engage --send (up to
REM 45 min) is not cut by a tool timeout. Keep this file ASCII: cmd misreads
REM multi-byte text in batch files.

setlocal
cd /d "%~dp0.."
set "PY=%CD%\.venv\Scripts\python.exe"
set "CLAUDE=%USERPROFILE%\.local\bin\claude.exe"
set PYTHONIOENCODING=utf-8
set "D=logs\daily"
if not exist "%D%" mkdir "%D%"
del /q "%D%\*.log" 2>nul

echo [%date% %time%] start > "%D%\0-run.log"
REM Get fixes pushed from the other machine first (fast-forward only: never
REM overwrites local work; if it cannot, the run goes on with what is here).
git pull --ff-only >> "%D%\0-run.log" 2>&1
REM Prune old jobs first: the free Supabase plan stops at 500MB (13 Dec).
call :step 0-prune     -m src.prune
call :step 1-jobboard  -m src.jobboard
call :step 2-harvest   -m src.harvest
call :step 4-score     -m src.score --limit 40
call :step 5-notify    -m src.notify
call :step 6-engage    -m src.engage --send
call :step 7-comment   -m src.comment
call :step 8-followup  -m src.followup

REM Review and report
if exist "logs\daily-report.txt" del /q "logs\daily-report.txt"
"%CLAUDE%" -p < "scripts\daily-review.md" > "%D%\9-review.log" 2>&1
echo [%date% %time%] review rc=%ERRORLEVEL% >> "%D%\0-run.log"
if not exist "logs\daily-report.txt" echo Daily run on the PC finished, but the review wrote no report. See logs\daily\9-review.log> "logs\daily-report.txt"
"%PY%" -u -m src.report > "%D%\10-report.log" 2>&1
echo [%date% %time%] done rc=%ERRORLEVEL% >> "%D%\0-run.log"
exit /b 0

:step
set "NAME=%1"
shift
echo [%date% %time%] %NAME% >> "%D%\0-run.log"
"%PY%" -u %1 %2 %3 %4 %5 > "%D%\%NAME%.log" 2>&1
echo [%date% %time%] %NAME% rc=%ERRORLEVEL% >> "%D%\0-run.log"
exit /b 0
