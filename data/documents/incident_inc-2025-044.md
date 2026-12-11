---
doc_id: INC-2025-044
title: CEFTS transfers rejected after certificate expiry
document_type: incident
department: payments
access_level: internal
created_date: 2025-11-29
severity: SEV1
system: Interbank Gateway
root_cause_category: certificate-management
tags: [incident, outage, payments, payment-failure, certificate-management]
---
# INC-2025-044: CEFTS transfers rejected after certificate expiry

## Summary
On 2025-11-29 the Interbank Gateway experienced a SEV1 incident lasting 112 minutes. Approximately 9,400 customer transactions failed or were delayed.

## Impact
- Duration: 112 minutes
- Failed or delayed transactions: 9,400
- Customer complaints logged: 207
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Interbank Gateway.
- T+3: On-call engineer acknowledged and opened bridge.
- T+21: Probable cause identified.
- T+112: Service fully restored and verified with synthetic transactions.

## Root Cause
An expired TLS client certificate on the connection to the national interbank switch (CEFTS). The certificate was renewed in the vault but not deployed to the gateway pods.

## Resolution
New certificate deployed manually and gateway pods restarted.

## Action Items
- Automate certificate rotation through the deployment pipeline (owner: Platform Team)
- Alert 30/14/3 days before any certificate expiry (owner: Platform Team)
- Add certificate expiry to weekly ops review (owner: Release Engineering)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
