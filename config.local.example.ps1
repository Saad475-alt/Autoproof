# Copier vers config.local.ps1 et remplacer par les adresses affichées lors du déploiement.
# Les valeurs ci-dessous représentent le PREMIER déploiement d'un réseau Hardhat local vierge.
$env:BLOCKCHAIN_RPC_URL = 'http://127.0.0.1:8545'
$env:BLOCKCHAIN_CHAIN_ID = '31337'
$env:BLOCKCHAIN_CONTRACT_ADDRESS = '0x5FbDB2315678afecb367f032d93F642f64180aa3'
$env:BLOCKCHAIN_ADMIN_ADDRESS = '0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266'
$env:DJANGO_DEBUG = '1' # Uniquement pour le développement local
$env:DJANGO_ALLOWED_HOSTS = 'localhost,127.0.0.1'
# $env:QR_PUBLIC_BASE_URL = 'http://192.168.1.10:8000' # si accès depuis un téléphone, après configuration LAN
