---
doc_id: INC-2026-029
title: LANKAQR payments failing intermittently
document_type: incident
department: payments
access_level: internal
created_date: 2026-04-05
severity: SEV2
system: Payment Gateway
root_cause_category: resilience
tags: [incident, outage, payments, payment-failure, resilience]
---
# INC-2026-029: LANKAQR payments failing intermittently

## Summary
On 2026-04-05 the Payment Gateway experienced a SEV2 incident lasting 39 minutes. Approximately 4,200 customer transactions failed or were delayed.

## Impact
- Duration: 39 minutes
- Failed or delayed transactions: 4,200
- Customer complaints logged: 317
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for Payment Gateway.
- T+6: On-call engineer acknowledged and opened bridge.
- T+26: Probable cause identified.
- T+39: Service fully restored and verified with synthetic transactions.

## Root Cause
A third-party card-network gateway slowed down; our payment service retried aggressively without back-off or jitter, creating a retry storm that amplified load 6x and tripped the gateway's rate limits.

## Resolution
Retries disabled via feature flag; traffic drained and re-enabled gradually.

## Action Items
- Exponential back-off with jitter and a retry budget (owner: Platform Team)
- Circuit breaker around external gateways (owner: Platform Team)
- Load test gateway degradation scenarios quarterly (owner: Platform Team)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
