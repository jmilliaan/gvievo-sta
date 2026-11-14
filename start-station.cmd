@echo off
rem Starts the broker if needed, then the station. Pass -CheckOnly to only report.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-station.ps1" %*
