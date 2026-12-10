require("@nomicfoundation/hardhat-ethers");
module.exports = {
  solidity: { version: "0.8.24", settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun" } },
  networks: {
    hardhat: { hardfork: "cancun", initialBaseFeePerGas: 0 },
    besu: { url: process.env.BESU_RPC || "http://127.0.0.1:8545", accounts: process.env.BESU_KEY ? [process.env.BESU_KEY] : [] },
  },
};
