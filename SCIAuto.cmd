@echo off
setlocal
if not defined PYTHONUTF8 set "PYTHONUTF8=1"
if defined SCIAUTO_RESEARCH_PYTHON (
  if not exist "%SCIAUTO_RESEARCH_PYTHON%" exit /b 2
) else (
  if exist "E:\envs\research-sci\python.exe" set "SCIAUTO_RESEARCH_PYTHON=E:\envs\research-sci\python.exe"
)
if not defined SCIAUTO_RESEARCH_PYTHON set "SCIAUTO_RESEARCH_PYTHON=python"
if defined SCIAUTO_EDITION_ROOT goto selected
if exist "%~dp0versions\" goto installed
if exist "%~dp0install\selection.json" goto localinstall
if /i "%~1"=="export-skill" goto source_export
pushd "%~dp0frontend" || exit /b 1
"%SCIAUTO_RESEARCH_PYTHON%" -B local_server.py %*
set "sciauto_result=%errorlevel%"
popd
exit /b %sciauto_result%
:installed
set "SCIAUTO_EDITION_ROOT=%~dp0."
goto selected
:localinstall
set "SCIAUTO_EDITION_ROOT=%~dp0install"
:selected
if /i "%~1"=="export-skill" goto selected_export
"%SCIAUTO_RESEARCH_PYTHON%" -B "%~dp0tools\local_edition.py" --root "%SCIAUTO_EDITION_ROOT%" launch %*
exit /b %errorlevel%
:source_export
"%SCIAUTO_RESEARCH_PYTHON%" -I -B "%~dp0tools\local_edition.py" --source-tree "%~dp0." %*
exit /b %errorlevel%
:selected_export
"%SCIAUTO_RESEARCH_PYTHON%" -I -B "%~dp0tools\local_edition.py" --root "%SCIAUTO_EDITION_ROOT%" %*
exit /b %errorlevel%
