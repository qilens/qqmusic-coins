param([ValidateRange(0,20)][int]$Rounds=0,[ValidateRange(0,120)][int]$Minutes=0,[switch]$DryRun)
# Rounds/Minutes 为 0 表示不限制。
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING='utf-8'
$bundledPython=Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
if (Test-Path -LiteralPath $bundledPython) { $pythonExe=$bundledPython }
else { $pythonExe=(Get-Command python -ErrorAction Stop).Source }
$runArgs=@((Join-Path $PSScriptRoot 'browse_coins.py'),'--rounds',"$Rounds",'--minutes',"$Minutes")
if ($DryRun) { $runArgs += '--dry-run' }
& $pythonExe @runArgs
exit $LASTEXITCODE
