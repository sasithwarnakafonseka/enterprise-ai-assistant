---
doc_id: INC-2026-072
title: Card-not-present payments failing during sale event
document_type: incident
department: payments
access_level: internal
created_date: 2026-10-03
severity: SEV1
system: Payment Gateway
root_cause_category: resilience
tags: [incident, outage, payments, payment-failure, resilience]
---
# INC-2026-072: Card-not-present payments failing during sale event

## Summary
On 2026-10-03 the Payment Gateway experienced a SEV1 incident lasting 58 minutes. Approximately 22,400 customer transactions failed or were delayed.

## Impact
- Duration: 58 minutes
- Failed or delayed transactions: 22,400
- Customer complaints logged: 324
- Severity: SEV1

## Timeline
- T+0: Monitoring alert on elevated error rate for Payment Gateway.
- T+10: On-call engineer acknowledged and opened bridge.
- T+29: Probable cause identified.
- T+58: Service fully restored and verified with synthetic transactions.

## Root Cause
A third-party card-network gateway slowed down; our payment service retried aggressively without back-off or jitter, creating a retry storm that amplified load 6x and tripped the gateway's rate limits.

## Resolution
Retries disabled via feature flag; traffic drained and re-enabled gradually.

## Action Items
- Exponential back-off with jitter and a retry budget (owner: Platform Team)
- Circuit breaker around external gateways (owner: Platform Team)
- Load test gateway degradation scenarios quarterly (owner: Network Ops)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
