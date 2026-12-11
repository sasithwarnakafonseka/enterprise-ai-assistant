---
doc_id: INC-2026-066
title: CEFTS transfers failing after gateway migration
document_type: incident
department: payments
access_level: internal
created_date: 2026-09-09
severity: SEV1
system: Interbank Gateway
root_cause_category: certificate-management
tags: [incident, outage, payments, payment-failure, certificate-management]
---
# INC-2026-066: CEFTS transfers failing after gateway migration

## Summary
On 2026-09-09 the Interbank Gateway experienced a SEV1 incident lasting 67 minutes. Approximately 7,600 customer transactions failed or were delayed.

## Impact
- Duration: 67 minutes
- Failed or delayed transactions: 7,600
- Customer complaints logged: 235
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Interbank Gateway.
- T+3: On-call engineer acknowledged and opened bridge.
- T+17: Probable cause identified.
- T+67: Service fully restored and verified with synthetic transactions.

## Root Cause
An expired TLS client certificate on the connection to the national interbank switch (CEFTS). The certificate was renewed in the vault but not deployed to the gateway pods.

## Resolution
New certificate deployed manually and gateway pods restarted.

## Action Items
- Automate certificate rotation through the deployment pipeline (owner: Network Ops)
- Alert 30/14/3 days before any certificate expiry (owner: Network Ops)
- Add certificate expiry to weekly ops review (owner: Network Ops)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
