@echo off
title ArmorRefund IQ - Autonomous Agent Control Center
echo =======================================================
echo   Starting ArmorRefund IQ Dashboard...
echo =======================================================
py -3 run.py --port 8000 || python run.py --port 8000
pause
