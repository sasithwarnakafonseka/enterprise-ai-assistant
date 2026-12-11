---
doc_id: ARC-001
title: Payments Platform Architecture
document_type: architecture
department: payments
access_level: internal
created_date: 2025-08-01
tags: [architecture, payments, card-switch, gateway]
---
# Payments Platform Architecture

## Overview
The payments platform processes card, interbank (CEFTS), LANKAQR and bill payments. It is composed of the Payment Gateway, Card Switch, Merchant Routing service and Interbank Gateway.

## Components
- **Payment Gateway**: entry point for online and QR payments; calls external card networks.
- **Card Switch**: authorises card transactions against the authorisation database (PostgreSQL, connection pool of 50).
- **Merchant Routing**: maps merchant categories to acquirer endpoints using a routing table.
- **Interbank Gateway**: mutual-TLS connection to the national interbank switch.

## Resilience
External calls must use timeouts, retries with exponential back-off and circuit breakers. Target availability is 99.95% per month.

## Known Weak Points
Certificate rotation for the Interbank Gateway is manual. The authorisation database shares a pool with reconciliation jobs.
