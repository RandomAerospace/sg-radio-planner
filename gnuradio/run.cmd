@echo off
rem Run a program with the project's own GNU Radio. Nothing outside gnuradio\.env is touched.
rem   run.cmd                     opens GNU Radio Companion
rem   run.cmd python script.py    runs a script
setlocal
set "H=%~dp0"
set "G=%H%.env\gr"
set "PATH=%G%;%G%\Library\bin;%G%\Library\usr\bin;%G%\Scripts;%PATH%"
set "CONDA_PREFIX=%G%"
set "PYTHONUTF8=1"
set "GR_CONF_LOG_LOG_LEVEL=error"
set "PYTHONPATH=%H%blocks"
set "XDG_CONFIG_HOME=%H%.env\config"
set "XDG_STATE_HOME=%H%.env\state"
set "XDG_CACHE_HOME=%H%.env\cache"
if not exist "%H%.env\config\gnuradio\prefs" mkdir "%H%.env\config\gnuradio\prefs"
set "GRC_BLOCKS_PATH=%H%blocks"
if "%~1"=="" (gnuradio-companion.exe) else (%*)
