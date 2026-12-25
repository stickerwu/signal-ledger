$ErrorActionPreference = 'Stop'
$taskPython = (Get-Command python -ErrorAction Stop).Source
$taskControl = Join-Path $PSScriptRoot 'control.py'
& $taskPython -X utf8 $taskControl stop
if ($LASTEXITCODE -ne 0) { throw 'Could not stop the verified dashboard service.' }
