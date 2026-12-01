// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * AccessRegistry (multi-grantee ACL)
 * ==================================
 * One contract for many EHR resources. Validators poll ONE address.
 *
 * - registerResource: metadata only (dataHash / dataCid); one resourceId = one record
 * - grantAccess: store opaque ACL commitment for (resourceId, grantee)
 * - requestChallenge + tryAccess: every access attempt emits AccessGranted or AccessDenied
 *
 * Document encryption is off-chain (client X25519 key-wrap of AES key K).
 * The commitment is an opaque bytes32; the contract does not interpret how it was derived.
 */
contract AccessRegistry {
    struct Resource {
        address owner;
        bytes32 dataHash;
        string dataCid;
        bool exists;
    }

    mapping(bytes32 => Resource) public resources;
    // resourceId => grantee => keccak256(...) ACL commitment (not a document key)
    mapping(bytes32 => mapping(address => bytes32)) public commitments;

    mapping(bytes32 => mapping(address => bytes32)) private pendingChallenge;
    mapping(bytes32 => mapping(address => uint256)) private challengeExpiry;

    uint256 public constant CHALLENGE_TTL = 5 minutes;

    event ResourceRegistered(
        bytes32 resourceId,
        address owner,
        bytes32 dataHash,
        string dataCid
    );

    event AccessGrantSet(
        bytes32 indexed resourceId,
        address indexed grantee,
        bytes32 dataHash
    );

    event AccessRevoked(
        bytes32 indexed resourceId,
        address indexed grantee
    );

    event ChallengeIssued(
        bytes32 indexed resourceId,
        address indexed requester,
        bytes32 nonce,
        uint256 expiry
    );

    event AccessGranted(
        bytes32 indexed resourceId,
        address indexed requester,
        bytes32 dataHash,
        uint256 grantedAt
    );

    event AccessDenied(
        bytes32 indexed resourceId,
        address indexed requester,
        uint256 deniedAt
    );

    modifier onlyResourceOwner(bytes32 resourceId) {
        require(resources[resourceId].exists, "Unknown resource");
        require(msg.sender == resources[resourceId].owner, "Not resource owner");
        _;
    }

    /**
     * Register or update resource metadata. First caller becomes owner.
     * Does NOT set any grantee commitment — use grantAccess.
     */
    function registerResource(
        bytes32 resourceId,
        bytes32 dataHash,
        string calldata dataCid
    ) external {
        require(resourceId != bytes32(0), "Empty resourceId");
        require(dataHash != bytes32(0), "Empty dataHash");

        Resource storage r = resources[resourceId];
        if (r.exists) {
            require(msg.sender == r.owner, "Not resource owner");
        } else {
            r.owner = msg.sender;
            r.exists = true;
        }

        r.dataHash = dataHash;
        r.dataCid = dataCid;

        emit ResourceRegistered(resourceId, r.owner, dataHash, dataCid);
    }

    /**
     * Owner authorizes grantee with an opaque ACL commitment.
     * Document keys stay off-chain (X25519 wrap); this only gates access.
     */
    function grantAccess(
        bytes32 resourceId,
        address grantee,
        bytes32 commitment
    ) external onlyResourceOwner(resourceId) {
        require(grantee != address(0), "Empty grantee");
        require(commitment != bytes32(0), "Empty commitment");

        commitments[resourceId][grantee] = commitment;

        emit AccessGrantSet(resourceId, grantee, resources[resourceId].dataHash);
    }

    function revokeAccess(bytes32 resourceId, address grantee) external onlyResourceOwner(resourceId) {
        require(grantee != address(0), "Empty grantee");
        delete commitments[resourceId][grantee];
        delete pendingChallenge[resourceId][grantee];
        delete challengeExpiry[resourceId][grantee];
        emit AccessRevoked(resourceId, grantee);
    }

    /**
     * Anyone may request a challenge for an existing resource.
     * Unauthorized callers still proceed to tryAccess → AccessDenied (auditable attempt).
     */
    function requestChallenge(bytes32 resourceId) external returns (bytes32 nonce) {
        require(resources[resourceId].exists, "Unknown resource");

        nonce = keccak256(
            abi.encodePacked(
                block.prevrandao,
                block.timestamp,
                msg.sender,
                resourceId,
                blockhash(block.number - 1)
            )
        );

        pendingChallenge[resourceId][msg.sender] = nonce;
        challengeExpiry[resourceId][msg.sender] = block.timestamp + CHALLENGE_TTL;

        emit ChallengeIssued(
            resourceId,
            msg.sender,
            nonce,
            challengeExpiry[resourceId][msg.sender]
        );
    }

    /**
     * Complete an access attempt. Always emits AccessGranted or AccessDenied
     * (does not revert on missing grant / bad proof / missing challenge).
     * response = keccak256(abi.encodePacked(commitment, nonce)) when the caller is granted.
     */
    function tryAccess(bytes32 resourceId, bytes32 response) public returns (bool granted) {
        if (!resources[resourceId].exists) {
            emit AccessDenied(resourceId, msg.sender, block.timestamp);
            return false;
        }

        bytes32 nonce = pendingChallenge[resourceId][msg.sender];
        uint256 expiry = challengeExpiry[resourceId][msg.sender];
        delete pendingChallenge[resourceId][msg.sender];
        delete challengeExpiry[resourceId][msg.sender];

        if (nonce == bytes32(0) || block.timestamp > expiry) {
            emit AccessDenied(resourceId, msg.sender, block.timestamp);
            return false;
        }

        bytes32 commitment = commitments[resourceId][msg.sender];
        if (commitment == bytes32(0)) {
            emit AccessDenied(resourceId, msg.sender, block.timestamp);
            return false;
        }

        bytes32 expected = keccak256(abi.encodePacked(commitment, nonce));
        granted = (response == expected);

        if (granted) {
            emit AccessGranted(
                resourceId,
                msg.sender,
                resources[resourceId].dataHash,
                block.timestamp
            );
        } else {
            emit AccessDenied(resourceId, msg.sender, block.timestamp);
        }
    }

    /// @dev Back-compat alias for tryAccess (same soft-fail semantics).
    function verifyAccess(bytes32 resourceId, bytes32 response) external returns (bool granted) {
        return tryAccess(resourceId, response);
    }

    function hasPendingChallenge(bytes32 resourceId, address user) external view returns (bool) {
        return pendingChallenge[resourceId][user] != bytes32(0)
            && block.timestamp <= challengeExpiry[resourceId][user];
    }

    function hasGrant(bytes32 resourceId, address grantee) external view returns (bool) {
        return commitments[resourceId][grantee] != bytes32(0);
    }
}
