---
doc_id: POL-002
title: Data Classification Policy
document_type: policy
department: security
access_level: public
created_date: 2025-03-10
tags: [policy, data, classification]
---
# Data Classification Policy

## Classification Levels
- **Public**: approved for external release (product brochures, published rates).
- **Internal**: day-to-day business information for employees (runbooks, incident reports).
- **Confidential**: sensitive business information limited to specific teams (architecture of core systems, vendor contracts).
- **Restricted**: highest sensitivity (security architecture, board papers, cryptographic material).

## Handling Rules
Confidential and Restricted information must not be emailed outside the bank and must be encrypted at rest. Restricted information requires named access approval by the information owner.

## AI Assistant Usage
The enterprise AI assistant enforces these levels: viewers see Public and Internal, analysts additionally see Confidential, administrators see all levels.
