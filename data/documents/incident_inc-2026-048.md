---
doc_id: INC-2026-048
title: Salary credit batch delayed at quarter end
document_type: incident
department: payments
access_level: internal
created_date: 2026-06-30
severity: SEV1
system: Core Banking Batch
root_cause_category: capacity
tags: [incident, outage, payments, payment-failure, capacity]
---
# INC-2026-048: Salary credit batch delayed at quarter end

## Summary
On 2026-06-30 the Core Banking Batch experienced a SEV1 incident lasting 156 minutes. Approximately 41,000 customer transactions failed or were delayed.

## Impact
- Duration: 156 minutes
- Failed or delayed transactions: 41,000
- Customer complaints logged: 112
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Core Banking Batch.
- T+6: On-call engineer acknowledged and opened bridge.
- T+17: Probable cause identified.
- T+156: Service fully restored and verified with synthetic transactions.

## Root Cause
Database connection pool exhaustion on the card-switch authorisation database. A slow reconciliation query held connections for >30s, the pool (max 50) saturated and new authorisation requests queued until they timed out.

## Resolution
Pool size raised temporarily; long-running query killed.

## Action Items
- Add statement timeout of 5s on reconciliation jobs (owner: Network Ops)
- Move reconciliation to read replica (owner: Release Engineering)
- Alert when pool utilisation > 80% for 2 minutes (owner: Network Ops)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
