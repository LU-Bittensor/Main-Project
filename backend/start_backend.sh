#!/usr/bin/env bash
# Start the local blockchain and real-account API; Ctrl+C stops owned processes.
set -euo pipefail
BACKEND_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
API_DIR="$BACKEND_DIR/key-generation"
CHAIN_DIR="$API_DIR/testContractDeployment"
CHAIN_PID=""
API_PID=""

cleanup() {
  trap - EXIT INT TERM
  for pid in "$API_PID" "$CHAIN_PID"; do
    if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; fi
  done
  for pid in "$API_PID" "$CHAIN_PID"; do
    if [ -n "$pid" ]; then wait "$pid" 2>/dev/null || true; fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

command -v node >/dev/null || { echo "Install Node.js and npm first." >&2; exit 1; }
if [ ! -x "$API_DIR/.venv/bin/python" ]; then
  python3 -m venv "$API_DIR/.venv"
fi
PYTHON="$API_DIR/.venv/bin/python"
if ! "$PYTHON" -c 'import flask, requests, web3, cryptography, pytest' 2>/dev/null; then
  "$PYTHON" -m pip install -r "$API_DIR/requirements.txt"
fi
if [ ! -f "$CHAIN_DIR/node_modules/hardhat/internal/cli/cli.js" ]; then
  (cd "$CHAIN_DIR" && npm ci)
fi

# Match the API launcher's configuration (Supabase secrets, etc.).
if [ -f "$API_DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$API_DIR/.env"
  set +a
fi

# This launcher is Hardhat-only. Force the same local-chain exports that
# deploy_evm_contracts.sh / deploy_access_registry.py / deploy_medilink_faucet.py expect.
# Hardhat Account #0 is a well-known public test key — never use it with real funds.
export RPC_URL="http://127.0.0.1:8545"
export EVM_RPC_URL="$RPC_URL"
export CHAIN_ID="31337"
export EVM_CHAIN_ID="$CHAIN_ID"
export OWNER_PRIVATE_KEY="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
export FAUCET_OPERATOR_PRIVATE_KEY="${FAUCET_OPERATOR_PRIVATE_KEY:-$OWNER_PRIVATE_KEY}"
export FUND_LOCAL_WALLETS="${FUND_LOCAL_WALLETS:-1}"
# Optional: pick up a prior Hardhat deploy (isolated from testnet artifacts).
HARDHAT_DEPLOY_DIR="$API_DIR/deployments/hardhat"
if [ -f "$HARDHAT_DEPLOY_DIR/deployment.exports.sh" ]; then
  # shellcheck disable=SC1091
  source "$HARDHAT_DEPLOY_DIR/deployment.exports.sh"
  # Re-force Hardhat after sourcing exports.
  export RPC_URL="http://127.0.0.1:8545"
  export EVM_RPC_URL="$RPC_URL"
  export CHAIN_ID="31337"
  export EVM_CHAIN_ID="$CHAIN_ID"
  export OWNER_PRIVATE_KEY="0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
  export FAUCET_OPERATOR_PRIVATE_KEY="$OWNER_PRIVATE_KEY"
fi
if [ -f "$HARDHAT_DEPLOY_DIR/faucet.deployment.json" ] && [ -z "${FAUCET_ADDRESS:-}" ]; then
  FAUCET_ADDRESS="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("address",""))' "$HARDHAT_DEPLOY_DIR/faucet.deployment.json")"
  export FAUCET_ADDRESS
fi
if [ -f "$HARDHAT_DEPLOY_DIR/deployment.json" ] && [ -z "${ACCESS_REGISTRY:-}" ]; then
  ACCESS_REGISTRY="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("address",""))' "$HARDHAT_DEPLOY_DIR/deployment.json")"
  export ACCESS_REGISTRY
fi
if [ -n "${ACCESS_REGISTRY:-}" ]; then
  export CONTRACT_ADDRESS="${CONTRACT_ADDRESS:-$ACCESS_REGISTRY}"
  export REGISTRY_ADDRESS="${REGISTRY_ADDRESS:-$ACCESS_REGISTRY}"
fi

echo "Local EVM exports:"
echo "  RPC_URL=$RPC_URL"
echo "  CHAIN_ID=$CHAIN_ID"
echo "  OWNER_PRIVATE_KEY=<Hardhat account #0>"
echo "  FAUCET_ADDRESS=${FAUCET_ADDRESS:-<unset — run ./key-generation/deploy_evm_contracts.sh hardhat>}"
echo "  ACCESS_REGISTRY=${ACCESS_REGISTRY:-<unset — run ./key-generation/deploy_evm_contracts.sh hardhat>}"
echo "  DEPLOY_DIR=$HARDHAT_DEPLOY_DIR"

probe() {
  "$PYTHON" - "$1" <<'PY'
import json, socket, sys, urllib.request
mode = sys.argv[1]
try:
    if mode in ('port', 'api-port'):
        with socket.socket() as sock:
            # Match server restart behavior: ignore closed connections in TIME_WAIT,
            # while still rejecting an actively listening process.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('127.0.0.1', 8545 if mode == 'port' else 5001))
    elif mode == 'chain':
        def rpc(method):
            payload = json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':[]}).encode()
            req = urllib.request.Request('http://127.0.0.1:8545', data=payload, headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req, timeout=1) as response:
                return json.load(response).get('result')
        assert rpc('eth_chainId') == '0x7a69'
        assert rpc('hardhat_metadata')['instanceId']
    else:
        with urllib.request.urlopen('http://127.0.0.1:5001/api/health', timeout=1) as response:
            health = json.load(response)
        assert health['mode'] == 'supabase' and health['chain'] is True
except Exception as error:
    if mode in ('port', 'api-port'):
        print(f"Cannot bind local port {8545 if mode == 'port' else 5001}: {error}", file=sys.stderr)
    sys.exit(1)
PY
}

if ! probe api-port; then
  echo "Port 5001 is unavailable. Check the bind error above; stop an existing API if it owns this port." >&2
  exit 1
fi
(cd "$CHAIN_DIR" && node node_modules/hardhat/internal/cli/cli.js compile)
if probe chain; then
  echo "Reusing existing Hardhat node on port 8545 (it will be left running on exit)."
elif probe port; then
  echo "Starting Hardhat on http://127.0.0.1:8545"
  (cd "$CHAIN_DIR" && exec node node_modules/hardhat/internal/cli/cli.js node --hostname 127.0.0.1) &
  CHAIN_PID=$!
else
  echo "Cannot start Hardhat: port 8545 is unavailable and the RPC probe did not confirm a compatible node." >&2
  echo "Check the listener with: lsof -nP -iTCP:8545 -sTCP:LISTEN" >&2
  exit 1
fi

wait_ready() {
  local service="$1" pid="$2" attempt
  for ((attempt=0; attempt<60; attempt++)); do
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
      echo "$service exited before becoming ready. See the output above." >&2
      return 1
    fi
    if probe "$service"; then return 0; fi
    sleep 1
  done
  echo "Timed out waiting for $service." >&2
  return 1
}
wait_ready chain "$CHAIN_PID"
export RPC_URL="${RPC_URL:-http://127.0.0.1:8545}"
export CHAIN_ID=31337
export OWNER_PRIVATE_KEY="${OWNER_PRIVATE_KEY:-0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80}"
echo "Preparing and funding the local MediLink faucet..."
export MEDILINK_LOCAL_FAUCET_ADDRESS
MEDILINK_LOCAL_FAUCET_ADDRESS="$("$PYTHON" "$API_DIR/start_local_faucet.py")"
echo "Local faucet ready at $MEDILINK_LOCAL_FAUCET_ADDRESS"
echo "Starting Python API on http://127.0.0.1:5001"
bash "$API_DIR/load_API_bc.sh" &
API_PID=$!
wait_ready api "$API_PID"
echo "Backend ready. Start the frontend in another terminal. Press Ctrl+C to stop the backend."
while kill -0 "$API_PID" 2>/dev/null; do
  if [ -n "$CHAIN_PID" ] && ! kill -0 "$CHAIN_PID" 2>/dev/null; then
    echo "Hardhat stopped; shutting down the API." >&2
    exit 1
  fi
  sleep 1
done
wait "$API_PID"
