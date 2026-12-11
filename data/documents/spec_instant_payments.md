---
doc_id: SPEC-001
title: Product Specification: LANKAQR Instant Payments
document_type: product_spec
department: payments
access_level: internal
created_date: 2026-02-10
tags: [product, spec, qr, instant-payments]
---
# Product Specification: LANKAQR Instant Payments

## Goal
Let customers pay any LANKAQR merchant from the mobile app in under 3 seconds end to end.

## Limits
- Per transaction: LKR 200,000
- Daily: LKR 500,000 (configurable by customer down to LKR 10,000)

## Non-Functional Requirements
- p95 latency under 1.5s from scan to confirmation
- 99.9% monthly availability
- Idempotency key on every payment request to prevent double debits
