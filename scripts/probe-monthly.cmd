@echo off
rem Monthly re-run of the assistant probe and the audit for the profile in company\hyft.yaml.
rem Scheduled by the Windows task "HYFT monthly probe" (1st of each month, 09:00 local, from 2027-01-01).
rem Needs ANTHROPIC_API_KEY in the task's environment (set it at user scope; never put the value in this file).
cd /d "%~dp0.."
set UV=%USERPROFILE%\.local\bin\uv.exe
set LOG=out\metrics\probe-run.log
set STAMP=%DATE:~-4%-%DATE:~3,2%
echo %DATE% %TIME% monthly probe start >> %LOG%
rem Key source, in order: a .env file next to pyproject.toml (loaded by uv itself, never read by this script),
rem otherwise ANTHROPIC_API_KEY already present in the task's environment.
set ENVFILE=
if exist .env set ENVFILE=--env-file .env
if "%ENVFILE%"=="" if not defined ANTHROPIC_API_KEY (
  echo %DATE% %TIME% no .env file and ANTHROPIC_API_KEY not set; probe skipped, audit only >> %LOG%
  goto audit
)
"%UV%" run %ENVFILE% tv probe --profile company/hyft.yaml --prompts-file company/hyft-idea-prompts.txt --label idea-variations-%STAMP% >> %LOG% 2>&1
"%UV%" run %ENVFILE% tv probe --profile company/hyft.yaml --prompts-file company/hyft-category-prompts.txt --label category-%STAMP% --scan-sources --old-ticker IPA >> %LOG% 2>&1
:audit
"%UV%" run tv audit --profile company/hyft.yaml >> %LOG% 2>&1
echo %DATE% %TIME% monthly probe end >> %LOG%
