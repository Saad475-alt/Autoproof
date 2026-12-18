# AutoProof — Passeport numérique du véhicule

AutoProof est un **passeport numérique pour les voitures**. Chaque véhicule possède un dossier unique (identité, entretiens, contrôles, sinistres, kilométrage, propriétaires) dont les opérations importantes sont **certifiées sur une blockchain Ethereum**. Résultat : un historique qu'on ne peut ni effacer ni falsifier sans que cela se voie, notamment le kilométrage.

> **Projet étudiant.** L'application tourne sur un réseau blockchain **local de test** (ETH fictif). Aucune clé privée réelle n'est utilisée ni stockée.

---

## Sommaire

1. [Le principe](#1-le-principe)
2. [Fonctionnalités](#2-fonctionnalités)
3. [Rôles et droits](#3-rôles-et-droits)
4. [Architecture](#4-architecture)
5. [Installation](#5-installation-windows)
6. [Lancer le projet](#6-lancer-le-projet)
7. [Comptes de démonstration](#7-comptes-de-démonstration)
8. [Scénario de démonstration](#8-scénario-de-démonstration)
9. [Tests](#9-tests)
10. [Dépannage](#10-dépannage)
11. [Sécurité des données](#11-sécurité-des-données)


---

## 1. Le principe

**Un passeport, deux preuves.** Les informations restent dans l'application, et la blockchain ne reçoit que leur **empreinte** (SHA-256) : un code de 64 caractères qui change complètement si une seule donnée change.

| Reste privé dans AutoProof (Django) | Inscrit sur la blockchain (public, inaltérable) |
|---|---|
| VIN en clair, identité des personnes | SHA-256 du VIN (identifiant du véhicule) |
| Descriptions des interventions | Empreinte de chaque intervention |
| Factures et justificatifs (fichiers) | Empreinte de chaque justificatif |
| Partages, journal des modifications | Kilométrage certifié (ne peut que monter) |
| Immatriculation, couleur, photo… | Adresse de celui qui a signé, date, propriétaire |

Pour vérifier une donnée, on recalcule son empreinte et on la compare à celle gravée sur la blockchain : si elles diffèrent, la donnée a été modifiée.

---

## 2. Fonctionnalités

**Comptes et organisations**
- Sept profils : administrateur, constructeur/importateur, garage agréé, centre de contrôle, assureur, propriétaire, acheteur potentiel.
- Inscription avec justificatif, validation des organisations par l'administrateur.
- Portefeuille MetaMask relié au compte par **signature** ; rôles professionnels publiés sur le contrat par l'administrateur.

**Passeport véhicule**
- Création certifiée sur la blockchain : véhicule neuf (constructeur) ou déjà en circulation (garage).
- Fiche complète : identité, caractéristiques, photo, statut du dossier, archivage.
- **QR code** par véhicule, protégé par connexion et droits d'accès.
- Journal de toutes les modifications (qui, quand, avant → après).

**Historique certifié**
- Entretiens, réparations, remplacements de pièces, relevés kilométriques, contrôles techniques, sinistres : chaque événement est une **transaction signée** avec MetaMask.
- Justificatifs conservés en privé (`private_documents/`) ; seule leur empreinte est sur la blockchain.
- Le contrat **refuse toute baisse de kilométrage**.

**Partage et cession**
- **Partage temporaire** (1 à 90 jours) d'un passeport avec un acheteur potentiel, révocable à tout moment.
- **Cession à double signature** : le vendeur demande, le nouveau propriétaire accepte dans MetaMask sous 7 jours.

**Vérification et outils**
- Bouton **« Vérifier sur blockchain »** : relit la transaction d'origine, contrôle les empreintes enregistrées **et recalcule l'empreinte du fichier justificatif** pour détecter un document remplacé.
- **Rapport PDF** complet par véhicule, avec vérification en direct de chaque preuve sur la blockchain.
- **Explorateur blockchain** (administrateur) : blocs, transactions, passeports lus dans le contrat (recherche par VIN), adresses et rôles.

---

## 3. Rôles et droits

| Rôle | Ce qu'il peut faire |
|---|---|
| **Administrateur** | Valide les inscriptions et les organisations, publie les rôles sur le contrat, voit tous les véhicules, archive un dossier, accède à l'explorateur blockchain. |
| **Constructeur / importateur** | Crée le passeport d'un véhicule neuf, associe le premier propriétaire à la vente. |
| **Garage agréé** | Importe un véhicule en circulation, déclare entretiens, réparations, pièces et relevés km **sur tout véhicule certifié**, complète la fiche. |
| **Centre de contrôle** | Déclare un contrôle technique (véhicule partagé avec lui ou qu'il a enregistré). |
| **Assureur** | Déclare un sinistre (même condition). |
| **Propriétaire** | Voit ses véhicules, les partage avec un acheteur, les cède à un autre compte propriétaire. |
| **Acheteur potentiel** | Ne voit que les passeports qu'un propriétaire lui a partagés, tant que le partage est valide. |

**Visibilité des passeports :** les professionnels voient tous les véhicules certifiés ; les particuliers (propriétaires, acheteurs) ne voient que les leurs ou ceux partagés avec eux. Le rapport PDF suit exactement la même règle que la fiche.

Détail des droits sur le contrat : voir [BLOCKCHAIN_SETUP.md](BLOCKCHAIN_SETUP.md).

---

## 4. Architecture

```text
 Navigateur + MetaMask
      │            │
      │ pages      │ transactions signées (clé privée dans MetaMask)
      ▼            ▼
   Django  ───── lecture JSON-RPC ─────►  Contrat PasseportVehicule
      │                                   (nœud Ganache local, port 8545)
      ├── SQLite (db.sqlite3)
      └── private_documents/ (justificatifs)
```

Django **ne détient aucune clé privée** : chaque acteur signe lui-même ses transactions dans MetaMask, puis Django relit le reçu sur la blockchain avant d'enregistrer quoi que ce soit.

| Partie | Technologie |
|---|---|
| Application web | Python 3.12+, Django 6.1 |
| Base de données | SQLite |
| Contrat intelligent | Solidity 0.8.34 (`contracts/PasseportVehicule.sol`) |
| Blockchain locale | Ganache (persistante), outils Hardhat |
| Portefeuille | MetaMask |
| PDF et QR code | reportlab, qrcode |

**Organisation du code**

```text
PasseportVehicule/
├── blockchaincars/        # configuration Django (settings, urls)
├── gestionUtilisateur/    # comptes, organisations, portefeuilles, événements certifiés, cessions
├── voitures/              # parc, fiche véhicule, partages, journal, explorateur blockchain
├── rapports/              # génération des rapports PDF
├── contracts/             # contrat PasseportVehicule.sol
├── chain/                 # nœud Ganache, déploiement, tests du contrat
│   └── scripts/           # ganache-node.js, deploy.js, comptes.js, reset-node.js
├── installer_windows.ps1  # installation automatique
├── demarrer_django.ps1    # démarrage de Django avec la configuration locale
├── config.local.example.ps1
├── requirements.txt
└── manage.py
```

---

## 5. Installation (Windows)

**Prérequis :** Python 3.12 ou plus, Node.js et npm, l'extension MetaMask (Chrome ou Firefox), VS Code conseillé.

Ouvrir un terminal PowerShell **dans le dossier qui contient `manage.py`**, puis :

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\installer_windows.ps1
```

Ou manuellement :

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
cd chain
npm install
npm run compile
```

> Utilisez toujours le Python du projet (`.\.venv\Scripts\python.exe`) : c'est lui qui contient Django, reportlab et qrcode.

---

## 6. Lancer le projet

Il faut **deux terminaux** ouverts en même temps.

### Terminal 1 — la blockchain

```powershell
cd chain
npm run node
```

La blockchain est enregistrée dans `chain/blockchain-data/` : contrat, rôles et passeports sont **conservés** d'un lancement à l'autre. Laissez ce terminal ouvert (RPC `http://127.0.0.1:8545`, Chain ID `31337`).

**Première fois seulement** (le nœud annonce une blockchain vide), dans un autre terminal :

```powershell
cd chain
npm run deploy:local
```

Puis copier `config.local.example.ps1` en `config.local.ps1` et vérifier que l'adresse du contrat et celle de l'administrateur correspondent à celles affichées.

### Terminal 2 — Django

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\demarrer_django.ps1
```

| Page | Adresse |
|---|---|
| Connexion / tableau de bord | http://127.0.0.1:8000/ |
| Parc des véhicules | http://127.0.0.1:8000/parc/ |
| Explorateur blockchain (administrateur) | http://127.0.0.1:8000/parc/explorateur/ |
| Profil et portefeuille MetaMask | http://127.0.0.1:8000/mon-profil/ |
| Administration Django | http://127.0.0.1:8000/admin/ |

Créer un administrateur si besoin : `.\.venv\Scripts\python.exe manage.py createsuperuser`.

### MetaMask

1. Ajouter le réseau : nom `Hardhat Local`, RPC `http://127.0.0.1:8545`, Chain ID `31337`, symbole `ETH`.
2. Afficher les 20 comptes de test et leurs clés : `cd chain` puis `npm run comptes`.
3. Importer dans MetaMask **un compte de test différent pour chaque acteur**. Le compte n°0 est l'administrateur du contrat.
4. Dans AutoProof, chaque utilisateur relie son compte MetaMask depuis **Profil et portefeuille**.

> Ces clés sont publiques et ne servent qu'au réseau local. N'importez jamais un vrai portefeuille.

### Ouvrir un QR code depuis un téléphone (optionnel)

Téléphone et ordinateur sur le même Wi-Fi ; remplacer `192.168.1.10` par l'adresse IP de l'ordinateur :

```powershell
$env:DJANGO_ALLOWED_HOSTS = '192.168.1.10'
$env:QR_PUBLIC_BASE_URL = 'http://192.168.1.10:8000'
.\.venv\Scripts\python.exe manage.py runserver 192.168.1.10:8000
```

À réserver à un réseau de confiance.

---

## 7. Comptes de démonstration

Pour se connecter sur `http://127.0.0.1:8000/` :

- **Administrateur** : `saad` / mot de passe : `admin1234`
- **Constructeur** : `constructeur` / mot de passe : `saad1234`
- **Garage** : `garage` / mot de passe : `saad1234`
- **Garage 2** : `garage1` / mot de passe : `saad1234`
- **Assureur** : `assureur` / mot de passe : `saad1234`
- **Propriétaire** : `proprietaire` / mot de passe : `saad1234`
- **Propriétaire 2** : `proprietaire2` / mot de passe : `saad1234`
- **Acheteur potentiel** : `aimad` / mot de passe : `saad1234`

> Comptes de la base locale de démonstration uniquement.

---

## 8. Scénario de démonstration

1. **Administrateur** : relier le portefeuille n°0, valider les organisations, publier les rôles professionnels.
2. **Constructeur** : créer un véhicule neuf (signature MetaMask), puis associer son premier propriétaire.
3. **Propriétaire** : compléter la fiche, partager le passeport avec un acheteur potentiel.
4. **Garage** : déclarer un entretien avec facture, signer dans MetaMask. L'événement apparaît dans *Interventions* et *Preuves*.
5. **Vérifier** : onglet *Preuves*, bouton **« Vérifier sur blockchain »** → ✓ reçu, empreinte et justificatif vérifiés.
6. **Rapport** : bouton **« ⤓ Rapport PDF »** sur la fiche.
7. **Cession** : le propriétaire demande la cession vers un autre compte propriétaire, qui l'accepte dans MetaMask.
8. **Explorateur** (administrateur) : retrouver les blocs et transactions créés à chaque étape.
9. **Fraude** : copier `db.sqlite3`, modifier avec *DB Browser for SQLite* le kilométrage ou l'empreinte d'une intervention, ou retoucher un justificatif dans `private_documents/evenements/` → le bouton de vérification affiche ✗. Remettre ensuite la copie.

---

## 9. Tests

```powershell
# Application Django (reçus blockchain simulés, aucun nœud nécessaire)
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test gestionUtilisateur voitures rapports

# Contrat Solidity
cd chain
npm test
```

Les tests couvrent notamment : droits par rôle, visibilité des passeports, partages et expiration, création de passeport, cession à double signature, rapports PDF, détection d'un justificatif remplacé ; côté contrat : rôles, création unique, kilométrage non décroissant, cession et annulation.

Après une modification du contrat : `npm run compile` puis `npm test`.

---

## 10. Dépannage

| Symptôme | Cause et solution |
|---|---|
| MetaMask : « Impossible de se connecter à Hardhat Local » | Le nœud est arrêté : relancer `npm run node` dans `chain`. |
| « Véhicule inexistant » ou passeport absent de la blockchain | Le passeport a été créé sur une ancienne blockchain : le constructeur clique sur **« Restaurer le passeport blockchain »** dans la fiche. |
| « Transaction introuvable sur le réseau actuel » | L'événement a été enregistré avant une réinitialisation de la blockchain locale. |
| « Enregistrement non autorisé » | Le rôle du compte n'est pas publié sur le contrat : l'administrateur le publie depuis *Comptes utilisateurs*. |
| `ModuleNotFoundError: No module named 'reportlab'` | Django lancé avec le Python de Windows : utiliser `.\.venv\Scripts\python.exe`, ou `pip install -r requirements.txt`. |
| Zip : « Chemin d'accès trop long » | Ne pas zipper `.venv`, `chain/node_modules` ni `chain/blockchain-data` : ils se réinstallent (section 5). |
| Repartir d'une blockchain vide | Arrêter le nœud, `npm run node:reset`, puis redéployer et republier les rôles (voir [BLOCKCHAIN_SETUP.md](BLOCKCHAIN_SETUP.md)). |

---

## 11. Sécurité des données

- `db.sqlite3` et `private_documents/` contiennent des **comptes et des justificatifs personnels** : ne les partagez pas (ils sont exclus par `.gitignore`).
- `.venv`, `chain/node_modules` et `chain/blockchain-data` sont propres à chaque machine et ne doivent pas être transmis.
- Les comptes MetaMask de test n'ont aucune valeur et ne doivent servir que sur le réseau local.

---



---

**Documents complémentaires :** [BLOCKCHAIN_SETUP.md](BLOCKCHAIN_SETUP.md) (contrat, nœud, déploiement) · [VERIFICATION.md](VERIFICATION.md) (vérifications réalisées).
