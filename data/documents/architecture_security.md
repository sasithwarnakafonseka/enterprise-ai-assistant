---
doc_id: ARC-003
title: Security Architecture and Key Management
document_type: architecture
department: security
access_level: restricted
created_date: 2026-01-05
tags: [architecture, security, hsm, keys, restricted]
---
# Security Architecture and Key Management

## Hardware Security Modules
PIN and card keys are held in a pair of HSMs in the primary and DR data centres. Key ceremonies require three custodians.

## Network Segmentation
The card data environment is isolated in a dedicated segment with deny-by-default firewall rules.

## Privileged Access
Privileged sessions are brokered through a PAM solution with session recording.
