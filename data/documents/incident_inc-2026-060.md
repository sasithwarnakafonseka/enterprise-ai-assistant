---
doc_id: INC-2026-060
title: Internet banking session drops
document_type: incident
department: digital
access_level: internal
created_date: 2026-08-16
severity: SEV3
system: Web Banking
root_cause_category: infrastructure
tags: [incident, outage, digital, infrastructure]
---
# INC-2026-060: Internet banking session drops

## Summary
On 2026-08-16 the Web Banking experienced a SEV3 incident lasting 25 minutes. Approximately 0 customer transactions failed or were delayed.

## Impact
- Duration: 25 minutes
- Failed or delayed transactions: 0
- Customer complaints logged: 104
- Severity: SEV3

## Timeline
- T+0: Monitoring alert on elevated error rate for Web Banking.
- T+8: On-call engineer acknowledged and opened bridge.
- T+19: Probable cause identified.
- T+25: Service fully restored and verified with synthetic transactions.

## Root Cause
Load balancer idle timeout lowered by vendor firmware update.

## Resolution
Timeout restored to 900s.

## Action Items
- Pin load balancer firmware; review vendor release notes (owner: Release Engineering)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
