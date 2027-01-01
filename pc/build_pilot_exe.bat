@echo off
REM Local build of the PC Pilot exe (the AI edition; a separate app from PCRemote2.exe). Needs Python 3.10+ with tkinter.
pip install pyinstaller pillow
pyinstaller --onefile --windowed --name PCPilot --icon icon.ico pc_pilot.py
pyinstaller --onefile --console --name PCMCP mcp_stdio.py
echo Done: dist\PCPilot.exe
