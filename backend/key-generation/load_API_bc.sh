#!/usr/bin/env bash
# Grant API against local Hardhat (31337).
#
# Env load order:
#   1. .env             — shared Supabase / Epic / CORS + optional LOCAL_* chain vars
#   2. .env.hardhat     — optional Hardhat overrides (gitignored)
#   3. deployments/hardhat/deployment.exports.sh — registry/faucet if pre-deployed
#
# start_backend.sh forces Hardhat RPC/key before calling this script.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
ROOT="$PWD"
HARDHAT_TEST_KEY="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
DEPLOY_DIR="${MEDILINK_HARDHAT_DEPLOY_DIR:-$ROOT/deployments/hardhat}"

load_env_file() {
  local path="$1"
  [[ -f "$path" ]] || return 0
  set -a
  # shellcheck disable=SC1090
  source "$path"
  set +a
}

# Server-only keys may be kept in this untracked file. Never use a VITE_ prefix.
load_env_file "$ROOT/.env"
load_env_file "$ROOT/.env.hardhat"

export SUPABASE_URL="${SUPABASE_URL:-https://cwyxwmzquatqlbufsdob.supabase.co}"
export SUPABASE_PUBLISHABLE_KEY="${SUPABASE_PUBLISHABLE_KEY:-sb_publishable_7NtcuZPUT618En1FAYVAVA_K0mBwNW9}"
export GRANT_DATA_DIR="${GRANT_DATA_DIR:-$PWD/.grant-supabase-local}"
# Generate once and retain this key across API restarts.
(umask 077; mkdir -p "$GRANT_DATA_DIR"; if [[ ! -f "$GRANT_DATA_DIR/master.key" ]]; then
  .venv/bin/python -c 'import os, pathlib; p = pathlib.Path(os.environ["GRANT_DATA_DIR"]) / "master.key"; p.write_bytes(os.urandom(32))'
fi)
export GRANT_MASTER_KEY="$(.venv/bin/python -c 'import os, pathlib; print((pathlib.Path(os.environ["GRANT_DATA_DIR"]) / "master.key").read_bytes().hex())')"

# Local Hardhat operator only; these public test credentials must never hold real funds.
# Prefer LOCAL_* names so a TESTNET_* key in .env cannot silently take over.
export RPC_URL="${LOCAL_RPC_URL:-${RPC_URL:-http://127.0.0.1:8545}}"
export CHAIN_ID="${LOCAL_CHAIN_ID:-${CHAIN_ID:-31337}}"
export OWNER_PRIVATE_KEY="${LOCAL_OWNER_PRIVATE_KEY:-${OWNER_PRIVATE_KEY:-$HARDHAT_TEST_KEY}}"
export FUND_LOCAL_WALLETS="${FUND_LOCAL_WALLETS:-1}"
export EVM_RPC_URL="${EVM_RPC_URL:-$RPC_URL}"
export EVM_CHAIN_ID="${EVM_CHAIN_ID:-$CHAIN_ID}"

if [[ -f "$DEPLOY_DIR/deployment.exports.sh" ]]; then
  # shellcheck disable=SC1090
  # Do not let stale testnet exports override Hardhat RPC/chain/key.
  _saved_rpc="$RPC_URL"
  _saved_chain="$CHAIN_ID"
  _saved_owner="$OWNER_PRIVATE_KEY"
  source "$DEPLOY_DIR/deployment.exports.sh"
  export RPC_URL="$_saved_rpc"
  export CHAIN_ID="$_saved_chain"
  export OWNER_PRIVATE_KEY="$_saved_owner"
  unset _saved_rpc _saved_chain _saved_owner
fi
if [[ -f "$DEPLOY_DIR/faucet.deployment.json" && -z "${FAUCET_ADDRESS:-}" ]]; then
  FAUCET_ADDRESS="$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("address",""))' "$DEPLOY_DIR/faucet.deployment.json")"
  export FAUCET_ADDRESS
fi
if [[ -f "$DEPLOY_DIR/deployment.json" && -z "${ACCESS_REGISTRY:-}" ]]; then
  ACCESS_REGISTRY="$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("address",""))' "$DEPLOY_DIR/deployment.json")"
  export ACCESS_REGISTRY
fi
# The combined launcher has verified this address against the current Hardhat
# instance. Override stale .env/deployment-file addresses after loading them.
if [[ -n "${MEDILINK_LOCAL_FAUCET_ADDRESS:-}" ]]; then
  export FAUCET_ADDRESS="$MEDILINK_LOCAL_FAUCET_ADDRESS"
  export CHAIN_ID=31337
fi
if [[ -n "${ACCESS_REGISTRY:-}" ]]; then
  export CONTRACT_ADDRESS="${CONTRACT_ADDRESS:-$ACCESS_REGISTRY}"
  export REGISTRY_ADDRESS="${REGISTRY_ADDRESS:-$ACCESS_REGISTRY}"
fi
export FAUCET_OPERATOR_PRIVATE_KEY="${LOCAL_FAUCET_OPERATOR_PRIVATE_KEY:-${FAUCET_OPERATOR_PRIVATE_KEY:-$OWNER_PRIVATE_KEY}}"

exec .venv/bin/python grant_api.py --chain --auto-data-dir
