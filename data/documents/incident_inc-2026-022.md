---
doc_id: INC-2026-022
title: Card authorisation timeouts at month start
document_type: incident
department: payments
access_level: internal
created_date: 2026-03-15
severity: SEV1
system: Card Switch
root_cause_category: capacity
tags: [incident, outage, payments, payment-failure, capacity]
---
# INC-2026-022: Card authorisation timeouts at month start

## Summary
On 2026-03-15 the Card Switch experienced a SEV1 incident lasting 61 minutes. Approximately 15,800 customer transactions failed or were delayed.

## Impact
- Duration: 61 minutes
- Failed or delayed transactions: 15,800
- Customer complaints logged: 234
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Card Switch.
- T+5: On-call engineer acknowledged and opened bridge.
- T+18: Probable cause identified.
- T+61: Service fully restored and verified with synthetic transactions.

## Root Cause
Database connection pool exhaustion on the card-switch authorisation database. A slow reconciliation query held connections for >30s, the pool (max 50) saturated and new authorisation requests queued until they timed out.

## Resolution
Pool size raised temporarily; long-running query killed.

## Action Items
- Add statement timeout of 5s on reconciliation jobs (owner: Network Ops)
- Move reconciliation to read replica (owner: Payments SRE)
- Alert when pool utilisation > 80% for 2 minutes (owner: Platform Team)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
