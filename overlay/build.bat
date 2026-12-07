@echo off
cd /d "%~dp0"
dotnet publish SorsaOverlay.csproj -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -o publish
if errorlevel 1 (
  echo.
  echo Build failed. Copy the error lines above and send them back.
) else (
  echo.
  echo Done: publish\SorsaOverlay.exe
)
pause
