$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$candidates=@(
    'D:\miniforge\envs\shendukecheng\pythonw.exe',
    (Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe')
)
$pythonExe=$candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $pythonExe) { $pythonExe=(Get-Command pythonw -ErrorAction Stop).Source }
Start-Process -FilePath $pythonExe -ArgumentList ('"'+(Join-Path $PSScriptRoot 'gui.py')+'"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
