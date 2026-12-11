---
doc_id: RB-001
title: Runbook: Payment Gateway Timeouts
document_type: runbook
department: payments
access_level: internal
created_date: 2025-09-20
tags: [runbook, payments, gateway, timeout]
---
# Runbook: Payment Gateway Timeouts

## Symptoms
Elevated HTTP 504 responses from the Payment Gateway; declined online payments.

## Diagnosis
1. Check the gateway dashboard for upstream latency per card network.
2. Check retry rate; a retry rate above 20% indicates a retry storm.
3. Check the circuit breaker state.

## Mitigation
1. If a retry storm is detected, set feature flag `gateway.retries.enabled=false`.
2. Open the circuit breaker for the degraded network to fail fast.
3. Inform the card network's support desk and open a SEV2 incident.

## Recovery
Re-enable retries gradually at 10%, 50%, 100% of traffic while watching error rates.
