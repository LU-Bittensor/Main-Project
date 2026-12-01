#!/usr/bin/env python3
"""
Compile and deploy AccessRegistry.sol to Subtensor EVM (or local Hardhat).

Usage:
    export RPC_URL=https://test.chain.opentensor.ai
    export CHAIN_ID=945
    export OWNER_PRIVATE_KEY=0x...   # funded H160 key on that chain
    python deploy_access_registry.py

Outputs (under DEPLOYMENT_DIR, default: this directory):
    deployment.json   — address, chain_id, rpc, abi, tx hash
    deployment.exports.sh — shell exports for CONTRACT_ADDRESS / ACCESS_REGISTRY
"""

from __future__ import annotations

import binascii
import json
import os
import sys
from pathlib import Path

from web3 import Web3

try:
    from web3.middleware import ExtraDataToPOAMiddleware
except ImportError:  # web3<7
    from web3.middleware import geth_poa_middleware as ExtraDataToPOAMiddleware  # type: ignore

ROOT = Path(__file__).resolve().parent
CONTRACTS = ROOT.parent / "contracts"
SOL_PATH = CONTRACTS / "AccessRegistry.sol"


def _deployment_dir() -> Path:
    raw = os.getenv("DEPLOYMENT_DIR", "").strip()
    path = Path(raw).expanduser().resolve() if raw else ROOT
    path.mkdir(parents=True, exist_ok=True)
    return path


RPC_URL = os.getenv("RPC_URL", "https://test.chain.opentensor.ai")
CHAIN_ID = int(os.getenv("CHAIN_ID", "945"))


def _normalize_private_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    key = raw.strip().strip('"').strip("'")
    if not key:
        return None
    if not key.startswith(("0x", "0X")):
        key = "0x" + key
    return key


OWNER_PRIVATE_KEY = _normalize_private_key(os.getenv("OWNER_PRIVATE_KEY"))
SOLC_VERSION = os.getenv("SOLC_VERSION", "0.8.20")


def compile_contract() -> tuple[str, str, list]:
    try:
        from solcx import compile_source, install_solc, set_solc_version
    except ImportError as exc:
        raise SystemExit(
            "py-solc-x is required. Install with:\n"
            "  pip install 'py-solc-x>=2.0.0'\n"
            f"({exc})"
        ) from exc

    source = SOL_PATH.read_text()
    print(f"Compiling {SOL_PATH.name} with solc {SOLC_VERSION}...")
    install_solc(SOLC_VERSION)
    set_solc_version(SOLC_VERSION)
    compiled = compile_source(
        source,
        output_values=["abi", "bin", "bin-runtime"],
        solc_version=SOLC_VERSION,
    )
    # Key looks like "<stdin>:AccessRegistry"
    contract_id, interface = next(
        (k, v) for k, v in compiled.items() if k.endswith(":AccessRegistry")
    )
    bytecode = interface["bin"]
    runtime = interface.get("bin-runtime") or ""
    abi = interface["abi"]
    if not bytecode:
        raise RuntimeError(f"Empty bytecode for {contract_id}")
    print(f"Compiled {contract_id} ({len(bytecode) // 2} bytes bytecode)")
    return bytecode, runtime, abi


def get_w3() -> Web3:
    w3 = Web3(Web3.HTTPProvider(RPC_URL))
    if CHAIN_ID in (945, 964) and ExtraDataToPOAMiddleware is not None:
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    if not w3.is_connected():
        raise ConnectionError(f"Cannot connect to EVM RPC {RPC_URL}")
    return w3


def deploy(bytecode: str, abi: list, *, deployed_bytecode: str = "") -> dict:
    if not OWNER_PRIVATE_KEY:
        raise SystemExit(
            "OWNER_PRIVATE_KEY is required (funded H160 private key on the target chain).\n"
            "Example: export OWNER_PRIVATE_KEY=0x..."
        )

    w3 = get_w3()
    try:
        account = w3.eth.account.from_key(OWNER_PRIVATE_KEY)
    except (ValueError, binascii.Error) as error:
        raise SystemExit(
            "OWNER_PRIVATE_KEY is not a valid hex EVM private key "
            "(need 0x + 64 hex digits). Mnemonics/SS58 coldkeys will not work.\n"
            f"Parser error: {error}"
        ) from error
    balance = w3.eth.get_balance(account.address)
    print(f"Deployer: {account.address}")
    print(f"Balance:  {w3.from_wei(balance, 'ether')} ETH/TAO-EVM")
    print(f"RPC:      {RPC_URL}")
    print(f"Chain ID: {CHAIN_ID}")

    if balance == 0:
        raise SystemExit(
            "Deployer balance is zero. Fund this address on the target EVM chain first.\n"
            f"  chain {CHAIN_ID} address {account.address}"
        )

    contract = w3.eth.contract(abi=abi, bytecode=bytecode)
    # AccessRegistry has an empty constructor. Large DH_P constant makes creation
    # ~3M gas on Subtensor EVM — hardcoded 2.5M OOGs (see failed 0x8a94c1f0...).
    ctor = contract.constructor()
    estimate = w3.eth.estimate_gas(
        ctor.build_transaction(
            {
                "from": account.address,
                "nonce": w3.eth.get_transaction_count(account.address),
                "chainId": CHAIN_ID,
            }
        )
    )
    gas_limit = max(int(estimate * 1.25), estimate + 200_000)
    print(f"Gas estimate: {estimate} → limit {gas_limit}")
    tx = ctor.build_transaction(
        {
            "from": account.address,
            "nonce": w3.eth.get_transaction_count(account.address),
            "gas": gas_limit,
            "gasPrice": w3.eth.gas_price,
            "chainId": CHAIN_ID,
        }
    )
    signed = w3.eth.account.sign_transaction(tx, OWNER_PRIVATE_KEY)
    raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    tx_hash = w3.eth.send_raw_transaction(raw)
    print(f"Submitted deploy tx: {tx_hash.hex()}")
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=180)
    if receipt.status != 1:
        hint = ""
        if receipt.gasUsed >= tx.get("gas", 0):
            hint = " (likely out of gas — raise gas limit)"
        raise RuntimeError(
            f"Deploy failed: status={receipt.status} tx={tx_hash.hex()} "
            f"gasUsed={receipt.gasUsed}{hint}"
        )

    address = receipt.contractAddress
    print(f"Deployed AccessRegistry at {address}")

    payload = {
        "contract": "AccessRegistry",
        "address": Web3.to_checksum_address(address),
        "chain_id": CHAIN_ID,
        "rpc_url": RPC_URL,
        "deployer": account.address,
        "tx_hash": tx_hash.hex(),
        "block_number": receipt.blockNumber,
        "abi": abi,
    }
    if deployed_bytecode:
        payload["deployedBytecode"] = (
            deployed_bytecode if deployed_bytecode.startswith("0x") else "0x" + deployed_bytecode
        )
    out_dir = _deployment_dir()
    out_path = out_dir / "deployment.json"
    # Preserve faucet fields if a previous faucet deploy wrote them.
    if out_path.exists():
        try:
            previous = json.loads(out_path.read_text())
            for key in ("faucet_address", "faucet_abi"):
                if key in previous:
                    payload[key] = previous[key]
        except json.JSONDecodeError:
            pass
    out_path.write_text(json.dumps(payload, indent=2))
    exports_path = out_dir / "deployment.exports.sh"
    exports_path.write_text(
        "\n".join(
            [
                f"export CONTRACT_ADDRESS={payload['address']}",
                f"export ACCESS_REGISTRY={payload['address']}",
                f"export REGISTRY_ADDRESS={payload['address']}",
                f"export EVM_RPC_URL={RPC_URL}",
                f"export RPC_URL={RPC_URL}",
                f"export EVM_CHAIN_ID={CHAIN_ID}",
                f"export CHAIN_ID={CHAIN_ID}",
                f"export EVM_START_BLOCK={max(0, receipt.blockNumber - 1)}",
                "",
            ]
        )
    )

    print(f"Wrote {out_path}")
    print(f"Wrote {exports_path} (run: source {exports_path})")
    print()
    print("# Shell exports for client + validator:")
    print(f"export CONTRACT_ADDRESS={payload['address']}")
    print(f"export ACCESS_REGISTRY={payload['address']}")
    print(f"export EVM_RPC_URL={RPC_URL}")
    print(f"export RPC_URL={RPC_URL}")
    print(f"export EVM_CHAIN_ID={CHAIN_ID}")
    print(f"export CHAIN_ID={CHAIN_ID}")
    print(f"export EVM_START_BLOCK={max(0, receipt.blockNumber - 1)}")
    return payload


def main() -> int:
    if not SOL_PATH.exists():
        print(f"Missing {SOL_PATH}", file=sys.stderr)
        return 1
    bytecode, runtime, abi = compile_contract()
    deploy(bytecode, abi, deployed_bytecode=runtime)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
