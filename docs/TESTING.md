# Testing Procedures

## Automated Odoo Test Suite
Run all `odoo_paynow` tests (Customer ID generation, accounting & settlement, and HTTP/security tests) on a clean test database:
```bash
odoo-bin -d odoo_paynow_test --addons-path="<odoo_addons>,<repo_path>" --test-tags /odoo_paynow --stop-after-init
```

## Live Sandbox / Test Mode Verification
1. Configure a Paynow Test Integration ID & Key in **Merchant Integrations** (`mode = test`).
2. Visit `/paynow/pay` without logging in.
3. Enter a customer's 8-character Customer Payment ID, select EcoCash / OneMoney / Bank/Card, and complete the Paynow sandbox flow.
4. Verify `paynow.transaction` reaches `Posted` and exactly one `account.payment` is created.

## Local Browser Smoke Test

The browser test uses dummy credentials and must run only against a disposable local database.

1. Start Odoo for the disposable database.
2. Load `scripts/setup_local_browser_fixture.py` through `odoo-bin shell`.
3. Start local Chrome with a DevTools endpoint on port `9223`.
4. Run `node scripts/browser_smoke_test.mjs`.

The script verifies that EcoCash and OneMoney show and require a mobile number, Bank/Card shows and requires email, irrelevant fields are hidden, and the customer ID input enforces the 8-character format.
