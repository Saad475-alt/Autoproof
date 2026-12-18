$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Test-Path '.\config.local.ps1') {
    . '.\config.local.ps1'
}
if (-not (Test-Path '.\.venv\Scripts\python.exe')) {
    Write-Error "Environnement Python absent. Exécutez .\installer_windows.ps1 d'abord."
    exit 1
}
& '.\.venv\Scripts\python.exe' manage.py check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& '.\.venv\Scripts\python.exe' manage.py runserver 127.0.0.1:8000
