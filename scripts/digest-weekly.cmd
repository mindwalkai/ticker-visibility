@echo off
rem Weekly digest with a wait for the network. The Windows task "HYFT weekly digest" (Mondays 07:00 local) fires while this PC
rem is asleep or just woken, and tv digest then writes a report whose live sections read "unavailable". This waits until the
rem facts host answers, one try a minute for up to three hours, then runs the digest once.
cd /d "%~dp0.."
set UV=%USERPROFILE%\.local\bin\uv.exe
set LOG=out\metrics\run.log
set PYTHONIOENCODING=utf-8
set TRIES=0
:wait
curl.exe -s -o NUL -m 10 https://agent.mindwalkai.com/facts.json && goto run
set /a TRIES+=1
if %TRIES% GEQ 180 (
  echo %DATE% %TIME% weekly digest: network not reachable after 3 hours, giving up >> %LOG%
  exit /b 1
)
powershell -NoProfile -Command "Start-Sleep -Seconds 60"
goto wait
:run
if %TRIES% GTR 0 echo %DATE% %TIME% weekly digest: network reachable after %TRIES% minute(s) >> %LOG%
"%UV%" run tv digest >> %LOG% 2>&1
