param([ValidateRange(0,20)][int]$Rounds=0,[ValidateRange(0,180)][int]$Minutes=180,[string]$Serial='',[switch]$DryRun)
# Rounds/Minutes 为 0 表示不限制。
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING='utf-8'
$candidates=@(
    'D:\miniforge\envs\shendukecheng\python.exe',
    (Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe')
)
$pythonExe=$candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $pythonExe) { $pythonExe=(Get-Command python -ErrorAction Stop).Source }
$runArgs=@('-u',(Join-Path $PSScriptRoot 'browse_coins.py'),'--rounds',"$Rounds",'--minutes',"$Minutes")
if ($Serial) { $runArgs += @('--serial',$Serial) }
if ($DryRun) { $runArgs += '--dry-run' }
& $pythonExe @runArgs
exit $LASTEXITCODE
