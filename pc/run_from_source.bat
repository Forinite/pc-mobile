@echo off
REM Run the PC app straight from the Python source - no exe, so nothing for antivirus to flag as a packed program.
REM Needs Python 3.10+ from python.org (tick "tcl/tk" when installing). Only to CONTROL another PC: run  pip install pillow  once.
cd /d "%~dp0"
start "" pythonw pc_app.py
