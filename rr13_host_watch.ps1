param([Parameter(Mandatory = $true)][int]$TrainingPid)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = (Get-Process -Id $TrainingPid -ErrorAction Stop).Path
$log = Join-Path $root 'rr13_host.log'

"Waiting for model training process $TrainingPid to finish." | Out-File -FilePath $log -Append -Encoding utf8
while (Get-Process -Id $TrainingPid -ErrorAction SilentlyContinue) {
    Start-Sleep -Seconds 15
}

"Training process ended at $(Get-Date -Format o). Starting live scoring." | Out-File -FilePath $log -Append -Encoding utf8
Set-Location $root
& $python 'rr13_learn.py' 'live' '--all-pairs' '--base' 'M15' '--every' '30' *>> $log
"Live scorer stopped with exit code $LASTEXITCODE at $(Get-Date -Format o)." | Out-File -FilePath $log -Append -Encoding utf8

