---
doc_id: INC-2026-083
title: Card authorisation failures on Black Friday
document_type: incident
department: payments
access_level: internal
created_date: 2026-11-27
severity: SEV1
system: Card Switch
root_cause_category: capacity
tags: [incident, outage, payments, payment-failure, capacity]
---
# INC-2026-083: Card authorisation failures on Black Friday

## Summary
On 2026-11-27 the Card Switch experienced a SEV1 incident lasting 44 minutes. Approximately 12,900 customer transactions failed or were delayed.

## Impact
- Duration: 44 minutes
- Failed or delayed transactions: 12,900
- Customer complaints logged: 386
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Card Switch.
- T+9: On-call engineer acknowledged and opened bridge.
- T+26: Probable cause identified.
- T+44: Service fully restored and verified with synthetic transactions.

## Root Cause
Database connection pool exhaustion on the card-switch authorisation database. A slow reconciliation query held connections for >30s, the pool (max 50) saturated and new authorisation requests queued until they timed out.

## Resolution
Pool size raised temporarily; long-running query killed.

## Action Items
- Add statement timeout of 5s on reconciliation jobs (owner: Platform Team)
- Move reconciliation to read replica (owner: Release Engineering)
- Alert when pool utilisation > 80% for 2 minutes (owner: Network Ops)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
