@echo off
REM Starts the IRIS web server so you can use it from your phone's browser.
REM Keep this window open while using IRIS on your phone.

echo Finding this PC's local network address...
ipconfig | findstr /i "IPv4"
echo.
echo Pick the IPv4 address above that matches your WiFi network, then on
echo your phone (same WiFi), open:   http://THAT-ADDRESS:8000
echo Then use the browser menu -^> "Add to Home Screen" to install it.
echo.
echo Starting server... (press Ctrl+C to stop)
echo.
python server.py
pause
