# Odoo Paynow Payment Gateway (`odoo_paynow`)

**Publisher:** Odoo Paynow Contributors

**Website:** https://github.com/Vickella/odoo_paynow

**Support:** https://github.com/Vickella/odoo_paynow/issues

**License:** LGPL-3
**Target:** Odoo 19 Community Edition (baseline) & Odoo 19 Enterprise Edition

---

## Overview

`odoo_paynow` is an open-source Paynow Zimbabwe payment gateway addon for Odoo 19. It enables businesses to accept online payments via **EcoCash**, **OneMoney**, and **Bank/Card (Paynow Hosted Checkout)** in **USD** and **ZWG (ZiG)** without requiring customers to log into Odoo.

### Key Capabilities
- **8-Character Customer Payment ID (`odoo_paynow_customer_id`)**: Automatically generated as one letter, six random digits, and one letter (for example `R127645T`), database-unique, collision-safe, immutable for standard users, and backfilled for existing contacts.
- **Method-Specific Checkout**: EcoCash and OneMoney collect the payer's mobile number and initiate Paynow Express Mobile checkout; Bank/Card collects an email address and redirects to Paynow's hash-verified hosted checkout URL.
- **Public Loginless Payment Portal (`/paynow/pay`)**: Mobile-responsive portal where customers enter their Customer Payment ID, amount, currency, and payment method without accessing internal Odoo records.
- **Multi-Integration & Multi-Company**: Separate Paynow merchant profiles per company and currency (e.g. USD integration + ZWG integration).
- **Strict Currency & Method -> Journal Mapping**: Automatically routes payments to the configured Odoo accounting journal and clearing account.
- **Verified Accounting & Clearing Reconciliation**: Validates Paynow SHA-512 signatures, independently polls `pollurl`, uses row-level locking (`FOR UPDATE`) for idempotency, creates & posts exactly one `account.payment`, reconciles linked invoices, and supports bank settlement + fee reconciliation (`paynow.settlement`).
- **Tokenized Invoice Links & Verified Receipts**: Unguessable tokens for `/paynow/invoice/<token>`, `/paynow/status/<token>`, and `/paynow/receipt/<token>`, plus QWeb PDF receipts.

## Quick start

1. Copy `odoo_paynow` into an Odoo 19 addons directory.
2. Update the Apps list and install **Odoo Paynow Payment Gateway**.
3. Configure a Paynow merchant integration, accepted currencies, and payment methods under **Odoo Paynow → Configuration**.
4. Ensure the public `resulturl` is HTTPS and reachable by Paynow. A localhost-only callback cannot receive Paynow webhooks; use a secure tunnel for sandbox end-to-end tests.
5. Open `/paynow/pay` and use the 8-character Customer Payment ID shown on the customer contact.

The generated Customer Payment ID is included in Odoo receipts and in Paynow's `additionalinfo` request field. Whether it appears on Paynow's own hosted proof of payment depends on the merchant profile and Paynow's receipt layout.

## Verification status

Automated tests cover customer-ID generation, method routing, signature rejection, callback idempotency, accounting posting, invoice reconciliation, settlement matching, and public-route security. Run the exact commands in [Testing](docs/TESTING.md). Live financial certification still requires the operator's own Paynow sandbox/live credentials and public callback URL.

## Documentation
- [Architecture](docs/ARCHITECTURE.md)
- [Installation](docs/INSTALLATION.md)
- [Configuration](docs/CONFIGURATION.md)
- [Accounting & Reconciliation](docs/ACCOUNTING.md)
- [Security](docs/SECURITY.md)
- [Testing](docs/TESTING.md)
- [Deployment](docs/DEPLOYMENT.md)

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Security reports should follow [SECURITY.md](SECURITY.md).

A ready-to-enable GitHub Actions workflow is provided at `docs/github-actions-ci.yml`. Move it to `.github/workflows/ci.yml` when pushing with a GitHub credential that has workflow-management permission.
