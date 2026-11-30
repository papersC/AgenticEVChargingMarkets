// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

/// Merkle-batched settlement anchor for the agentic EV charging market.
/// Leaves are SHA-256 digests of canonical session records. The tree pads an
/// odd level by duplicating its last node, matching the off-chain simulator.
contract SettlementAnchor {
    bytes32 public head;
    uint256 public nBatches;
    mapping(uint256 => bytes32) public roots;
    mapping(bytes32 => bool) public seen;

    event BatchAnchored(uint256 indexed id, bytes32 root, uint32 n, bytes32 head);
    event SingleAnchored(uint256 indexed id, bytes32 leaf, bytes32 head);
    event ScheduleLogged(uint256 indexed id, bytes32 digest, uint32 nEvents);

    function _append(bytes32 root, uint32 n) internal returns (uint256 id) {
        id = nBatches++;
        roots[id] = root;
        head = keccak256(abi.encode(head, root, n));
        emit BatchAnchored(id, root, n, head);
    }

    /// Variant R: root computed off chain.
    function anchorRoot(bytes32 root, uint32 n) external returns (uint256) {
        return _append(root, n);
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

    /// Variant L: all leaves sent as calldata, root recomputed on chain.
    function anchorLeaves(bytes32[] calldata leaves) external returns (uint256) {
        return _append(_merkle(leaves), uint32(leaves.length));
    }

    /// Variant U: variant L plus on-chain uniqueness of session identifiers (G4).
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

    /// Direct anchor of one receipt without a tree.
    function anchorSingle(bytes32 leaf) external returns (uint256 id) {
        id = nBatches++;
        roots[id] = leaf;
        head = keccak256(abi.encode(head, leaf, uint32(1)));
        emit SingleAnchored(id, leaf, head);
    }

    /// Event-triggered schedule logging used by the Egunjobi-style baseline.
    function logSchedule(bytes32 digest, uint32 nEvents) external returns (uint256 id) {
        id = nBatches++;
        roots[id] = digest;
        head = keccak256(abi.encode(head, digest, nEvents));
        emit ScheduleLogged(id, digest, nEvents);
    }

    /// Membership check of a receipt against an anchored root.
    function verify(uint256 id, bytes32 leaf, bytes32[] calldata proof, uint256 index)
        external view returns (bool)
    {
        bytes32 h = leaf;
        for (uint256 i = 0; i < proof.length; i++) {
            h = (index & 1 == 1) ? sha256(abi.encodePacked(proof[i], h))
                                 : sha256(abi.encodePacked(h, proof[i]));
            index >>= 1;
        }
        return h == roots[id];
    }
}
