@echo off
rem Starts Crew Board (only once, safe to run twice) and opens it in Edge.
rem The work is done by launch.py under pythonw, so no console window stays open.
rem Which pythonw: the one setup.cmd saved as "python" in data\local-settings.json.
rem Its own window: "start" runs this file in a new "cmd /k" window, which stays open
rem after the script ends. When the window was opened for this script, the script closes
rem it at the end with "exit". Typed into a console someone already had open, or called
rem by another script, it ends with "exit /b" and leaves that window as it was.
rem The check reads the window's command line: its quotes go and "/" becomes "\" (a path
rem with forward slashes counts; the /c and /k switches become \c and \k). The command
rem right after \c or \k must BE this file, followed by a space or the end: its full or
rem short path, with or without ".cmd", or its name with or without ".\". A wrapper
rem (restart_board.cmd, or a script in a folder named start_board) is another command.
rem The names are set before delayed expansion is on, so a "!" in a folder name is kept,
rem and they are compared by length (no name is ever written into a command).
setlocal
set "OWNWIN="
set "P1=%~f0"
set "P2=%~dpn0"
set "P3=%~dp0%~snx0"
set "P4=%~sf0"
set "P5=%~nx0"
set "P6=%~n0"
set "P7=%~snx0"
set "P8=.\%~nx0"
set "P9=.\%~n0"
set "P10=.\%~snx0"
setlocal EnableDelayedExpansion
set "CL=!CMDCMDLINE:"=!"
set "CL=!CL:/=\!"
set "REST="
if /i not "!CL: \c =!"=="!CL!" set "REST=!CL:* \c =!"
if not defined REST if /i not "!CL: \k =!"=="!CL!" set "REST=!CL:* \k =!"
if defined REST for /l %%i in (1,1,64) do if "!REST:~0,1!"==" " set "REST=!REST:~1!"
if defined REST set "REST=!REST! "
if defined REST for %%C in (P1 P2 P3 P4 P5 P6 P7 P8 P9 P10) do (
  set "S=#!%%C!"
  set "N=0"
  for %%B in (4096 2048 1024 512 256 128 64 32 16 8 4 2 1) do if not "!S:~%%B,1!"=="" (
    set /a "N+=%%B"
    set "S=!S:~%%B!"
  )
  for %%L in (!N!) do if /i "!REST:~0,%%L!"=="!%%C!" if "!REST:~%%L,1!"==" " set "OWNWIN=1"
)
endlocal & set "OWNWIN=%OWNWIN%"
for %%V in (P1 P2 P3 P4 P5 P6 P7 P8 P9 P10) do set "%%V="
set "PYW="
set "SETTINGS=%~dp0..\data\local-settings.json"
if exist "%SETTINGS%" for /f tokens^=4^ delims^=^" %%a in ('findstr /c:"\"python\":" "%SETTINGS%"') do set "PYW=%%a"
if not defined PYW goto fallback
if exist "%PYW%" goto run
echo The Python that setup saved was not found: %PYW%
echo Run setup.cmd again to fix this. Trying another Python for now.
set "PYW="
timeout /t 5 >nul
:fallback
where pythonw >nul 2>nul
if errorlevel 1 goto trypyw
set "PYW=pythonw.exe"
goto run
:trypyw
where pyw >nul 2>nul
if errorlevel 1 goto nopython
start "" pyw -3 "%~dp0launch.py" %*
goto started
:nopython
echo Python was not found. Install Python 3.12 or newer, then run setup.cmd.
pause
if defined OWNWIN exit 1
exit /b 1
:run
start "" "%PYW%" "%~dp0launch.py" %*
:started
if defined OWNWIN exit 0
exit /b 0
