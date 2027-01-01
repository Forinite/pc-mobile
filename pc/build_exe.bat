@echo off
REM Local build of the standalone exe (needs Python 3.10+ from python.org, with tkinter).
pip install pyinstaller pillow
pyinstaller --onefile --windowed --name PCRemote2 --icon icon.ico pc_app.py
pyinstaller --onefile --console --name PCMCP mcp_stdio.py
echo Done: dist\PCRemote2.exe
