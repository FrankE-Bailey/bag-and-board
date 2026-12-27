@echo off
rem Starts the app on Windows. Python is the one below if it is there, else the one Windows knows.
set "PY=D:\Programs\Python310\python.exe"
if exist "%PY%" ("%PY%" "%~dp0server.py") else (py -3 "%~dp0server.py" || pause)
