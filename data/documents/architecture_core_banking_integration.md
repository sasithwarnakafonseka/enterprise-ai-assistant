---
doc_id: ARC-002
title: Core Banking Integration Architecture
document_type: architecture
department: technology
access_level: confidential
created_date: 2025-10-12
tags: [architecture, core-banking, integration, confidential]
---
# Core Banking Integration Architecture

## Overview
All channels integrate with the core banking system through the Enterprise Service Bus (ESB). Direct database access to core banking is prohibited.

## Batch Processing
End-of-day and salary batches run between 22:00 and 03:00. Quarter-end volumes are 4x normal and share the batch database connection pool with online services.

## Vendor
The core banking platform is supported under a confidential vendor contract with a 4-hour P1 response SLA.
