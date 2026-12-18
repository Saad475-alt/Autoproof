const { ethers } = require("hardhat");

async function main() {
  const [administrator] = await ethers.getSigners();
  const Registry = await ethers.getContractFactory("PasseportVehicule");
  const registry = await Registry.deploy();
  await registry.waitForDeployment();
  console.log(`Administrateur du contrat: ${administrator.address}`);
  console.log(`PasseportVehicule: ${await registry.getAddress()}`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
