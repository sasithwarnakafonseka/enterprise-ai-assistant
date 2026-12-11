---
doc_id: INC-2026-041
title: SWIFT outbound queue delayed
document_type: incident
department: treasury
access_level: internal
created_date: 2026-05-19
severity: SEV2
system: SWIFT Gateway
root_cause_category: certificate-management
tags: [incident, outage, treasury, certificate-management]
---
# INC-2026-041: SWIFT outbound queue delayed

## Summary
On 2026-05-19 the SWIFT Gateway experienced a SEV2 incident lasting 85 minutes. Approximately 120 customer transactions failed or were delayed.

## Impact
- Duration: 85 minutes
- Failed or delayed transactions: 120
- Customer complaints logged: 180
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for SWIFT Gateway.
- T+10: On-call engineer acknowledged and opened bridge.
- T+29: Probable cause identified.
- T+85: Service fully restored and verified with synthetic transactions.

## Root Cause
An expired TLS client certificate on the connection to the national interbank switch (CEFTS). The certificate was renewed in the vault but not deployed to the gateway pods.

## Resolution
New certificate deployed manually and gateway pods restarted.

## Action Items
- Automate certificate rotation through the deployment pipeline (owner: Network Ops)
- Alert 30/14/3 days before any certificate expiry (owner: Network Ops)
- Add certificate expiry to weekly ops review (owner: Payments SRE)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
