// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import "./SettlementAnchor.sol";

/// Signature-based carbon claims for the settlement anchor. The certifier of the
/// generation mix signs with secp256k1, which makes every claim publicly verifiable.
contract SettlementAnchorSig is SettlementAnchor {
    address public immutable certifier;
    uint256 private constant HALF_N =
        0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0;

    constructor(address c) {
        certifier = c;
    }

    function _recover(bytes32 digest, bytes calldata sigs, uint256 k) internal pure returns (address) {
        bytes32 r;
        bytes32 s;
        uint8 v;
        assembly {
            let p := add(sigs.offset, mul(k, 65))
            r := calldataload(p)
            s := calldataload(add(p, 32))
            v := byte(0, calldataload(add(p, 64)))
        }
        require(uint256(s) <= HALF_N, "s");
        return ecrecover(digest, v, r, s);
    }

    /// Variant A: one certifier signature over the batch root (batch attestation).
    function anchorLeavesAttested(bytes32[] calldata leaves, bytes calldata sig)
        external returns (uint256)
    {
        require(sig.length == 65, "sig");
        bytes32 root = _merkle(leaves);
        bytes32 digest = keccak256(abi.encode(address(this), root, uint32(leaves.length)));
        require(_recover(digest, sig, 0) == certifier, "attest");
        return _append(root, uint32(leaves.length));
    }

    /// Variant S: one certifier signature per receipt, checked before anchoring.
    function anchorLeavesSigned(bytes32[] calldata leaves, bytes calldata sigs)
        external returns (uint256)
    {
        require(sigs.length == 65 * leaves.length, "sig");
        for (uint256 i = 0; i < leaves.length; i++) {
            require(_recover(leaves[i], sigs, i) == certifier, "claim");
        }
        return _append(_merkle(leaves), uint32(leaves.length));
    }

    /// Dispute-time check: membership of a receipt and the certifier signature on it.
    function verifyClaim(uint256 id, bytes32 leaf, bytes32[] calldata proof, uint256 index,
        bytes calldata sig) external view returns (bool)
    {
        if (sig.length != 65 || _recover(leaf, sig, 0) != certifier) return false;
        bytes32 h = leaf;
        for (uint256 i = 0; i < proof.length; i++) {
            h = (index & 1 == 1) ? sha256(abi.encodePacked(proof[i], h))
                                 : sha256(abi.encodePacked(h, proof[i]));
            index >>= 1;
        }
        return h == roots[id];
    }
}
