@echo off
REM Single supported launcher for Auto Vid Compiler (creator / Discord builds)
cd /d "%~dp0"
if exist "BMagic_AutoVidCompiler_STANDALONE_Distribution\BMagic_AutoVidCompiler.exe" (
  start "" "BMagic_AutoVidCompiler_STANDALONE_Distribution\BMagic_AutoVidCompiler.exe"
  exit /b 0
)
python UOVidCompiler_GUI.py
