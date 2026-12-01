#!/usr/bin/env python3
"""Emit AccessGranted on Subtensor EVM testnet (simulates grantee opening a shared file).

Mirrors the browser path: registerResource → grantAccess(interim commitment) →
requestChallenge + verifyAccess. Prints the verify tx / block so the validator can
catch AccessGranted and build an AUDIT receipt.

Usage (from key-generation, with .env loaded):
  .venv/bin/python emit_access_granted_e2e.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

from eth_account import Account
from web3 import Web3
from web3.logs import DISCARD
from web3.middleware import ExtraDataToPOAMiddleware

ROOT = Path(__file__).resolve().parent
DEPLOY = ROOT / "deployments" / "testnet" / "deployment.json"


def load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip())


def solidity_pack_keccak(w3: Web3, types: list[str], values: list) -> bytes:
    return w3.solidity_keccak(types, values)


def rpc_call(fn, *, label: str, attempts: int = 12):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:
            last = exc
            msg = str(exc)
            if "429" not in msg and "Too Many" not in msg:
                raise
            delay = min(30.0, 1.5 * (2**i))
            print(f"rpc 429 on {label}; sleep {delay:.1f}s")
            time.sleep(delay)
    raise last  # type: ignore[misc]


def send(w3: Web3, account, tx: dict) -> dict:
    tx = dict(tx)
    tx.setdefault("from", account.address)
    tx.setdefault("nonce", rpc_call(lambda: w3.eth.get_transaction_count(account.address), label="nonce"))
    tx.setdefault("chainId", w3.eth.chain_id)
    if "gas" not in tx:
        tx["gas"] = int(rpc_call(lambda: w3.eth.estimate_gas(tx), label="estimate_gas") * 1.25)
    if "maxFeePerGas" not in tx and "gasPrice" not in tx:
        tip = rpc_call(lambda: w3.eth.gas_price, label="gas_price")
        tx["maxFeePerGas"] = tip * 2
        tx["maxPriorityFeePerGas"] = tip
    signed = account.sign_transaction(tx)
    raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    tx_hash = rpc_call(lambda: w3.eth.send_raw_transaction(raw), label="send_raw")
    deadline = time.time() + 240
    while time.time() < deadline:
        try:
            receipt = w3.eth.get_transaction_receipt(tx_hash)
            if receipt is not None:
                if receipt.status != 1:
                    raise RuntimeError(f"tx failed: {tx_hash.hex()}")
                return receipt
        except Exception as exc:
            if "429" in str(exc) or "Too Many" in str(exc):
                time.sleep(3)
                continue
            # Not mined yet / null receipt
            pass
        time.sleep(2)
    raise TimeoutError(f"receipt timeout for {tx_hash.hex()}")


def main() -> int:
    load_env()
    rpc = os.environ.get("TESTNET_RPC_URL", "https://test.chain.opentensor.ai")
    owner_key = os.environ.get("TESTNET_OWNER_PRIVATE_KEY")
    if not owner_key:
        print("TESTNET_OWNER_PRIVATE_KEY missing", file=sys.stderr)
        return 1
    if not DEPLOY.exists():
        print(f"missing {DEPLOY}", file=sys.stderr)
        return 1

    deployment = json.loads(DEPLOY.read_text())
    registry_addr = Web3.to_checksum_address(deployment["address"])
    abi = deployment["abi"]

    w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 60}))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    owner = Account.from_key(owner_key)
    grantee = Account.create()
    registry = w3.eth.contract(address=registry_addr, abi=abi)

    tip = w3.eth.block_number
    print(f"tip={tip} registry={registry_addr}")
    print(f"owner={owner.address}")
    print(f"grantee={grantee.address}")

    # Fund grantee for challenge + verify (~0.002 TAO).
    fund_wei = w3.to_wei(0.002, "ether")
    if w3.eth.get_balance(owner.address) < fund_wei * 3:
        print("owner balance too low to fund grantee", file=sys.stderr)
        return 1
    send(
        w3,
        owner,
        {
            "to": grantee.address,
            "value": fund_wei,
            "gas": 21_000,
            "gasPrice": w3.eth.gas_price,
        },
    )
    print(f"funded grantee balance={w3.eth.get_balance(grantee.address)}")

    record_id = str(uuid.uuid4())
    # Match viem keccak256(stringToBytes(`medilink:record:${id}`)).
    resource_id = Web3.keccak(text=f"medilink:record:{record_id}")
    data_cid = f"bafy-e2e-{record_id[:8]}"
    data_hash = Web3.keccak(text=data_cid)
    owner_x25519 = "e2e-owner-x25519-pub-b64-placeholder===="
    commitment = solidity_pack_keccak(
        w3,
        ["string", "address", "bytes32"],
        [owner_x25519, grantee.address, resource_id],
    )
    print(f"record_id={record_id}")
    print(f"resource_id={resource_id.hex()}")

    reg_receipt = send(
        w3,
        owner,
        registry.functions.registerResource(resource_id, data_hash, data_cid).build_transaction(
            {"from": owner.address}
        ),
    )
    print(f"registerResource tx={reg_receipt.transactionHash.hex()} block={reg_receipt.blockNumber}")

    grant_receipt = send(
        w3,
        owner,
        registry.functions.grantAccess(
            resource_id, grantee.address, commitment
        ).build_transaction({"from": owner.address}),
    )
    print(f"grantAccess tx={grant_receipt.transactionHash.hex()} block={grant_receipt.blockNumber}")

    # Grantee open = requestChallenge + verifyAccess → AccessGranted
    challenge_receipt = send(
        w3,
        grantee,
        registry.functions.requestChallenge(resource_id).build_transaction(
            {"from": grantee.address}
        ),
    )
    logs = registry.events.ChallengeIssued().process_receipt(challenge_receipt, errors=DISCARD)
    if len(logs) != 1:
        raise RuntimeError(f"expected 1 ChallengeIssued, got {len(logs)}")
    nonce = logs[0]["args"]["nonce"]
    response = solidity_pack_keccak(w3, ["bytes32", "bytes32"], [commitment, nonce])

    verify_receipt = send(
        w3,
        grantee,
        registry.functions.verifyAccess(resource_id, response).build_transaction(
            {"from": grantee.address}
        ),
    )
    granted_logs = registry.events.AccessGranted().process_receipt(verify_receipt, errors=DISCARD)
    ok = any(
        log["args"]["requester"].lower() == grantee.address.lower()
        and log["args"]["resourceId"] == resource_id
        for log in granted_logs
    )
    print(f"verifyAccess tx={verify_receipt.transactionHash.hex()} block={verify_receipt.blockNumber}")
    print(f"AccessGranted_emitted={ok} count={len(granted_logs)}")

    # Unauthorized tryAccess → AccessDenied (soft-fail, no revert).
    stranger = Account.create()
    send(
        w3,
        owner,
        {
            "to": stranger.address,
            "value": fund_wei,
            "gas": 21_000,
            "gasPrice": w3.eth.gas_price,
        },
    )
    deny_challenge = send(
        w3,
        stranger,
        registry.functions.requestChallenge(resource_id).build_transaction(
            {"from": stranger.address}
        ),
    )
    deny_logs_ch = registry.events.ChallengeIssued().process_receipt(deny_challenge, errors=DISCARD)
    if len(deny_logs_ch) != 1:
        raise RuntimeError(f"expected 1 ChallengeIssued for deny path, got {len(deny_logs_ch)}")
    bad_nonce = deny_logs_ch[0]["args"]["nonce"]
    bad_response = solidity_pack_keccak(
        w3, ["bytes32", "bytes32"], [Web3.keccak(text="wrong"), bad_nonce]
    )
    deny_receipt = send(
        w3,
        stranger,
        registry.functions.tryAccess(resource_id, bad_response).build_transaction(
            {"from": stranger.address}
        ),
    )
    denied_logs = registry.events.AccessDenied().process_receipt(deny_receipt, errors=DISCARD)
    denied_ok = any(
        log["args"]["requester"].lower() == stranger.address.lower()
        and log["args"]["resourceId"] == resource_id
        for log in denied_logs
    )
    print(f"tryAccess_deny tx={deny_receipt.transactionHash.hex()} block={deny_receipt.blockNumber}")
    print(f"AccessDenied_emitted={denied_ok} count={len(denied_logs)}")
    print(f"suggested_validator_start_block={max(0, reg_receipt.blockNumber - 2)}")
    return 0 if (ok and denied_ok) else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
