@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 启动学习小助手（源码模式，需已安装依赖）...
python main.py
pause
