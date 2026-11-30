require("@nomicfoundation/hardhat-ethers");
// Same compiler settings as code/v4/hardhat.config.js. EVM_VERSION can be overridden
// only if the Besu fork has to differ from Cancun (it did not; see README).
module.exports = {
  solidity: {
    version: "0.8.24",
    settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: process.env.EVM_VERSION || "cancun" },
  },
};
