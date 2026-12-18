# Installation Windows dans VS Code / PowerShell.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
Write-Host '=== AutoProof / Installation Python ===' -ForegroundColor Cyan
if (-not (Test-Path '.\.venv\Scripts\python.exe')) {
    python -m venv .venv
}
& '.\.venv\Scripts\python.exe' -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'Erreur mise à jour pip' }
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Erreur installation des dépendances Python' }
Write-Host '=== Migrations Django et vérifications ===' -ForegroundColor Cyan
& '.\.venv\Scripts\python.exe' manage.py migrate
if ($LASTEXITCODE -ne 0) { throw 'Erreur migrations Django' }
& '.\.venv\Scripts\python.exe' manage.py check
if ($LASTEXITCODE -ne 0) { throw 'Erreur vérification Django' }
Write-Host '=== Installation Hardhat ===' -ForegroundColor Cyan
Push-Location '.\chain'
try {
    npm install
    if ($LASTEXITCODE -ne 0) { throw 'Erreur npm install' }
    npm run compile
    if ($LASTEXITCODE -ne 0) { throw 'Erreur compilation Hardhat' }
} finally { Pop-Location }
Write-Host '=== Installation terminée ===' -ForegroundColor Green
Write-Host 'Démarrer le réseau: cd chain ; npm run node'
Write-Host 'Dans un 2e terminal: cd chain ; npm run deploy:local'
Write-Host 'Puis revenez à la racine: .\demarrer_django.ps1'
