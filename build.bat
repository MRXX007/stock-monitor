@echo off
chcp 65001 >nul
title 学习小助手 - 一键构建 EXE
cd /d "%~dp0"

echo ============================================
echo   学习小助手  -  EXE 一键构建脚本
echo ============================================
echo.

REM ---- 1. 检查 Python ----
where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.9+ 并加入 PATH。
    pause
    exit /b 1
)

REM ---- 2. 安装依赖 ----
echo [1/3] 安装依赖 ...
python -m pip install --upgrade pip -q
python -m pip install -r requirements.txt -q
python -m pip install pyinstaller -q
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络。
    pause
    exit /b 1
)

REM ---- 3. 构建 EXE ----
echo [2/3] 正在构建单文件 EXE（可能需要 1-3 分钟）...
python -m PyInstaller build.spec --clean --noconfirm
if errorlevel 1 (
    echo [错误] 构建失败。
    pause
    exit /b 1
)

REM ---- 4. 收尾 ----
echo [3/3] 复制配置与说明到输出目录 ...
if not exist "dist" mkdir "dist"
copy /Y config.json "dist\config.json" >nul
copy /Y README.md "dist\README.md" >nul

echo.
echo ============================================
echo   构建完成！
echo   EXE 位于: dist\学习小助手.exe
echo   请将 config.json 与 EXE 放在同一目录。
echo ============================================
echo.
pause
