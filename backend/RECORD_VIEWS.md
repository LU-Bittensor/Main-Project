# Temporary record views

The patient's vault holds the only permanent copy of their records in MediLink. To share, the patient's browser makes a **view**: a separate encrypted file with only the chosen records, for one recipient, with an end date. The API stores the view but cannot read it, and deletes it when access ends.

## Setup

1. Apply `supabase/migrations/20261223120000_record_views.sql`. Without it, views fail with an error; existing records and shares are unaffected.
2. Deploy the API, then the website. The new website needs `/api/views`, including when a vault key is replaced.

There are no new secrets. `DOCUMENT_STORAGE_BACKEND` must be `hippius`, or `local` for development. The Hippius credentials must be allowed to delete objects.

## How it works

1. The patient opens **Shared views → Share records** and picks records from a saved Epic import.
2. The browser builds the view (`src/lib/record-package.ts` in the website):
   - It copies only the chosen FHIR resources, plus the patient's name, birth date and sex.
   - Links to records outside the view are replaced with FHIR's `masked` marker. Notes, reasons and generated narrative are always left out.
   - It warns the patient if a chosen record still names a condition or medication they left out, for example in dosage instructions.
   - It adds a notice that the patient chose the records and they may be incomplete.
3. The browser encrypts the view with its own random key, wraps that key for the recipient, and sends both to `POST /api/views`. When the blockchain is on, it also records a grant in `AccessRegistry`.
4. The recipient's browser decrypts the view and searches it in memory. An open page checks once a minute and clears itself after access ends.

## When access ends

The API checks the end date on every request, so access stops on time even if deletion is late. `AccessRegistry` has no end date, so a grant alone never opens an ended view.

Ending a view blocks access first, then deletes the wrapped keys, the stored object (confirmed with a follow-up request), the record and the catalog entry. A background task runs every 60 seconds to delete expired views, retry failed deletions and remove uploads abandoned for an hour. It needs a continuously running API, which `CLOUD_RUN.md` already configures (`--min-instances 1 --no-cpu-throttling`).

The `record_views` row stays, so patients can see who had access and when. It holds account IDs, the recipient's account name and dates, but no clinical data.

## Limits

- A recipient can keep anything they saw or saved while they had access.
- `deleted_at` means Hippius no longer returns the object. It does not prove that every storage node has erased its ciphertext, but the wrapped keys MediLink held are gone.
- The server can see who shared with whom, when, and the size of the file.
- The mention warning compares names. It cannot recognise a condition described in other words, or implied by a drug or test.
- Recipients are ordinary MediLink accounts. MediLink does not verify that one belongs to a hospital.
- Hospital names come from the records themselves. Epic does not name one on every record.
- Views do not update when new records arrive. The patient makes a new view.

## Endpoints

- `GET /api/views`: views the signed-in user made or received.
- `POST /api/views` (patients): multipart `file` (ciphertext) and `view` (JSON with `recipient_id`, `expires_at`, `client_info`, `envelope`). The end date must be 5 minutes to 366 days away.
- `POST /api/views/<id>/end` (owner): ends access and deletes the view. `deleted_at` is empty if deletion will be retried.

Recipients open a view through the existing `/api/records/<id>/encryption` and `/document` endpoints. A view cannot be shared again and is not listed by `/api/records`.

## Tests

From `backend/key-generation`: `python -m pytest tests -q`. Run `supabase/tests/record_views.sql` as a database administrator after the migrations.

From the website: `npm test`. To run its view tests against this API, start `python tests/serve_vault_test_api.py 5099` in `backend/key-generation`, then run:

```bash
VAULT_LIVE_API_PORT=5099 npx vitest run src/lib/record-views.test.ts
```
