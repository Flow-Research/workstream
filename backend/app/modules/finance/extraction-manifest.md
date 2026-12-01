# Finance Module Extraction Manifest (§18.6)

This manifest documents the exact ownership, storage, queue, secret, and HTTP
boundaries of `backend/app/modules/finance/` so the module can be extracted into
a standalone service later without schema or protocol redesign.

## 1. Owned Persistent State

All Finance state resides exclusively in 19 `public.finance_*` tables created by
[0009_finance_storage.py](../../../alembic/versions/0009_finance_storage.py)
and mapped in [models.py](models.py):

- Configuration & custody: `finance_source_instances`, `finance_source_bindings`, `finance_project_execution`
- Payees & encrypted destinations: `finance_payees`, `finance_payee_project_profiles`, `finance_payee_destination_versions`, `finance_destination_verifications`
- Rules & arrangements: `finance_rule_versions`, `finance_arrangement_versions`
- Obligations & plans: `finance_obligations`, `finance_settlement_plans`
- Authorizations & execution: `finance_fulfillment_authorizations`, `finance_point_credit_intents`, `finance_point_credits`, `finance_transfer_attempts`, `finance_transfer_observations`
- Provider inbox, callbacks & admin replay: `finance_provider_event_inbox`, `finance_fulfillment_events`, `finance_admin_operations`

**Zero cross-owner database foreign keys or ORM relationships exist.** All
Workstream IDs (`project_id`, `award_id`, `fulfillment_root_id`, `contributor_id`,
`canonical_binding_id`, `actor_id`, `grant_id`, `audit_event_id`, `outbox_event_id`)
are opaque UUIDs validated through owner ports and authenticated HTTP.

## 2. Owned Interfaces & Adapters

- Dependency-free source-currentness port: [fulfillment_currentness.py](../../interfaces/fulfillment_currentness.py)
- Provider-neutral payout port (ADR 0014): [finance_payout.py](../../interfaces/finance_payout.py)
- Paystack payout adapter & webhook verifier: [paystack.py](../../adapters/finance/paystack.py)
- Bidirectional OAuth2 `client_credentials` HTTP clients: [workstream_http.py](../../adapters/finance/workstream_http.py)

## 3. Worker & Queue Isolation

- Dedicated Celery profile: `WORKSTREAM_WORKER_PROFILE=finance` (`release-entrypoint.sh` role `finance-worker`)
- Dedicated queue: `workstream.finance` (enforced by [finance_topology.py](../../workers/finance_topology.py))
- Dedicated OUTBOX composition: `finance_outbox_delivery` in [outbox/__init__.py](../../adapters/outbox/__init__.py)
- Artifact-independent: skips artifact runtime init/shutdown, AWS proof, guide parser/model sockets, and `PROJECT_GUIDE_CONSUMER_MARKER`.

## 4. Secret Isolation

- `WORKSTREAM_FINANCE_ENCRYPTION_KEY_FILE`: Finance API and `finance-worker` only.
- `WORKSTREAM_FINANCE_PAYSTACK_SECRET_KEY_FILE`: `finance-worker` and narrow API webhook/OTP capability only.
- `WORKSTREAM_FINANCE_PAYSTACK_SIGNING_KEYS_FILE`: Finance API webhook verifier only.
- `WORKSTREAM_FINANCE_REPORTER_CLIENT_SECRET_FILE`: API source-evidence check and `finance-worker` callback delivery only.
- `WORKSTREAM_FINANCE_SENDER_CLIENT_SECRET_FILE`: general worker and API quote proxy only (forbidden in `finance-worker`).
- General `worker`, `beat`, `model-proxy`, and `parser` release roles reject all Finance provider and encryption secret files.

## 5. Extraction Steps (Future Standalone Service)

1. Point `WORKSTREAM_FINANCE_API_ORIGIN` to the standalone Finance HTTPS origin while keeping `WORKSTREAM_FINANCE_WORKSTREAM_ORIGIN` pointed at Workstream.
2. Move `public.finance_*` tables into the Finance database and switch `FulfillmentSourceCurrentnessPort` to HTTP-backed source verification.
3. Retain exact `source_instance_id`, Keycloak OAuth2 machine clients (`workstream.compensation.fulfillment_executor` and `workstream.finance.fulfillment_executor`), and `fs_<uuid7>` transfer references across cutover.
