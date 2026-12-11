---
doc_id: INC-2026-003
title: Online payment declines from card network slowdown
document_type: incident
department: payments
access_level: internal
created_date: 2026-01-08
severity: SEV2
system: Payment Gateway
root_cause_category: resilience
tags: [incident, outage, payments, payment-failure, resilience]
---
# INC-2026-003: Online payment declines from card network slowdown

## Summary
On 2026-01-08 the Payment Gateway experienced a SEV2 incident lasting 48 minutes. Approximately 6,100 customer transactions failed or were delayed.

## Impact
- Duration: 48 minutes
- Failed or delayed transactions: 6,100
- Customer complaints logged: 234
- Severity: SEV2

## Timeline
- T+0: Monitoring alert on elevated error rate for Payment Gateway.
- T+4: On-call engineer acknowledged and opened bridge.
- T+22: Probable cause identified.
- T+48: Service fully restored and verified with synthetic transactions.

## Root Cause
A third-party card-network gateway slowed down; our payment service retried aggressively without back-off or jitter, creating a retry storm that amplified load 6x and tripped the gateway's rate limits.

## Resolution
Retries disabled via feature flag; traffic drained and re-enabled gradually.

## Action Items
- Exponential back-off with jitter and a retry budget (owner: Platform Team)
- Circuit breaker around external gateways (owner: Release Engineering)
- Load test gateway degradation scenarios quarterly (owner: Platform Team)

## Lessons Learned
Detection was alert-driven; earlier leading indicators existed but were not alerted on.
