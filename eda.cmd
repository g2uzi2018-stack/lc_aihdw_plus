@echo off
setlocal
pushd "%~dp0" || exit /b 1
uv run --frozen python -m lcflow %*
set "result=%errorlevel%"
popd
exit /b %result%
