@echo off
REM Local build of the standalone exe (needs Python 3.10+ from python.org, with tkinter).
pip install pyinstaller
pyinstaller --onefile --windowed --name PCRemoteMVP --icon icon.ico pc_app.py
echo Done: dist\PCRemoteMVP.exe
