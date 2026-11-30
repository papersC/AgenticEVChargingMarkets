require("@nomicfoundation/hardhat-ethers");
module.exports = {
  solidity: { version: "0.8.24", settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun" } },
  networks: { hardhat: { hardfork: "cancun", initialBaseFeePerGas: 0 } },
};
