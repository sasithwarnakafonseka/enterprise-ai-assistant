---
doc_id: RB-002
title: Runbook: TLS Certificate Rotation
document_type: runbook
department: operations
access_level: internal
created_date: 2025-12-05
tags: [runbook, certificate, tls, cefts]
---
# Runbook: TLS Certificate Rotation

## When
Rotate certificates at least 14 days before expiry. The certificate inventory dashboard lists expiry dates.

## Steps
1. Request the new certificate from the PKI team and store it in the vault.
2. Update the deployment secret reference and run the pipeline; never copy certificates manually onto pods.
3. Verify the mutual-TLS handshake with a synthetic transfer.
4. Record the rotation in the change calendar.

## Rollback
Re-point the secret to the previous certificate version if it is still valid.
