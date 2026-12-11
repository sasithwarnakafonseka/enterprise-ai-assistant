---
doc_id: RB-003
title: Runbook: Database Connection Pool Exhaustion
document_type: runbook
department: payments
access_level: internal
created_date: 2026-03-20
tags: [runbook, database, pool, card-switch]
---
# Runbook: Database Connection Pool Exhaustion

## Symptoms
Authorisation latency above 2s, pool utilisation at 100%, "timeout acquiring connection" errors.

## Diagnosis
1. Identify long-running queries with the DBA dashboard.
2. Check whether reconciliation or batch jobs are running on the primary.

## Mitigation
1. Terminate the blocking long-running query (DBA approval required).
2. Pause reconciliation jobs.
3. Temporarily raise pool size to 80 only if database CPU is below 60%.
