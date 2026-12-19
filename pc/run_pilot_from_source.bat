@echo off
REM Run PC Pilot (the AI edition) straight from the Python source. Needs Python 3.10+ from python.org (with tcl/tk).
cd /d "%~dp0"
start "" pythonw pc_pilot.py
