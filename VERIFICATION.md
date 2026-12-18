# Vérifications effectuées sur le code livré

**Sources fusionnées :** `blockchaincars.zip` (application Django / contrat) et `blockchain car (1).zip` (fonctionnalités métier et design).

- `manage.py check` : **OK**.
- `manage.py makemigrations --check --dry-run` : **aucune migration manquante**.
- `manage.py test` : **47 tests OK** (gestionUtilisateur et voitures) : droits et rôles, publication des rôles en lot, création de passeport par constructeur ou garage, refus du centre de contrôle, fiches, partages temporaires et leur expiration, partage exigé pour déclarer un événement, QR, statuts, cession à deux signatures sans rôle propriétaire (reçu Ethereum simulé), protection des informations privées.
- `hardhat test --no-compile` : **5 tests OK** sur le contrat recompilé : création unique et rôles, kilomètres non décroissants, cession à double signature sans rôle propriétaire, refus d'un transfert invalide, annulation.
- Vérification des sélecteurs ABI codés en dur (création, événement, rôle) : **correspondent aux fonctions du contrat**.

**Non effectué ici :** tests dans un vrai navigateur avec MetaMask, lancement continu du serveur Django et audit de sécurité pour la production. Le README donne la procédure complète de démonstration locale.

Le dépôt n'inclut ni les bases SQLite (données privées), ni `private_documents/`, ni `.venv`, ni `node_modules` (voir `.gitignore`). Il inclut les sources, les migrations, les scripts d'installation, les tests et les artefacts compilés du contrat.
