const { expect } = require("chai");
const { ethers } = require("hardhat");

describe("AccessRegistry", function () {
  async function deploy() {
    const [owner, grantee, stranger] = await ethers.getSigners();
    const Registry = await ethers.getContractFactory("AccessRegistry");
    const registry = await Registry.deploy();
    await registry.waitForDeployment();
    return { registry, owner, grantee, stranger };
  }

  function parseLogs(registry, receipt) {
    return receipt.logs
      .map((log) => {
        try {
          return registry.interface.parseLog(log);
        } catch {
          return null;
        }
      })
      .filter(Boolean);
  }

  it("registerResource + grantAccess + hasGrant + revoke", async function () {
    const { registry, owner, grantee, stranger } = await deploy();
    const resourceId = ethers.id("record-1");
    const dataHash = ethers.id("cid-hash");
    const commitment = ethers.id("acl-commitment");

    await expect(registry.connect(owner).registerResource(resourceId, dataHash, "bafy-demo"))
      .to.emit(registry, "ResourceRegistered");

    await expect(registry.connect(owner).grantAccess(resourceId, grantee.address, commitment))
      .to.emit(registry, "AccessGrantSet");

    expect(await registry.hasGrant(resourceId, grantee.address)).to.equal(true);
    expect(await registry.hasGrant(resourceId, stranger.address)).to.equal(false);

    await expect(registry.connect(stranger).grantAccess(resourceId, stranger.address, commitment))
      .to.be.revertedWith("Not resource owner");

    await expect(registry.connect(owner).revokeAccess(resourceId, grantee.address))
      .to.emit(registry, "AccessRevoked");
    expect(await registry.hasGrant(resourceId, grantee.address)).to.equal(false);
  });

  it("tryAccess emits AccessGranted for a valid grantee proof", async function () {
    const { registry, owner, grantee } = await deploy();
    const resourceId = ethers.id("record-prove");
    const dataHash = ethers.id("cid-hash-2");
    const commitment = ethers.id("prove-commitment");

    await registry.connect(owner).registerResource(resourceId, dataHash, "bafy-prove");
    await registry.connect(owner).grantAccess(resourceId, grantee.address, commitment);

    const tx = await registry.connect(grantee).requestChallenge(resourceId);
    const receipt = await tx.wait();
    const issued = parseLogs(registry, receipt).find((parsed) => parsed.name === "ChallengeIssued");
    expect(issued).to.not.equal(undefined);
    const nonce = issued.args.nonce;
    const response = ethers.solidityPackedKeccak256(["bytes32", "bytes32"], [commitment, nonce]);

    await expect(registry.connect(grantee).tryAccess(resourceId, response))
      .to.emit(registry, "AccessGranted");
  });

  it("tryAccess emits AccessDenied for unauthorized callers (no revert)", async function () {
    const { registry, owner, grantee, stranger } = await deploy();
    const resourceId = ethers.id("record-deny");
    const dataHash = ethers.id("cid-hash-3");
    const commitment = ethers.id("deny-commitment");

    await registry.connect(owner).registerResource(resourceId, dataHash, "bafy-deny");
    await registry.connect(owner).grantAccess(resourceId, grantee.address, commitment);

    await registry.connect(stranger).requestChallenge(resourceId);
    await expect(registry.connect(stranger).tryAccess(resourceId, ethers.id("wrong")))
      .to.emit(registry, "AccessDenied")
      .and.not.to.emit(registry, "AccessGranted");
  });
});
