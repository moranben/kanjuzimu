@echo off
echo Restarting Ollama service...
taskkill /F /IM ollama.exe >nul 2>&1
timeout /t 1 /nobreak >nul
set OLLAMA_MODELS=D:\ollama_models
set OLLAMA_LLM_LIBRARY=ggml-cpu-alderlake
start "" /B "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve
timeout /t 4 /nobreak >nul
echo Done. You can now run the subtitle program.
pause
