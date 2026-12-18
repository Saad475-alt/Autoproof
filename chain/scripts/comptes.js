// Affiche les 20 comptes de test du nœud local (mêmes que Hardhat) avec leur clé privée,
// pour les importer dans MetaMask. Ces clés sont PUBLIQUES (connues de tous) :
// ne les utilisez que sur le réseau local 31337, jamais sur un vrai réseau.
const { HDNodeWallet, Mnemonic } = require("ethers");

const MNEMONIQUE = "test test test test test test test test test test test junk";
const graine = Mnemonic.fromPhrase(MNEMONIQUE);

console.log("Comptes de test du réseau local (chain ID 31337)\n");
for (let i = 0; i < 20; i++) {
  const compte = HDNodeWallet.fromMnemonic(graine, `m/44'/60'/0'/0/${i}`);
  console.log(`Compte ${String(i).padStart(2)} : ${compte.address}`);
  console.log(`  clé privée : ${compte.privateKey}\n`);
}
console.log("ATTENTION : clés publiques de test, réseau local uniquement.");
