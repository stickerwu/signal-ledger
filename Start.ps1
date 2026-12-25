param([int]$Port)
$ErrorActionPreference = 'Stop'
$taskPython = (Get-Command python -ErrorAction Stop).Source
$taskControl = Join-Path $PSScriptRoot 'control.py'
$taskOptions = @()
if ($PSBoundParameters.ContainsKey('Port')) { $taskOptions = @('--port', $Port) }
$taskUrl = & $taskPython -X utf8 $taskControl start @taskOptions
if ($LASTEXITCODE -ne 0) { throw 'Dashboard could not start. Check the terminal output or data logs.' }
Start-Process -FilePath $taskUrl
Write-Output ('ModelTrace Local: ' + $taskUrl)
