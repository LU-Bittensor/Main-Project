#!/usr/bin/env bash
# Deploy AccessRegistry + MediLinkFaucet with two isolated chain profiles.
#
# Usage:
#   ./deploy_evm_contracts.sh hardhat              # local Hardhat :8545
#   ./deploy_evm_contracts.sh local                # alias for hardhat
#   ./deploy_evm_contracts.sh subtensor-testnet    # Subtensor EVM testnet (945)
#   ./deploy_evm_contracts.sh testnet              # alias for subtensor-testnet
#   ./deploy_evm_contracts.sh subtensor-mainnet
#   ./deploy_evm_contracts.sh custom               # requires RPC_URL, CHAIN_ID, OWNER_PRIVATE_KEY
#
# Env loading (in order):
#   1. Shared secrets from .env (Supabase, Epic, CORS) — never used for chain RPC on
#      named profiles; Hardhat keys in .env must use LOCAL_* names.
#   2. Profile-specific chain vars:
#        hardhat  → LOCAL_RPC_URL / LOCAL_CHAIN_ID / LOCAL_OWNER_PRIVATE_KEY
#        testnet  → TESTNET_RPC_URL / TESTNET_CHAIN_ID / TESTNET_OWNER_PRIVATE_KEY
#                   (or inline OWNER_PRIVATE_KEY=0x... ./deploy_evm_contracts.sh testnet)
#   3. Optional overlay files (gitignored): .env.hardhat / .env.testnet
#
# Artifacts (isolated per profile, gitignored):
#   deployments/hardhat/{deployment.json,faucet.deployment.json,deployment.exports.sh}
#   deployments/testnet/{...}
#
# Optional:
#   FAUCET_FUND_ETH     native amount to deposit after faucet deploy
#                       (default: 1 on hardhat, 0.05 on testnet, 0 on mainnet)
#   SKIP_REGISTRY=1 / SKIP_FAUCET=1 / PYTHON=...
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

HARDHAT_TEST_KEY="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"

PROFILE="${1:-}"
if [[ -z "$PROFILE" || "$PROFILE" == "-h" || "$PROFILE" == "--help" ]]; then
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"
  exit 0
fi

# Preserve secrets already set in the shell / inline env so
# `OWNER_PRIVATE_KEY=0x... ./deploy_evm_contracts.sh testnet` wins over files.
_SAVED_OWNER_PRIVATE_KEY="${OWNER_PRIVATE_KEY-}"
_SAVED_FAUCET_OPERATOR_PRIVATE_KEY="${FAUCET_OPERATOR_PRIVATE_KEY-}"
_SAVED_RPC_URL="${RPC_URL-}"
_SAVED_CHAIN_ID="${CHAIN_ID-}"
_HAD_OWNER_PRIVATE_KEY=0
_HAD_FAUCET_OPERATOR_PRIVATE_KEY=0
_HAD_RPC_URL=0
_HAD_CHAIN_ID=0
[[ -n "${OWNER_PRIVATE_KEY+x}" ]] && _HAD_OWNER_PRIVATE_KEY=1
[[ -n "${FAUCET_OPERATOR_PRIVATE_KEY+x}" ]] && _HAD_FAUCET_OPERATOR_PRIVATE_KEY=1
[[ -n "${RPC_URL+x}" ]] && _HAD_RPC_URL=1
[[ -n "${CHAIN_ID+x}" ]] && _HAD_CHAIN_ID=1

load_env_file() {
  local path="$1"
  [[ -f "$path" ]] || return 0
  set -a
  # shellcheck disable=SC1090
  source "$path"
  set +a
}

# Shared project secrets only (Supabase etc.). Chain keys should be LOCAL_*/TESTNET_*.
load_env_file "$ROOT/.env"

normalize_key() {
  local key
  key="$(printf '%s' "${1:-}" | tr -d '[:space:]')"
  key="${key#\"}"
  key="${key%\"}"
  key="${key#\'}"
  key="${key%\'}"
  printf '%s' "$key"
}

is_hardhat_key() {
  local key_lc hh_lc
  key_lc="$(printf '%s' "$(normalize_key "$1")" | tr '[:upper:]' '[:lower:]')"
  hh_lc="$(printf '%s' "$HARDHAT_TEST_KEY" | tr '[:upper:]' '[:lower:]')"
  [[ "$key_lc" == "$hh_lc" || "$key_lc" == "0x${hh_lc#0x}" ]]
}

apply_local_profile() {
  load_env_file "$ROOT/.env.hardhat"
  export DEPLOYMENT_DIR="$ROOT/deployments/hardhat"
  export RPC_URL="${LOCAL_RPC_URL:-http://127.0.0.1:8545}"
  export CHAIN_ID="${LOCAL_CHAIN_ID:-31337}"
  export OWNER_PRIVATE_KEY="${LOCAL_OWNER_PRIVATE_KEY:-$HARDHAT_TEST_KEY}"
  export FAUCET_OPERATOR_PRIVATE_KEY="${LOCAL_FAUCET_OPERATOR_PRIVATE_KEY:-${FAUCET_OPERATOR_PRIVATE_KEY:-$OWNER_PRIVATE_KEY}}"
  FAUCET_FUND_ETH="${FAUCET_FUND_ETH:-1}"
}

apply_testnet_profile() {
  load_env_file "$ROOT/.env.testnet"
  export DEPLOYMENT_DIR="$ROOT/deployments/testnet"
  export RPC_URL="${TESTNET_RPC_URL:-https://test.chain.opentensor.ai}"
  export CHAIN_ID="${TESTNET_CHAIN_ID:-945}"
  # Prefer dedicated testnet key; fall back to OWNER_PRIVATE_KEY only if already set
  # (inline or from .env.testnet). Never fall back to LOCAL_OWNER_PRIVATE_KEY.
  if [[ -n "${TESTNET_OWNER_PRIVATE_KEY:-}" ]]; then
    export OWNER_PRIVATE_KEY="$TESTNET_OWNER_PRIVATE_KEY"
  elif [[ -z "${OWNER_PRIVATE_KEY:-}" ]]; then
    OWNER_PRIVATE_KEY=""
  fi
  if [[ -n "${TESTNET_FAUCET_OPERATOR_PRIVATE_KEY:-}" ]]; then
    export FAUCET_OPERATOR_PRIVATE_KEY="$TESTNET_FAUCET_OPERATOR_PRIVATE_KEY"
  fi
  FAUCET_FUND_ETH="${FAUCET_FUND_ETH:-0.05}"
}

apply_mainnet_profile() {
  load_env_file "$ROOT/.env.mainnet"
  export DEPLOYMENT_DIR="$ROOT/deployments/mainnet"
  export RPC_URL="${MAINNET_RPC_URL:-https://lite.chain.opentensor.ai}"
  export CHAIN_ID="${MAINNET_CHAIN_ID:-964}"
  if [[ -n "${MAINNET_OWNER_PRIVATE_KEY:-}" ]]; then
    export OWNER_PRIVATE_KEY="$MAINNET_OWNER_PRIVATE_KEY"
  fi
  FAUCET_FUND_ETH="${FAUCET_FUND_ETH:-0}"
}

case "$PROFILE" in
  hardhat|local)
    apply_local_profile
    ;;
  subtensor-testnet|testnet|945)
    apply_testnet_profile
    ;;
  subtensor-mainnet|mainnet|964)
    apply_mainnet_profile
    ;;
  custom)
    export DEPLOYMENT_DIR="${DEPLOYMENT_DIR:-$ROOT/deployments/custom}"
    FAUCET_FUND_ETH="${FAUCET_FUND_ETH:-0}"
    ;;
  *)
    echo "Unknown profile: $PROFILE" >&2
    echo "Use: hardhat | subtensor-testnet | subtensor-mainnet | custom" >&2
    exit 1
    ;;
esac

# Inline / pre-set shell values win over profile file defaults.
if [[ "$_HAD_OWNER_PRIVATE_KEY" -eq 1 ]]; then
  export OWNER_PRIVATE_KEY="$_SAVED_OWNER_PRIVATE_KEY"
fi
if [[ "$_HAD_FAUCET_OPERATOR_PRIVATE_KEY" -eq 1 ]]; then
  export FAUCET_OPERATOR_PRIVATE_KEY="$_SAVED_FAUCET_OPERATOR_PRIVATE_KEY"
fi
if [[ "$_HAD_RPC_URL" -eq 1 ]]; then
  export RPC_URL="$_SAVED_RPC_URL"
fi
if [[ "$_HAD_CHAIN_ID" -eq 1 ]]; then
  export CHAIN_ID="$_SAVED_CHAIN_ID"
fi
unset _SAVED_OWNER_PRIVATE_KEY _SAVED_FAUCET_OPERATOR_PRIVATE_KEY _SAVED_RPC_URL _SAVED_CHAIN_ID
unset _HAD_OWNER_PRIVATE_KEY _HAD_FAUCET_OPERATOR_PRIVATE_KEY _HAD_RPC_URL _HAD_CHAIN_ID

mkdir -p "$DEPLOYMENT_DIR"
export DEPLOYMENT_DIR
export EVM_RPC_URL="${EVM_RPC_URL:-$RPC_URL}"
export EVM_CHAIN_ID="${EVM_CHAIN_ID:-$CHAIN_ID}"

if [[ -z "${RPC_URL:-}" || -z "${CHAIN_ID:-}" ]]; then
  echo "RPC_URL and CHAIN_ID are required." >&2
  exit 1
fi

OWNER_PRIVATE_KEY="$(normalize_key "${OWNER_PRIVATE_KEY:-}")"
export OWNER_PRIVATE_KEY
if [[ -z "$OWNER_PRIVATE_KEY" ]]; then
  echo "OWNER_PRIVATE_KEY is required (funded H160 key on chain $CHAIN_ID)." >&2
  if [[ "$PROFILE" == "subtensor-testnet" || "$PROFILE" == "testnet" || "$PROFILE" == "945" ]]; then
    echo "Set TESTNET_OWNER_PRIVATE_KEY in .env / .env.testnet, or run:" >&2
    echo "  OWNER_PRIVATE_KEY=0x... ./deploy_evm_contracts.sh testnet" >&2
  fi
  exit 1
fi
if [[ ! "$OWNER_PRIVATE_KEY" =~ ^(0x|0X)?[0-9a-fA-F]{64}$ ]]; then
  echo "OWNER_PRIVATE_KEY must be a 32-byte hex EVM private key (optional 0x + 64 hex digits)." >&2
  echo "Bittensor coldkeys / mnemonics / SS58 addresses are not accepted by this deployer." >&2
  exit 1
fi
if [[ "$CHAIN_ID" != "31337" ]] && is_hardhat_key "$OWNER_PRIVATE_KEY"; then
  echo "OWNER_PRIVATE_KEY is the Hardhat test key; it cannot deploy on chain $CHAIN_ID." >&2
  echo "Use TESTNET_OWNER_PRIVATE_KEY (or MAINNET_*) — not LOCAL_OWNER_PRIVATE_KEY." >&2
  exit 1
fi

export FAUCET_OPERATOR_PRIVATE_KEY="${FAUCET_OPERATOR_PRIVATE_KEY:-$OWNER_PRIVATE_KEY}"

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
elif [[ -n "${VIRTUAL_ENV:-}" && -x "${VIRTUAL_ENV}/bin/python" ]]; then
  PYTHON="${PYTHON:-$VIRTUAL_ENV/bin/python}"
else
  PYTHON="${PYTHON:-python3}"
fi

if ! "$PYTHON" -c 'import web3, solcx' 2>/dev/null; then
  echo "Missing Python deps (web3, py-solc-x). From $ROOT run:" >&2
  echo "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

echo "==> Profile: $PROFILE"
echo "    DEPLOYMENT_DIR=$DEPLOYMENT_DIR"
echo "    RPC_URL=$RPC_URL"
echo "    CHAIN_ID=$CHAIN_ID"
echo "    Python: $PYTHON"

if [[ "${SKIP_REGISTRY:-0}" != "1" ]]; then
  echo "==> Deploying AccessRegistry"
  "$PYTHON" deploy_access_registry.py
else
  echo "==> Skipping AccessRegistry (SKIP_REGISTRY=1)"
fi

if [[ "${SKIP_FAUCET:-0}" != "1" ]]; then
  echo "==> Deploying MediLinkFaucet"
  "$PYTHON" deploy_medilink_faucet.py
else
  echo "==> Skipping MediLinkFaucet (SKIP_FAUCET=1)"
fi

fund_faucet() {
  local eth_amount="$1"
  [[ -n "${FAUCET_ADDRESS:-}" ]] || FAUCET_ADDRESS="$("$PYTHON" -c 'import json,os; from pathlib import Path; print(json.load(open(Path(os.environ["DEPLOYMENT_DIR"])/"faucet.deployment.json"))["address"])')"
  export FAUCET_ADDRESS
  echo "==> Funding faucet $FAUCET_ADDRESS with ${eth_amount} native units"
  FAUCET_FUND_ETH="$eth_amount" "$PYTHON" - <<'PY'
import os
from decimal import Decimal
from web3 import Web3

rpc = os.environ["RPC_URL"]
chain_id = int(os.environ["CHAIN_ID"])
key = os.environ["OWNER_PRIVATE_KEY"]
faucet = Web3.to_checksum_address(os.environ["FAUCET_ADDRESS"])
amount = Decimal(os.environ["FAUCET_FUND_ETH"])

w3 = Web3(Web3.HTTPProvider(rpc))
if chain_id in (945, 964):
    try:
        from web3.middleware import ExtraDataToPOAMiddleware
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    except Exception:
        pass
acct = w3.eth.account.from_key(key)
value = w3.to_wei(amount, "ether")
tx = {
    "from": acct.address,
    "to": faucet,
    "value": value,
    "nonce": w3.eth.get_transaction_count(acct.address),
    "gas": 100_000,
    "gasPrice": w3.eth.gas_price,
    "chainId": chain_id,
}
signed = w3.eth.account.sign_transaction(tx, key)
raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
receipt = w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(raw), timeout=180)
if receipt.status != 1:
    raise SystemExit(f"Faucet fund failed: status={receipt.status} tx={receipt.transactionHash.hex()}")
print(f"Funded faucet tx={receipt.transactionHash.hex()} balance={w3.eth.get_balance(faucet)}")
PY
}

if [[ "${SKIP_FAUCET:-0}" != "1" && "${FAUCET_FUND_ETH}" != "0" ]]; then
  export FAUCET_FUND_ETH
  fund_faucet "$FAUCET_FUND_ETH"
elif [[ "${SKIP_FAUCET:-0}" != "1" && "$CHAIN_ID" != "31337" ]]; then
  echo "==> Faucet not funded (FAUCET_FUND_ETH=0). Vault enroll drips will 503 until you fund it:" >&2
  echo "    FAUCET_FUND_ETH=0.05 ./deploy_evm_contracts.sh $PROFILE   # redeploy+fund, or send native to FAUCET_ADDRESS" >&2
fi

echo
echo "==> Done. Source exports for this shell:"
echo "    source $DEPLOYMENT_DIR/deployment.exports.sh"
echo
if [[ -f "$DEPLOYMENT_DIR/deployment.json" ]]; then
  DEPLOYMENT_DIR="$DEPLOYMENT_DIR" "$PYTHON" - <<'PY'
import json, os
from pathlib import Path
d = json.loads((Path(os.environ["DEPLOYMENT_DIR"]) / "deployment.json").read_text())
f = Path(os.environ["DEPLOYMENT_DIR"]) / "faucet.deployment.json"
faucet = ""
if f.exists():
    faucet = json.loads(f.read_text()).get("address") or ""
print(f"ACCESS_REGISTRY={d.get('address')}")
print(f"FAUCET_ADDRESS={d.get('faucet_address') or faucet}")
print(f"RPC_URL={d.get('rpc_url')}")
print(f"CHAIN_ID={d.get('chain_id')}")
print()
print("# Frontend (.env) hints:")
print(f"VITE_ACCESS_REGISTRY={d.get('address')}")
print(f"VITE_EVM_RPC_URL={d.get('rpc_url')}")
print(f"VITE_EVM_CHAIN_ID={d.get('chain_id')}")
PY
fi
