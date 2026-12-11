@echo off
rem Crew Board: first-time setup. Every step asks before it changes anything.
rem Flags: --dry-run shows every step and changes nothing.
rem        --uninstall removes Crew Board's part (hook entries, logon task, the running board),
rem        each asked first; the skills and your projects stay. With --dry-run it changes nothing.
rem The language comes first (1 English, 2 Portuguese) and goes on to start\setup.py as --lang.
rem With no Python 3.12 or newer it offers to install Python with winget for this user only,
rem asked first. With --dry-run it only shows that offer and installs nothing.
rem This file is UTF-8: the code page is switched to 65001 so the Portuguese words show right,
rem and switched back at the end.
setlocal
set "OLDCP="
rem chcp reads the input like a question would, so it gets <nul and leaves the answers alone.
for /f "tokens=2 delims=:." %%c in ('chcp ^<nul') do set "OLDCP=%%c"
chcp 65001 >nul <nul
cd /d "%~dp0"
set "DRY="
for %%A in (%*) do if /i "%%~A"=="--dry-run" set "DRY=1"
set "PYID=Python.Python.3.13"

:lang
echo.
echo   1  English
echo   2  Português (Brasil)
set "PICK="
set /p "PICK=Language / Idioma (1 / 2): "
rem Enter or no input at all is English. Only the last character counts, so a stray mark
rem in front of the answer (a BOM from a pasted or piped answer) does not matter.
if not defined PICK set "PICK=1"
set "PICK=%PICK:"=%"
set "PICK=%PICK: =%"
if not defined PICK set "PICK=1"
set "LG="
if "%PICK:~-1%"=="1" set "LG=en"
if "%PICK:~-1%"=="2" set "LG=pt"
if defined LG goto pickedlang
echo Type 1 or 2. / Digite 1 ou 2.
goto lang
:pickedlang

set "PY="
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
  )
)
if not defined PY call :nopython
if not defined PY (
  set "RC=1"
  goto finish
)
%PY% "%~dp0start\setup.py" --lang=%LG% %*
set "RC=%ERRORLEVEL%"
goto finish

:nopython
set "M_NOPY=Python 3.12 or newer was not found on this computer. Crew Board needs it."
set "M_OFFER=I can install it now with winget, the app installer that comes with Windows, for your user only."
set "M_ASK=Install Python now? Type y for yes or n for no, then press Enter: "
set "M_AGAIN=Please type y or n."
set "M_DRY1=   [dry run] would ask: Install Python now?  (answered no, nothing installed)"
set "M_DRY2=   [dry run] it would run: winget install --id %PYID% --exact --scope user"
set "M_RUN=Installing Python. This takes a minute or two."
set "M_FAIL=winget could not install Python."
set "M_REOPEN=Python is installed. Close this window and double-click setup.cmd again."
set "M_MAN1=Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"),"
set "M_MAN2=then double-click setup.cmd again."
if "%LG%"=="pt" (
  set "M_NOPY=O Python 3.12 ou mais novo não foi encontrado neste computador. O Crew Board precisa dele."
  set "M_OFFER=Posso instalar agora com o winget, o instalador de programas que vem com o Windows, só para o seu usuário."
  set "M_ASK=Instalar o Python agora? Digite s para sim ou n para não e aperte Enter: "
  set "M_AGAIN=Digite s ou n, por favor."
  set "M_DRY1=   [simulação] perguntaria: Instalar o Python agora?  (resposta não, nada instalado)"
  set "M_DRY2=   [simulação] rodaria: winget install --id %PYID% --exact --scope user"
  set "M_RUN=Instalando o Python. Leva um ou dois minutos."
  set "M_FAIL=O winget não conseguiu instalar o Python."
  set "M_REOPEN=O Python foi instalado. Feche esta janela e clique duas vezes no setup.cmd de novo."
  set "M_MAN1=Instale pelo site https://www.python.org/downloads/ (marque "Add python.exe to PATH"),"
  set "M_MAN2=depois clique duas vezes no setup.cmd de novo."
)
echo.
echo %M_NOPY%
where winget >nul 2>nul
if errorlevel 1 goto manual
echo %M_OFFER%
rem Messages are echoed outside ( ) blocks only: their own brackets would end a block early.
if not defined DRY goto askpy
echo %M_DRY1%
echo %M_DRY2%
goto manual
:askpy
set "ANS="
set /p "ANS=%M_ASK%"
rem Enter or no input at all is a no: nothing is installed without a yes.
if not defined ANS goto manual
set "ANS=%ANS:"=%"
rem Spaces around the answer do not count ("sim " is a yes).
set "ANS=%ANS: =%"
if not defined ANS goto manual
if /i "%ANS%"=="y" goto install
if /i "%ANS%"=="yes" goto install
if /i "%ANS%"=="s" goto install
if /i "%ANS%"=="sim" goto install
if /i "%ANS%"=="n" goto manual
if /i "%ANS%"=="no" goto manual
if /i "%ANS%"=="não" goto manual
if /i "%ANS%"=="nao" goto manual
echo %M_AGAIN%
goto askpy
:install
echo %M_RUN%
call winget install --id %PYID% --exact --scope user --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto installfailed
rem A fresh install is not on this window's PATH yet: use the user-only install folder directly.
set "NEWPY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%NEWPY%" goto reopen
rem The whole path stays inside one pair of quotes, so a user folder with an ampersand in it works.
set PY="%NEWPY%"
goto :eof
:reopen
echo %M_REOPEN%
goto :eof
:installfailed
echo %M_FAIL%
:manual
echo %M_MAN1%
echo %M_MAN2%
goto :eof

:finish
echo.
if "%LG%"=="pt" (echo Aperte qualquer tecla para fechar esta janela.) else (echo Press any key to close this window.)
pause >nul
if defined OLDCP chcp %OLDCP% >nul <nul
exit /b %RC%
