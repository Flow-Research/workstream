# Finance

Finance is the dedicated owner for fulfillment of Workstream's earned awards.
The [implementation contract](../../../../docs/spec_finance_fulfillment.md) defines
the required financial behavior and host integrations.

Workstream retains acceptance, contribution records, awards and fulfillment
receipts. Finance owns payees, destinations, arrangements, conversion, payout
rules, payout-batch planning/release, Paystack transfer APIs, and webhook
ingress across `35` `/api/v1/finance/*` routes (plus `30` CLI commands and
`30` MCP tools) and the `compose.finance.yml` Celery worker topology. COMP
exposes four authenticated original-bound evidence APIs: report, exact-event
lookup, bounded source evidence and linked exception report. Three active
request-bound AUTH actions protect them. Both financial handoff directions use
authenticated HTTP after local commit. Sharing host infrastructure grants no
cross-owner write authority. Note: durable Finance Celery worker outbox
delivery handler registration and full worker-backed delivery qualification
remain unfinished (`backend/app/adapters/outbox/__init__.py` currently mounts
an empty Finance handler registry).

## Contract proof

See [wire contracts](contracts/README.md) for portable schemas and fixtures.
Both public owner paths reject altered digests, crossed source identities,
partial quantities and malformed outcomes. Pure contract validity establishes
neither source authority nor provider finality. See
[Compensation And Reputation Operations](../../../../docs/operations_payment_reputation.md)
for operational runbooks and [v0.1 Roadmap And Capability Status](../../../../docs/roadmap_status.md)
for current deployment posture (Paystack `test` mode live today; live payout
mode configured per deployment).
