@echo off
rem Starts the broker if needed, then the station. Pass -CheckOnly to only report.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-station.ps1" %*
