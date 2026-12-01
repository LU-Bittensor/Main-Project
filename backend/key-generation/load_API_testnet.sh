#!/usr/bin/env bash
# Grant API against Subtensor EVM testnet (945).
#
# Env load order:
#   1. .env            — shared Supabase / Epic / CORS (not Hardhat RPC)
#   2. .env.testnet    — optional TESTNET_* overrides (gitignored)
#   3. deployments/testnet/deployment.exports.sh — registry/faucet addresses
#
# Requires a prior deploy:
#   ./deploy_evm_contracts.sh testnet
# or:
#   OWNER_PRIVATE_KEY=0x... ./deploy_evm_contracts.sh testnet
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
ROOT="$PWD"
HARDHAT_TEST_KEY="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
DEPLOY_DIR="${MEDILINK_TESTNET_DEPLOY_DIR:-$ROOT/deployments/testnet}"

load_env_file() {
  local path="$1"
  [[ -f "$path" ]] || return 0
  set -a
  # shellcheck disable=SC1090
  source "$path"
  set +a
}

load_env_file "$ROOT/.env"
load_env_file "$ROOT/.env.testnet"

# Dedicated testnet key wins; never reuse LOCAL_OWNER_PRIVATE_KEY / Hardhat defaults.
if [[ -n "${TESTNET_OWNER_PRIVATE_KEY:-}" ]]; then
  export OWNER_PRIVATE_KEY="$TESTNET_OWNER_PRIVATE_KEY"
fi
if [[ -n "${TESTNET_FAUCET_OPERATOR_PRIVATE_KEY:-}" ]]; then
  export FAUCET_OPERATOR_PRIVATE_KEY="$TESTNET_FAUCET_OPERATOR_PRIVATE_KEY"
fi

if [[ -f "$DEPLOY_DIR/deployment.exports.sh" ]]; then
  # shellcheck disable=SC1090
  source "$DEPLOY_DIR/deployment.exports.sh"
fi
if [[ -f "$DEPLOY_DIR/faucet.deployment.json" && -z "${FAUCET_ADDRESS:-}" ]]; then
  FAUCET_ADDRESS="$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("address",""))' "$DEPLOY_DIR/faucet.deployment.json")"
  export FAUCET_ADDRESS
fi
if [[ -f "$DEPLOY_DIR/deployment.json" && -z "${ACCESS_REGISTRY:-}" ]]; then
  ACCESS_REGISTRY="$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("address",""))' "$DEPLOY_DIR/deployment.json")"
  export ACCESS_REGISTRY
fi

# Force testnet endpoints after any file load so Hardhat values cannot leak in.
export RPC_URL="${TESTNET_RPC_URL:-https://test.chain.opentensor.ai}"
export CHAIN_ID="${TESTNET_CHAIN_ID:-945}"
export EVM_RPC_URL="${EVM_RPC_URL:-$RPC_URL}"
export EVM_CHAIN_ID="${EVM_CHAIN_ID:-$CHAIN_ID}"
export FUND_LOCAL_WALLETS=0
export SUPABASE_URL="${SUPABASE_URL:-https://cwyxwmzquatqlbufsdob.supabase.co}"
export SUPABASE_PUBLISHABLE_KEY="${SUPABASE_PUBLISHABLE_KEY:-sb_publishable_7NtcuZPUT618En1FAYVAVA_K0mBwNW9}"
export GRANT_DATA_DIR="${GRANT_DATA_DIR:-$PWD/.grant-supabase-testnet}"

normalize_key() {
  local key
  key="$(printf '%s' "${1:-}" | tr -d '[:space:]')"
  key="${key#\"}"; key="${key%\"}"; key="${key#\'}"; key="${key%\'}"
  printf '%s' "$key"
}

OWNER_PRIVATE_KEY="$(normalize_key "${OWNER_PRIVATE_KEY:-}")"
export OWNER_PRIVATE_KEY
if [[ -z "$OWNER_PRIVATE_KEY" ]]; then
  echo "TESTNET_OWNER_PRIVATE_KEY (or OWNER_PRIVATE_KEY) is required for --chain on testnet." >&2
  echo "Put it in .env / .env.testnet, or export it in this shell." >&2
  exit 1
fi
key_lc="$(printf '%s' "$OWNER_PRIVATE_KEY" | tr '[:upper:]' '[:lower:]')"
hh_lc="$(printf '%s' "$HARDHAT_TEST_KEY" | tr '[:upper:]' '[:lower:]')"
if [[ "$key_lc" == "$hh_lc" || "$key_lc" == "0x${hh_lc#0x}" ]]; then
  echo "Refusing Hardhat test key on Subtensor testnet. Set TESTNET_OWNER_PRIVATE_KEY to the funded deployer (0xb18A75…)." >&2
  exit 1
fi
if [[ -z "${ACCESS_REGISTRY:-}" ]]; then
  echo "ACCESS_REGISTRY missing. Deploy with ./deploy_evm_contracts.sh testnet first." >&2
  echo "Expected exports under $DEPLOY_DIR" >&2
  exit 1
fi

export CONTRACT_ADDRESS="${CONTRACT_ADDRESS:-$ACCESS_REGISTRY}"
export REGISTRY_ADDRESS="${REGISTRY_ADDRESS:-$ACCESS_REGISTRY}"
export FAUCET_OPERATOR_PRIVATE_KEY="${FAUCET_OPERATOR_PRIVATE_KEY:-$OWNER_PRIVATE_KEY}"

(umask 077; mkdir -p "$GRANT_DATA_DIR"; if [[ ! -f "$GRANT_DATA_DIR/master.key" ]]; then
  .venv/bin/python -c 'import os, pathlib; p = pathlib.Path(os.environ["GRANT_DATA_DIR"]) / "master.key"; p.write_bytes(os.urandom(32))'
fi)
export GRANT_MASTER_KEY="$(.venv/bin/python -c 'import os, pathlib; print((pathlib.Path(os.environ["GRANT_DATA_DIR"]) / "master.key").read_bytes().hex())')"

echo "Testnet API:"
echo "  RPC_URL=$RPC_URL CHAIN_ID=$CHAIN_ID"
echo "  ACCESS_REGISTRY=$ACCESS_REGISTRY"
echo "  FAUCET_ADDRESS=${FAUCET_ADDRESS:-<unset>}"
echo "  GRANT_DATA_DIR=$GRANT_DATA_DIR"
echo "  DEPLOY_DIR=$DEPLOY_DIR"

exec .venv/bin/python grant_api.py --chain --port 5001
