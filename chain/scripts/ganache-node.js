// Nœud Ethereum local persistant (Ganache) pour AutoProof.
// La blockchain est enregistrée dans chain/blockchain-data : elle survit à la
// fermeture du terminal et au redémarrage du PC. `npm run node:reset` la vide.
const fs = require("fs");
const path = require("path");

// Le serveur HTTP natif de Ganache n'existe pas pour cette version de Node : on utilise
// directement celui de Node.js, et on masque l'avertissement sans conséquence qu'il affiche.
process.env.UWS_USE_FALLBACK = "1";
const consoleOrigine = { log: console.log, warn: console.warn };
console.log = console.warn = () => {};
const ganache = require("ganache");

const DOSSIER = process.env.GANACHE_DATA
  ? path.resolve(process.env.GANACHE_DATA)
  : path.join(__dirname, "..", "blockchain-data");
const PORT = Number(process.env.GANACHE_PORT || 8545);
// Même phrase que Hardhat : mêmes 20 comptes de test (0xf39F… administrateur, etc.).
// Comptes publics de test uniquement, à n'utiliser que sur ce réseau local.
const MNEMONIQUE = "test test test test test test test test test test test junk";

const existait = fs.existsSync(DOSSIER) && fs.readdirSync(DOSSIER).length > 0;
fs.mkdirSync(DOSSIER, { recursive: true });

const server = ganache.server({
  chain: { chainId: 31337, networkId: 31337, hardfork: "shanghai" },
  wallet: { mnemonic: MNEMONIQUE, totalAccounts: 20, defaultBalance: 10000 },
  database: { dbPath: DOSSIER },
  miner: { blockGasLimit: 30000000 },
  logging: { quiet: true },
});
Object.assign(console, consoleOrigine);

server.listen(PORT, "127.0.0.1", async (err) => {
  if (err) {
    console.error(`Impossible de démarrer sur le port ${PORT} :`, err.message);
    console.error("Un autre nœud (Hardhat ?) utilise peut-être déjà ce port.");
    process.exit(1);
  }
  const provider = server.provider;
  const bloc = parseInt(await provider.request({ method: "eth_blockNumber", params: [] }), 16);
  const comptes = await provider.request({ method: "eth_accounts", params: [] });
  console.log(`Nœud Ganache prêt sur http://127.0.0.1:${PORT} (chain ID 31337)`);
  console.log(`Données : ${DOSSIER}`);
  console.log(existait
    ? `Blockchain reprise au bloc ${bloc}. Ne redéployez pas le contrat.`
    : "Nouvelle blockchain vide : lancez maintenant « npm run deploy:local ».");
  console.log(`Administrateur (compte 0) : ${comptes[0]}`);
  console.log("Ctrl+C pour arrêter proprement (les données sont conservées).");
});

let arret = false;
async function arreter() {
  if (arret) return;
  arret = true;
  console.log("\nArrêt du nœud, enregistrement des données...");
  try { await server.close(); } catch (_) { /* déjà fermé */ }
  process.exit(0);
}
process.on("SIGINT", arreter);
process.on("SIGTERM", arreter);
process.on("SIGHUP", arreter);

process.on("uncaughtException", (error) => {
  if (String(error && (error.cause || error)).includes("LOCK")) {
    console.error("Le dossier de la blockchain est déjà utilisé : un autre nœud « npm run node » tourne encore.");
    console.error("Fermez-le (Ctrl+C dans son terminal) puis relancez.");
  } else {
    console.error(error);
  }
  process.exit(1);
});
