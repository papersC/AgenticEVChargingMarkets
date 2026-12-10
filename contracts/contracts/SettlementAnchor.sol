// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// @title Merkle-batched settlement anchor for the agentic EV charging market
/// @notice Leaves are SHA-256 digests of canonical session records. An odd tree
///         level is padded by duplicating its last node, matching the Python
///         simulator (src/evmarket/ledger.py).
contract SettlementAnchor {
    bytes32 public head;
    uint256 public nBatches;
    address public immutable certifier;          // secp256k1 key of the carbon certifier
    mapping(uint256 => bytes32) public roots;
    mapping(bytes32 => bool) public seen;         // session identifiers (uniqueness mode)

    event BatchAnchored(uint256 indexed id, bytes32 root, uint32 n, bytes32 head);
    event SingleAnchored(uint256 indexed id, bytes32 leaf, bytes32 head);
    event ScheduleLogged(uint256 indexed id, bytes32 digest, uint32 nEvents);

    constructor(address certifier_) {
        certifier = certifier_;
    }

    function _append(bytes32 root, uint32 n) internal returns (uint256 id) {
        id = nBatches++;
        roots[id] = root;
        head = keccak256(abi.encode(head, root, n));
        emit BatchAnchored(id, root, n, head);
    }

    function _merkle(bytes32[] calldata leaves) internal pure returns (bytes32) {
        uint256 len = leaves.length;
        require(len > 0, "empty");
        bytes32[] memory level = new bytes32[](len);
        for (uint256 i = 0; i < len; i++) level[i] = leaves[i];
        while (len > 1) {
            uint256 m = (len + 1) / 2;
            for (uint256 i = 0; i < m; i++) {
                bytes32 a = level[2 * i];
                bytes32 b = (2 * i + 1 < len) ? level[2 * i + 1] : a;
                level[i] = sha256(abi.encodePacked(a, b));
            }
            len = m;
        }
        return level[0];
    }

    /// EIP-191 personal-sign digest of a 32-byte message.
    function _ethHash(bytes32 m) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", m));
    }

    function _signer(bytes32 m, bytes calldata sig) internal pure returns (address) {
        require(sig.length == 65, "siglen");
        bytes32 r = bytes32(sig[0:32]);
        bytes32 s = bytes32(sig[32:64]);
        uint8 v = uint8(sig[64]);
        return ecrecover(_ethHash(m), v, r, s);
    }

    /// Root-only variant: root computed off chain.
    function anchorRoot(bytes32 root, uint32 n) external returns (uint256) {
        return _append(root, n);
    }

    /// Leaves variant: all leaves as calldata, root recomputed with the SHA-256 precompile.
    function anchorLeaves(bytes32[] calldata leaves) external returns (uint256) {
        return _append(_merkle(leaves), uint32(leaves.length));
    }

    /// Uniqueness variant: leaves variant plus on-chain duplicate rejection (G4).
    function anchorLeavesUnique(bytes32[] calldata leaves, bytes32[] calldata sids)
        external returns (uint256)
    {
        require(leaves.length == sids.length, "len");
        for (uint256 i = 0; i < sids.length; i++) {
            require(!seen[sids[i]], "duplicate");
            seen[sids[i]] = true;
        }
        return _append(_merkle(leaves), uint32(leaves.length));
    }

    /// Batch attestation: the certifier signs the Merkle root of the batch.
    function anchorLeavesAttested(bytes32[] calldata leaves, bytes calldata sig)
        external returns (uint256)
    {
        bytes32 root = _merkle(leaves);
        require(_signer(root, sig) == certifier, "bad attestation");
        return _append(root, uint32(leaves.length));
    }

    /// Signed claims: the certifier signs every receipt digest.
    function anchorLeavesSigned(bytes32[] calldata leaves, bytes[] calldata sigs)
        external returns (uint256)
    {
        require(leaves.length == sigs.length, "len");
        for (uint256 i = 0; i < leaves.length; i++) {
            require(_signer(leaves[i], sigs[i]) == certifier, "bad claim signature");
        }
        return _append(_merkle(leaves), uint32(leaves.length));
    }

    /// One receipt anchored without a tree (per-session settlement baselines).
    function anchorSingle(bytes32 leaf) external returns (uint256 id) {
        id = nBatches++;
        roots[id] = leaf;
        head = keccak256(abi.encode(head, leaf, uint32(1)));
        emit SingleAnchored(id, leaf, head);
    }

    /// Event-triggered schedule logging (Egunjobi-style baseline).
    function logSchedule(bytes32 digest, uint32 nEvents) external returns (uint256 id) {
        id = nBatches++;
        roots[id] = digest;
        head = keccak256(abi.encode(head, digest, nEvents));
        emit ScheduleLogged(id, digest, nEvents);
    }

    function _member(uint256 id, bytes32 leaf, bytes32[] calldata proof, uint256 index)
        internal view returns (bool)
    {
        bytes32 h = leaf;
        for (uint256 i = 0; i < proof.length; i++) {
            h = (index & 1 == 1) ? sha256(abi.encodePacked(proof[i], h))
                                 : sha256(abi.encodePacked(h, proof[i]));
            index >>= 1;
        }
        return h == roots[id];
    }

    /// Merkle membership of a receipt against an anchored root (G2).
    function verify(uint256 id, bytes32 leaf, bytes32[] calldata proof, uint256 index)
        external view returns (bool)
    {
        return _member(id, leaf, proof, index);
    }

    /// Dispute check: membership plus the certifier signature over the receipt.
    function disputeClaim(uint256 id, bytes32 leaf, bytes32[] calldata proof, uint256 index,
                          bytes calldata sig) external view returns (bool)
    {
        return _member(id, leaf, proof, index) && _signer(leaf, sig) == certifier;
    }
}
