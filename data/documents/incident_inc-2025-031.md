---
doc_id: INC-2025-031
title: Card authorisation failures during weekend peak
document_type: incident
department: payments
access_level: internal
created_date: 2025-09-14
severity: SEV1
system: Card Switch
root_cause_category: capacity
tags: [incident, outage, payments, payment-failure, capacity]
---
# INC-2025-031: Card authorisation failures during weekend peak

## Summary
On 2025-09-14 the Card Switch experienced a SEV1 incident lasting 74 minutes. Approximately 18,200 customer transactions failed or were delayed.

## Impact
- Duration: 74 minutes
- Failed or delayed transactions: 18,200
- Customer complaints logged: 185
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Card Switch.
- T+5: On-call engineer acknowledged and opened bridge.
- T+27: Probable cause identified.
- T+74: Service fully restored and verified with synthetic transactions.

## Root Cause
Database connection pool exhaustion on the card-switch authorisation database. A slow reconciliation query held connections for >30s, the pool (max 50) saturated and new authorisation requests queued until they timed out.

## Resolution
Pool size raised temporarily; long-running query killed.

## Action Items
- Add statement timeout of 5s on reconciliation jobs (owner: Platform Team)
- Move reconciliation to read replica (owner: Platform Team)
- Alert when pool utilisation > 80% for 2 minutes (owner: Platform Team)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
