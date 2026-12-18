require("@nomicfoundation/hardhat-ethers");

module.exports = {
  solidity: {
    version: "0.8.34",
    // Ganache (nœud local persistant) ne gère pas les EVM postérieures à Shanghai.
    settings: { evmVersion: "shanghai" },
  },
  paths: {
    root: "..",
    sources: "contracts",
    tests: "chain/test",
    cache: "chain/cache",
    artifacts: "chain/artifacts",
  },
  networks: {
    localhost: {
      url: "http://127.0.0.1:8545",
      chainId: 31337,
    },
  },
};
