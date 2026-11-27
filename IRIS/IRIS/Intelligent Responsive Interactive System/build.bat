@echo off
REM IRIS — Windows build script.
REM Double-click this file, or run it from a Command Prompt in this folder.

echo ============================================
echo  IRIS — building Windows app
echo ============================================

echo.
echo [1/3] Installing dependencies...
pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo *** pip install FAILED — fix the error above before continuing. ***
    echo *** Building now would produce a .exe that crashes on launch.   ***
    pause
    exit /b 1
)

echo.
echo [2/3] Verifying every dependency actually imports...
python -c "import speech_recognition, sounddevice, scipy, numpy, edge_tts, pygame, pyttsx3, playsound, openai, requests, paho.mqtt.client, websocket, serial; print('All dependencies OK')"
if errorlevel 1 (
    echo.
    echo *** A dependency is installed but fails to import — see the error above. ***
    echo *** Building now would produce a .exe with the same problem.            ***
    pause
    exit /b 1
)

echo.
echo [3/3] Building IRIS.exe with PyInstaller...
python -m PyInstaller IRIS.spec --noconfirm
if errorlevel 1 (
    echo.
    echo *** PyInstaller build failed — see the error above. ***
    pause
    exit /b 1
)

echo.
echo ============================================
echo  Done! Your app is at:  dist\IRIS\IRIS.exe
echo  Copy the WHOLE "dist\IRIS" folder to move it to another PC.
echo ============================================
pause
