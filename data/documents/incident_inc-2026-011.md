---
doc_id: INC-2026-011
title: Bill payments failing for utility merchants
document_type: incident
department: payments
access_level: internal
created_date: 2026-02-02
severity: SEV2
system: Merchant Routing
root_cause_category: change-management
tags: [incident, outage, payments, payment-failure, change-management]
---
# INC-2026-011: Bill payments failing for utility merchants

## Summary
On 2026-02-02 the Merchant Routing experienced a SEV2 incident lasting 95 minutes. Approximately 3,300 customer transactions failed or were delayed.

## Impact
- Duration: 95 minutes
- Failed or delayed transactions: 3,300
- Customer complaints logged: 309
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for Merchant Routing.
- T+4: On-call engineer acknowledged and opened bridge.
- T+22: Probable cause identified.
- T+95: Service fully restored and verified with synthetic transactions.

## Root Cause
Configuration drift: a manual hotfix changed the merchant routing table in production only. The next automated deployment overwrote it and routed a merchant category to a decommissioned acquirer endpoint.

## Resolution
Previous routing table restored from backup.

## Action Items
- Prohibit manual production config changes; GitOps only (owner: Platform Team)
- Config diff check in the deployment pipeline (owner: Release Engineering)
- Synthetic transaction per merchant category after each deploy (owner: Platform Team)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
