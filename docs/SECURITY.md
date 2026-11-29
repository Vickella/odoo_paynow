# Security Architecture

- **Credential Protection:** `integration_key` and `integration_id` are restricted to `odoo_paynow.group_paynow_manager` and never logged, serialized to JS, or returned in public endpoints.
- **Callback & Poll Verification:** Every Paynow webhook (`/paynow/callback`) is verified using constant-time SHA-512 comparison (`hmac.compare_digest`), and when `poll_url` is present, Odoo independently polls Paynow before trusting the status.
- **Amount & Reference Integrity:** Reported amount and transaction reference are validated against the stored `paynow.transaction` record. Mismatches are rejected and flagged `Requires Review`.
- **Idempotency & Concurrency:** `SELECT ... FOR UPDATE` row locking + `UNIQUE(payment_id)` database constraint prevent duplicate `account.payment` records under concurrent callbacks/polls.
- **Customer Privacy & Enumeration Prevention:** Public portal `/paynow/pay` returns a generic error for unknown or ineligible Customer Payment IDs and never exposes customer names, addresses, balances, or invoices.
- **Unguessable Tokens:** Public status (`/paynow/status/<token>`), receipt (`/paynow/receipt/<token>`), and invoice (`/paynow/invoice/<token>`) URLs use `secrets.token_urlsafe(32)`. Receipts are only rendered for `posted` transactions.
- **Multi-Company Isolation:** `ir.rule` record rules isolate merchants, mappings, transactions, and settlements by `company_id`.
- **Rate Limiting & CSRF:** Public portal submissions enforce CSRF tokens and IP-based sliding-window rate limiting.
