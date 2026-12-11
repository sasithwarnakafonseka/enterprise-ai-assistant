---
doc_id: INC-2026-017
title: Mobile banking login latency
document_type: incident
department: digital
access_level: internal
created_date: 2026-02-21
severity: SEV3
system: Mobile API
root_cause_category: infrastructure
tags: [incident, outage, digital, infrastructure]
---
# INC-2026-017: Mobile banking login latency

## Summary
On 2026-02-21 the Mobile API experienced a SEV3 incident lasting 35 minutes. Approximately 0 customer transactions failed or were delayed.

## Impact
- Duration: 35 minutes
- Failed or delayed transactions: 0
- Customer complaints logged: 133
- Severity: SEV3

## Timeline
- T+0: Monitoring alert on elevated error rate for Mobile API.
- T+3: On-call engineer acknowledged and opened bridge.
- T+19: Probable cause identified.
- T+35: Service fully restored and verified with synthetic transactions.

## Root Cause
A memory leak in the session cache after the v5.2 mobile release.

## Resolution
Rolled back to v5.1.

## Action Items
- Add soak test to mobile API release checklist (owner: Network Ops)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
