# Architecture — Odoo Paynow Paynow Gateway (`odoo_paynow`)

## Module Structure
- `services/paynow_client.py`: Stateless Paynow Zimbabwe HTTP client (`initiatetransaction`, `remotetransaction`, `pollurl`), SHA-512 signing & constant-time verification (`hmac.compare_digest`), status normalization, and redacted logging helpers.
- `models/res_partner.py`: Extends `res.partner` with `odoo_paynow_customer_id` (`^[A-Z][0-9]{6}[A-Z]$`), DB uniqueness constraint, collision-safe `secrets`-based generation, immutability guard, and `post_init_hook` backfill.
- `models/paynow_merchant.py`: Multi-company Paynow merchant integration profiles (separate integrations per currency such as USD and ZWG).
- `models/paynow_payment_method.py`: Supported payment channels (EcoCash, OneMoney, Bank/Card Hosted Checkout).
- `models/paynow_journal_mapping.py`: Strict `(company, merchant, currency, payment_method) -> (account.journal, clearing_account)` mapping with currency and company consistency constraints.
- `models/paynow_transaction.py`: Transaction state machine (`draft -> pending -> confirmed -> posted`, plus `failed`, `cancelled`, `expired`, `requires_review`), `FOR UPDATE` row locking, idempotent `account.payment` creation, invoice reconciliation, audit logs, and cron polling.
- `models/paynow_settlement.py`: Bank settlement & processing fee reconciliation (`Debit Bank`, `Debit Fees`, `Credit Clearing`).
- `models/account_move.py`: Tokenized invoice payment links (`/paynow/invoice/<token>`).
- `controllers/main.py`: Public payment portal (`/paynow/pay`), invoice payment page, status/receipt pages, and `/paynow/callback` webhook.
