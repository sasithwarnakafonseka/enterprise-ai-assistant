---
doc_id: INC-2026-079
title: Standing order payments skipped
document_type: incident
department: payments
access_level: internal
created_date: 2026-11-12
severity: SEV2
system: Core Banking Batch
root_cause_category: change-management
tags: [incident, outage, payments, payment-failure, change-management]
---
# INC-2026-079: Standing order payments skipped

## Summary
On 2026-11-12 the Core Banking Batch experienced a SEV2 incident lasting 130 minutes. Approximately 5,100 customer transactions failed or were delayed.

## Impact
- Duration: 130 minutes
- Failed or delayed transactions: 5,100
- Customer complaints logged: 262
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for Core Banking Batch.
- T+4: On-call engineer acknowledged and opened bridge.
- T+16: Probable cause identified.
- T+130: Service fully restored and verified with synthetic transactions.

## Root Cause
Configuration drift: a manual hotfix changed the merchant routing table in production only. The next automated deployment overwrote it and routed a merchant category to a decommissioned acquirer endpoint.

## Resolution
Previous routing table restored from backup.

## Action Items
- Prohibit manual production config changes; GitOps only (owner: Network Ops)
- Config diff check in the deployment pipeline (owner: Release Engineering)
- Synthetic transaction per merchant category after each deploy (owner: Network Ops)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
