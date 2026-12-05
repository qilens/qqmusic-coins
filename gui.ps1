$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonRoot=Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python'
$pythonExe=Join-Path $pythonRoot 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { $pythonExe=(Get-Command pythonw -ErrorAction Stop).Source }
Start-Process -FilePath $pythonExe -ArgumentList ('"'+(Join-Path $PSScriptRoot 'gui.py')+'"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
