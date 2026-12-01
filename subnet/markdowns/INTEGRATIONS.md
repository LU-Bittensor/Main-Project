# MediLink Integrations (Hippius / off-chain storage)

How storage clients relate to the subnet. Core audit path: [`ARCHITECTURE.md`](ARCHITECTURE.md). Running the subnet: [`OPERATOR_GUIDE.md`](OPERATOR_GUIDE.md).

Epic SMART/FHIR import is owned by the grant API under [`../../backend/key-generation/`](../../backend/key-generation/) — not this package.

Ciphertext layout detail: [`../../backend/`](../../backend/) docs / Hippius notes in Main-Project.

---

## 1. Storage principle

| Data | Where | Why |
|------|-------|-----|
| Encrypted payload + DEK wraps | Hippius / local demo store | Scalable retrieval |
| Payload digest / `dataHash` | AccessRegistry / reference record | Integrity without PHI on chain |
| Access decisions | Registry events + subnet receipts | Audit |
| MediLink receipts | Miners (SQLite / CID store) | Incentive ledger — not health bytes |

**Do not** put names, DOB, diagnoses, lab values, or raw patient IDs on chain.

### Hashing rule (prototype)

1. Normalize source payload → project JSON (stable key order).  
2. Encrypt.  
3. `SHA-256` over **encrypted** bytes → `sha256:<hex>` / registry `dataHash`.  
4. Store ciphertext off-chain; put digest + `dataCid` on registry.

---

## 2. Hippius CLI contract

```sh
python hippius_cli.py <command> [options]
```

| Command | Envelope `synapseType` | Typical response fields |
|---------|------------------------|-------------------------|
| `metadata` | `metadata` | `availableRecords` |
| `access` | `access` | `accessGranted`, `contractDecision`, `keyReference` |
| `retrieve` | `retrieve` | `encryptedPayload`, `digestReference` |
| `integrity` | `integrity` | `blockchainDigest`, `isValid` |
| `ehr` | `ehr` | demo EHR fields |

Modes: `--dry-run` (print envelope), `--mock-response` (local mock), live HTTP to configured Hippius endpoint.

CLI and miner demo handlers share camelCase fields from `protocol.py`. Note: CLI uses `retrieve`; some configs say `retrieval` — adapters should accept `retrieve` or normalize.

### Automated + smoke

```bash
cd Main-Project
python3 -m unittest subnet/tests/test_hippius_cli.py
```

Manual examples:

```bash
python3 subnet/hippius_cli.py metadata \
  --patient-id patient-001 --request-id request-001 --record-type ehr --dry-run

python3 subnet/hippius_cli.py access \
  --requester-id requester-001 --patient-id patient-001 --record-id record-001 \
  --purpose-of-use treatment --mock-response

python3 subnet/hippius_cli.py retrieve \
  --requester-id requester-001 --patient-id patient-001 --record-id record-001 \
  --chunk-range-start 0 --chunk-range-end 2 --mock-response
```

Live mode needs endpoint via config / env / flag (see `hippius_cli.py` help).

---

## 3. Mock medical-record identities

Default demo patient:

| Field | Value |
|-------|-------|
| `patientId` | `patient-001` |
| Label | Mock Patient Alpha |
| Requester | `requester-001` |
| Request ID | `request-001` |

| recordId | type | Notes |
|----------|------|-------|
| `record-001` | `ehr` | Longitudinal summary |
| `record-002` | `lab-results` | Recent labs |

Use these IDs consistently across CLI, miner mock handlers, and walkthroughs.

---

## 4. How this relates to `validator` / `miner`

| Path | What it proves |
|------|----------------|
| **Incentive path** (`validator` ↔ `miner` HTTP) | AccessGranted → AUDIT receipts → challenges → SetWeights ([`OPERATOR_GUIDE.md`](OPERATOR_GUIDE.md)) |
| **Medical Synapse / Hippius CLI path** | App-facing metadata/access/retrieve/integrity envelopes |

They share the principle “ciphertext off-chain, commitments/events on-chain.” The **subnet emissions loop** is the AccessRegistry poller + receipt challenges.
