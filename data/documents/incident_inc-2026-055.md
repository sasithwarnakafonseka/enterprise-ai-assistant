---
doc_id: INC-2026-055
title: Merchant settlements posted to wrong acquirer
document_type: incident
department: payments
access_level: internal
created_date: 2026-07-22
severity: SEV2
system: Merchant Routing
root_cause_category: change-management
tags: [incident, outage, payments, payment-failure, change-management]
---
# INC-2026-055: Merchant settlements posted to wrong acquirer

## Summary
On 2026-07-22 the Merchant Routing experienced a SEV2 incident lasting 210 minutes. Approximately 2,700 customer transactions failed or were delayed.

## Impact
- Duration: 210 minutes
- Failed or delayed transactions: 2,700
- Customer complaints logged: 393
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for Merchant Routing.
- T+10: On-call engineer acknowledged and opened bridge.
- T+24: Probable cause identified.
- T+210: Service fully restored and verified with synthetic transactions.

## Root Cause
Configuration drift: a manual hotfix changed the merchant routing table in production only. The next automated deployment overwrote it and routed a merchant category to a decommissioned acquirer endpoint.

## Resolution
Previous routing table restored from backup.

## Action Items
- Prohibit manual production config changes; GitOps only (owner: Platform Team)
- Config diff check in the deployment pipeline (owner: Platform Team)
- Synthetic transaction per merchant category after each deploy (owner: Release Engineering)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
