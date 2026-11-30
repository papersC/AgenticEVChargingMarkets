// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// Minimal per-session low-carbon token used by the token-style baseline. An oracle
/// registers the energy type of each seller, and every purchase mints one token unit
/// per watt-hour bought from a registered low-carbon seller.
contract LowCarbonToken {
    address public immutable oracle;
    mapping(address => uint8) public energyType; // 0 none, 1 low-carbon
    mapping(address => uint256) public balanceOf;
    mapping(bytes32 => bool) public seen;
    uint256 public totalSupply;

    event TypeRegistered(address indexed seller, uint8 etype);
    event Purchased(bytes32 indexed sid, address indexed seller, address indexed buyer, uint256 wh, uint256 minted);

    constructor() {
        oracle = msg.sender;
    }

    function registerType(address seller, uint8 etype) external {
        require(msg.sender == oracle, "oracle");
        energyType[seller] = etype;
        emit TypeRegistered(seller, etype);
    }

    function purchase(bytes32 sid, address seller, address buyer, uint256 wh) external {
        require(!seen[sid], "duplicate");
        seen[sid] = true;
        uint256 minted = energyType[seller] == 1 ? wh : 0;
        if (minted > 0) {
            balanceOf[buyer] += minted;
            totalSupply += minted;
        }
        emit Purchased(sid, seller, buyer, wh, minted);
    }
}
