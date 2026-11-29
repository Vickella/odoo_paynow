"""Create dummy data for the localhost browser smoke test.

Run only against a disposable local Odoo database. The script expects Odoo's
shell to provide ``env`` and deliberately uses non-working Paynow credentials.
"""

company = env.company
usd = env.ref('base.USD')
usd.active = True
methods = env['paynow.payment.method'].search([('code', 'in', ['ecocash', 'onemoney', 'bank_card'])])

merchant = env['paynow.merchant'].search([
    ('name', '=', 'Local Browser Smoke Merchant'),
    ('company_id', '=', company.id),
], limit=1)
merchant_values = {
    'name': 'Local Browser Smoke Merchant',
    'company_id': company.id,
    'mode': 'test',
    'test_auth_email': 'sandbox@example.com',
    'integration_id': 'LOCAL-SMOKE-ONLY',
    'integration_key': 'not-a-real-paynow-key',
    'currency_ids': [(6, 0, [usd.id])],
    'payment_method_ids': [(6, 0, methods.ids)],
}
if merchant:
    merchant.write(merchant_values)
else:
    merchant = env['paynow.merchant'].create(merchant_values)

customer = env['res.partner'].search([('name', '=', 'Local Browser Smoke Customer')], limit=1)
if not customer:
    customer = env['res.partner'].create({
        'name': 'Local Browser Smoke Customer',
        'email': 'payer@example.com',
    })

env['paynow.journal.mapping']._ensure_default_journals_and_mappings(company)
env.cr.commit()
print(f'customer_payment_id={customer.odoo_paynow_customer_id}')
print(f'merchant_id={merchant.id}')
