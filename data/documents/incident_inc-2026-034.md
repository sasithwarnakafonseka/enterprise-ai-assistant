---
doc_id: INC-2026-034
title: ATM network partial outage in Southern province
document_type: incident
department: retail
access_level: internal
created_date: 2026-04-28
severity: SEV2
system: ATM Switch
root_cause_category: infrastructure
tags: [incident, outage, retail, infrastructure]
---
# INC-2026-034: ATM network partial outage in Southern province

## Summary
On 2026-04-28 the ATM Switch experienced a SEV2 incident lasting 140 minutes. Approximately 0 customer transactions failed or were delayed.

## Impact
- Duration: 140 minutes
- Failed or delayed transactions: 0
- Customer complaints logged: 336
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for ATM Switch.
- T+6: On-call engineer acknowledged and opened bridge.
- T+30: Probable cause identified.
- T+140: Service fully restored and verified with synthetic transactions.

## Root Cause
Fibre cut on the leased line between Galle and Matara aggregation sites; backup 4G links were not provisioned for 11 ATMs.

## Resolution
Traffic moved to backup links where available.

## Action Items
- Provision dual-carrier backup for all ATMs (owner: Release Engineering)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
