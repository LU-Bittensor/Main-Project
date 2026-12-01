# MediLink subnet

Bittensor subnet that turns **AccessRegistry** access events into a signed, challengeable audit ledger and miner weights. Encrypted EHR bytes stay off-chain (Hippius / local); the subnet stores **receipts**, not charts.

| Doc | Contents |
|-----|----------|
| [`markdowns/ARCHITECTURE.md`](markdowns/ARCHITECTURE.md) | How the system works (EVM → receipts → HTTP challenges → scoring) |
| [`markdowns/OPERATOR_GUIDE.md`](markdowns/OPERATOR_GUIDE.md) | Testnet setup, Hardhat/945 deploy, e2e prove checklist |
| [`markdowns/INTEGRATIONS.md`](markdowns/INTEGRATIONS.md) | Hippius CLI and off-chain hash workflow |

Epic SMART/FHIR import lives in [`../backend/key-generation/`](../backend/key-generation/) (grant API), not in this package.

**Run these binaries:** `miner.py` + `validator.py`  
**Config:** [`validator.config.yml`](validator.config.yml)  
**Registry / DH / deploy:** [`../backend/key-generation/`](../backend/key-generation/)

## Quick start

```bash
source /Users/aidanosullivan/YumaBittensor/bt_venv/bin/activate
cd /Users/aidanosullivan/YumaBittensor/Main-Project
pip install -r subnet/requirements.txt

# Full operator path (wallets, registry, miner, validator, unlock):
# → markdowns/OPERATOR_GUIDE.md
```

Offline incentive tests:

```bash
cd subnet
../../bt_venv/bin/python -m unittest tests.test_incentive_scoring tests.test_incentive_smoke -v
```

## Layout

```
subnet/
  validator.py        # EVM poll → receipts → challenges → SetWeights
  miner.py            # FastAPI axon: /receipt /batch /challenge/* /index
  protocol.py         # MessageSynapse + medical Synapse shapes
  validator.config.yml
  tests/
  markdowns/          # ARCHITECTURE · OPERATOR_GUIDE · INTEGRATIONS
```

## License

See repository root / project license terms.
