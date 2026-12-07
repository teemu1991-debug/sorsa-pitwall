@echo off
cd /d "%~dp0"
dotnet publish IRacingOverlays.csproj -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish
if errorlevel 1 (
  echo.
  echo Build failed. Copy the error lines above and send them back.
) else (
  echo.
  echo Done: publish\IRacingOverlays.exe
)
pause
