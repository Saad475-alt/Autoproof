const assert = require('node:assert/strict');
const { ethers } = require('hardhat');

describe('PasseportVehicule : parcours sur EVM locale', function () {
  let contrat, admin, fabricant, proprietaire, acheteur, garage, nonHabilite, id, hashInitial;

  beforeEach(async function () {
    [admin, fabricant, proprietaire, acheteur, garage, nonHabilite] = await ethers.getSigners();
    contrat = await (await ethers.getContractFactory('PasseportVehicule')).deploy();
    await contrat.waitForDeployment();
    id = ethers.sha256(ethers.toUtf8Bytes('VF123456789012345'));
    hashInitial = ethers.id('identite du vehicule');
    await (await contrat.definirRole(fabricant.address, 5, true)).wait();
    // Aucun role Proprietaire n'est publie : la propriete est portee par le passeport.
    await (await contrat.definirRole(garage.address, 2, true)).wait();
  });

  async function enregistrer() {
    await (await contrat.connect(fabricant).enregistrerVehicule(id, proprietaire.address, hashInitial, 10000)).wait();
  }

  it('interdit la creation a un compte sans role et enregistre un passeport unique', async function () {
    await assert.rejects(() => contrat.connect(nonHabilite).enregistrerVehicule(id, proprietaire.address, hashInitial, 10000));
    await enregistrer();
    const car = await contrat.recupererVehicule(id);
    assert.equal(car[0], proprietaire.address);
    assert.equal(car[4], 10000n);
    assert.equal(await contrat.nombreEvenements(id), 1n);
    await assert.rejects(() => contrat.connect(fabricant).enregistrerVehicule(id, proprietaire.address, hashInitial, 10000));
  });

  it('autorise un garage et bloque le recul du compteur', async function () {
    await enregistrer();
    const nouvelleEmpreinte = ethers.id('passeport modifie');
    await (await contrat.connect(garage).ajouterEvenement(
      id, 1, ethers.id('vidange'), ethers.ZeroHash, 15000, nouvelleEmpreinte)).wait();
    assert.equal((await contrat.recupererVehicule(id))[4], 15000n);
    assert.equal(await contrat.verifierEmpreinteVehicule(id, nouvelleEmpreinte), true);
    await assert.rejects(() => contrat.connect(garage).ajouterEvenement(
      id, 1, ethers.id('vidange 2'), ethers.ZeroHash, 12000, ethers.id('nouveau hash')));
    await assert.rejects(() => contrat.connect(nonHabilite).ajouterEvenement(
      id, 1, ethers.id('faux'), ethers.ZeroHash, 20000, ethers.id('faux global')));
  });

  it('exige la double signature pour un transfert et met a jour le proprietaire', async function () {
    await enregistrer();
    const hashCession = ethers.id('acte cession');
    const hashFinal = ethers.id('etat apres cession');
    await assert.rejects(() => contrat.connect(nonHabilite).demanderTransfert(id, acheteur.address, hashCession, hashFinal));
    await (await contrat.connect(proprietaire).demanderTransfert(id, acheteur.address, hashCession, hashFinal)).wait();
    await assert.rejects(() => contrat.connect(nonHabilite).accepterTransfert(id));
    await (await contrat.connect(acheteur).accepterTransfert(id)).wait();
    const voiture = await contrat.recupererVehicule(id);
    assert.equal(voiture[0], acheteur.address);
    assert.equal(voiture[1], hashFinal);
    assert.equal(voiture[5], ethers.ZeroAddress);
    assert.equal(await contrat.nombreEvenements(id), 2n);
  });

  it('refuse de transferer vers soi-meme ou vers l adresse nulle', async function () {
    await enregistrer();
    await assert.rejects(() => contrat.connect(proprietaire).demanderTransfert(
      id, proprietaire.address, ethers.id('acte'), ethers.id('etat')));
    await assert.rejects(() => contrat.connect(proprietaire).demanderTransfert(
      id, ethers.ZeroAddress, ethers.id('acte'), ethers.id('etat')));
  });

  it('permet d annuler une demande de transfert', async function () {
    await enregistrer();
    await (await contrat.connect(proprietaire).demanderTransfert(
      id, acheteur.address, ethers.id('acte'), ethers.id('etat final'))).wait();
    await (await contrat.connect(proprietaire).annulerTransfert(id)).wait();
    assert.equal((await contrat.recupererVehicule(id))[5], ethers.ZeroAddress);
  });
});
