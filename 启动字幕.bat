@echo off
chcp 65001 >nul
cd /d "D:\WorkBuddy\2026-12-02-11-06-19\audio-translator"
echo Working dir: %CD%

set OLLAMA_MODELS=D:\ollama_models
set OLLAMA_LLM_LIBRARY=ggml-cpu-alderlake

echo ============================================
echo Checking dependencies and models...
echo ============================================
"C:\Users\15968\.workbuddy\binaries\python\versions\3.13.12\python.exe" bootstrap.py
echo.
echo Starting subtitle program...
"C:\Users\15968\.workbuddy\binaries\python\versions\3.13.12\python.exe" main.py
pause
