// Efface la blockchain locale enregistrée par `npm run node` (Ganache).
// Arrêtez le nœud avant de lancer cette commande.
const fs = require("fs");
const path = require("path");

const DOSSIER = path.join(__dirname, "..", "blockchain-data");
if (fs.existsSync(DOSSIER)) {
  fs.rmSync(DOSSIER, { recursive: true, force: true });
  console.log(`Blockchain locale effacée : ${DOSSIER}`);
} else {
  console.log("Aucune blockchain locale enregistrée.");
}
console.log("Prochaines étapes : npm run node, puis npm run deploy:local.");
