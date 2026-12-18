# Configuration du contrat PasseportVehicule

## Contrat intégré

L'application utilise le contrat `contracts/PasseportVehicule.sol` (Solidity 0.8.34). Le contrat administre les rôles, inscrit les VIN hachés, conserve l'empreinte globale des passeports, ajoute les empreintes des événements et gère la cession à double signature.

Rôles EVM :

| Id | Rôle | Publié par AutoProof |
|---|---|---|
| 1 | Proprietaire | Non : conservé pour compatibilité, il n'est plus exigé par le contrat. La propriété est portée par le passeport lui-même. |
| 2 | Garage | Oui |
| 3 | Assureur | Oui |
| 4 | CentreControle | Oui |
| 5 | ConstructeurImportateur | Oui |

L'administrateur du contrat est le portefeuille qui l'a déployé ; ce n'est pas un rôle de la liste.

Droits sur le contrat :

- **Création d'un passeport** : constructeur (véhicule neuf, propriétaire facultatif) ou garage agréé (véhicule en circulation, propriétaire obligatoire).
- **Entretien, réparation, remplacement de pièce, relevé kilométrique (« Autre »)** : garage.
- **Contrôle technique** : centre de contrôle.
- **Sinistre (« Accident »)** : assureur.
- **Exportation** : refusée par ce contrat.
- **Cession** : demandée par le propriétaire actuel, acceptée par le nouveau propriétaire sous 7 jours. Aucun rôle n'est exigé pour l'un ou l'autre.

La validation d'une organisation et les partages de consultation restent dans la base Django : le contrat n'a pas de fonction pour ces autorisations. Un garage agréé (organisation validée) peut déclarer des interventions et modifier la fiche de n'importe quel véhicule certifié, sans partage. Pour les centres de contrôle et les assureurs, Django exige en plus un partage valide (ou l'enregistrement du véhicule par le professionnel) avant qu'ils déclarent un événement. Les informations personnelles, descriptions et documents restent hors chaîne. L'application calcule les empreintes en SHA-256 ; le contrat les reçoit comme `bytes32`.

## Nœud local persistant (Ganache)

`npm run node` lance un nœud **Ganache** qui enregistre la blockchain dans `chain/blockchain-data/`. Contrat, rôles, passeports et interventions sont conservés quand le terminal est fermé ou le PC redémarré : relancez simplement `npm run node`, **sans redéployer**. Le nœud utilise le même port (8545), le même chain ID (31337) et les mêmes comptes de test que Hardhat.

- Le nœud indique au démarrage s'il reprend une blockchain existante (« Ne redéployez pas le contrat ») ou s'il en crée une vide (« lancez npm run deploy:local »).
- Arrêtez-le avec **Ctrl+C**.
- Pour repartir de zéro : arrêter le nœud, `npm run node:reset`, puis suivre « Après un redéploiement » plus bas.
- L'ancien nœud Hardhat en mémoire reste disponible avec `npm run node:hardhat`.
- Le contrat est compilé pour l'EVM `shanghai`, la plus récente que Ganache prend en charge (voir `chain/hardhat.config.js`).

## Premier déploiement

Depuis le terminal VS Code, à la racine du projet (dossier contenant `manage.py`) :

1. `cd chain`, puis installer les dépendances si nécessaire : `npm install`.
2. Compiler le contrat : `npm run compile`.
3. Dans un terminal, lancer le nœud : `npm run node`.
4. Dans un autre terminal (dossier `chain`), lancer `npm run deploy:local` **uniquement si le nœud annonce une blockchain vide**. Copier les deux valeurs affichées : l'adresse `PasseportVehicule` et l'adresse de l'administrateur.
5. Dans MetaMask, ajouter le réseau local `http://127.0.0.1:8545`, chain ID `31337`, puis importer le premier compte de test affiché par Hardhat. N'utilisez ce compte et sa clé que sur ce réseau local.
6. À la racine, copier `config.local.example.ps1` vers `config.local.ps1` et y renseigner `BLOCKCHAIN_CONTRACT_ADDRESS` et `BLOCKCHAIN_ADMIN_ADDRESS` avec les valeurs affichées.
7. Lancer `.\demarrer_django.ps1` : le script charge `config.local.ps1`, vérifie le projet et démarre Django. Appliquer les migrations au préalable si besoin : `.\.venv\Scripts\python.exe manage.py migrate`.
8. Lier au compte administrateur Django le portefeuille MetaMask qui a déployé le contrat. Valider les organisations professionnelles, puis publier leurs rôles depuis « Gestion des utilisateurs ».

Les garages, centres de contrôle, assureurs et propriétaires signent eux-mêmes leurs transactions dans MetaMask ; Django ne détient aucune clé privée.

## Après un redéploiement

Ne concerne que `npm run node:reset` ou l'ancien nœud Hardhat (`npm run node:hardhat`), qui repartent avec un état blockchain vide. Dans MetaMask, effacez aussi les données d'activité de chaque compte (Paramètres → Avancé). Recopiez l'adresse du contrat et l'adresse administrateur dans `config.local.ps1`, puis relancez Django. Il faut republier les rôles sur ce nouveau contrat. Les transactions et passeports de l'ancien nœud ne sont pas transférés : un garage ou un constructeur peut ré-inscrire un passeport via « Restaurer le passeport blockchain » sur la fiche du parc.
