// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// @title Token-style reference market (after the certification mechanism of Zhao et al.)
/// @notice An oracle registers the energy type of each station. Every session is one
///         on-chain purchase; low-carbon energy mints certificate tokens to the buyer.
contract LowCarbonToken {
    address public immutable oracle;
    mapping(bytes32 => uint8) public stationType;   // 1 renewable, 2 mixed, 3 fossil
    mapping(address => uint256) public balanceOf;   // tokens in Wh of low-carbon energy
    mapping(bytes32 => bool) public purchased;
    uint256 public totalSupply;
    uint256 public nPurchases;

    event Purchase(uint256 indexed id, bytes32 indexed station, bytes32 sid, uint64 wh, uint8 etype);
    event Minted(address indexed to, uint256 amount);

    constructor(address oracle_) { oracle = oracle_; }

    function registerStation(bytes32 station, uint8 etype) external {
        require(msg.sender == oracle, "oracle");
        require(etype >= 1 && etype <= 3, "type");
        stationType[station] = etype;
    }

    function purchase(bytes32 station, bytes32 sid, uint64 wh) external returns (uint256 id) {
        uint8 t = stationType[station];
        require(t != 0, "unknown station");
        require(!purchased[sid], "duplicate");
        purchased[sid] = true;
        id = nPurchases++;
        if (t == 1) {
            balanceOf[msg.sender] += wh;
            totalSupply += wh;
            emit Minted(msg.sender, wh);
        }
        emit Purchase(id, station, sid, wh, t);
    }
}
