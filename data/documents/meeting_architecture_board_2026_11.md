---
doc_id: MTG-002
title: Architecture Review Board - November 2026
document_type: meeting_notes
department: technology
access_level: confidential
created_date: 2026-11-18
tags: [meeting, architecture, board, confidential]
---
# Architecture Review Board - November 2026

## Decisions
- Approved: dedicated connection pool for the Card Switch, separate from reconciliation (fixes recurring pool exhaustion).
- Approved: automated certificate rotation through the deployment pipeline by Q1 2027.
- Deferred: migration of Merchant Routing to a managed configuration service.

## Risks Raised
Three of the year's SEV1 payment incidents share the pool exhaustion root cause; the board asked for a single owner.
