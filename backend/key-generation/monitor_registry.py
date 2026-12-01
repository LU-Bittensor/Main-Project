#!/usr/bin/env python3
"""Validator-style AccessRegistry event monitor.

Polls AccessGrantSet, AccessRevoked, ResourceRegistered, AccessGranted, and AccessDenied on the
configured EVM. Prints public fields only — never secrets.

Usage:
  export RPC_URL=https://test.chain.opentensor.ai
  export CHAIN_ID=945
  export ACCESS_REGISTRY=0x...
  export EVM_START_BLOCK=0   # optional
  python monitor_registry.py
"""
from __future__ import annotations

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
ARTIFACT = ROOT / "testContractDeployment/artifacts/contracts/AccessRegistry.sol/AccessRegistry.json"
DEPLOY = ROOT / "deployment.json"


def main() -> int:
    rpc = os.getenv("RPC_URL", "https://test.chain.opentensor.ai")
    chain_id = int(os.getenv("CHAIN_ID", "945"))
    address = os.getenv("ACCESS_REGISTRY") or os.getenv("REGISTRY_ADDRESS") or os.getenv("CONTRACT_ADDRESS")
    start = int(os.getenv("EVM_START_BLOCK", "0"))

    if not address and DEPLOY.is_file():
        payload = json.loads(DEPLOY.read_text())
        address = payload.get("address")
        start = int(os.getenv("EVM_START_BLOCK", str(payload.get("block_number", 0))))

    if not address:
        print("Set ACCESS_REGISTRY (or deploy deployment.json).", file=sys.stderr)
        return 1
    if not ARTIFACT.is_file():
        print(f"Missing artifact {ARTIFACT}; run hardhat compile first.", file=sys.stderr)
        return 1

    abi = json.loads(ARTIFACT.read_text())["abi"]
    w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 30}))
    if chain_id in (945, 964):
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    if not w3.is_connected():
        print(f"Cannot connect to {rpc}", file=sys.stderr)
        return 1

    contract = w3.eth.contract(address=Web3.to_checksum_address(address), abi=abi)
    tip = w3.eth.block_number
    print(f"Monitoring {address} on chain {chain_id} blocks {start}..{tip}")

    events = [
        ("ResourceRegistered", contract.events.ResourceRegistered),
        ("AccessGrantSet", contract.events.AccessGrantSet),
        ("AccessRevoked", contract.events.AccessRevoked),
        ("AccessGranted", contract.events.AccessGranted),
        ("AccessDenied", contract.events.AccessDenied),
    ]
    for name, event in events:
        print(f"\n== {name} ==")
        for block in range(start, tip + 1, 2000):
            end = min(block + 1999, tip)
            try:
                logs = event().get_logs(from_block=block, to_block=end)
            except Exception as error:
                print(f"  scan {block}-{end} failed: {error}", file=sys.stderr)
                continue
            for log in logs:
                args = dict(log["args"])
                resource = args.get("resourceId")
                summary = {
                    "block": log["blockNumber"],
                    "tx": log["transactionHash"].hex()
                    if hasattr(log["transactionHash"], "hex")
                    else log["transactionHash"],
                    "resourceId": resource.hex()
                    if isinstance(resource, (bytes, bytearray))
                    else resource,
                    "grantee": args.get("grantee") or args.get("requester"),
                    "owner": args.get("owner"),
                    "dataHash": args.get("dataHash").hex()
                    if isinstance(args.get("dataHash"), (bytes, bytearray))
                    else args.get("dataHash"),
                }
                print(json.dumps({k: v for k, v in summary.items() if v is not None}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
