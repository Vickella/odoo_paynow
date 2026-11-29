from odoo.tests.common import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestPaynowSecurity(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.usd = cls.env.ref('base.USD')
        cls.usd.active = True
        cls.customer = cls.env['res.partner'].create({
            'name': 'Portal Security Customer',
            'email': 'secret@customer.co.zw',
            'street': '123 Secret Street',
        })
        cls.method = cls.env.ref('odoo_paynow.paynow_method_ecocash')
        cls.journal = cls.env['account.journal'].create({
            'name': 'Sec EcoCash USD',
            'code': 'SECE',
            'type': 'bank',
            'currency_id': cls.usd.id,
        })
        cls.merchant = cls.env['paynow.merchant'].create({
            'name': 'Sec Paynow USD',
            'company_id': cls.company.id,
            'mode': 'test',
            'integration_id': '99999',
            'integration_key': 'super-secret-key-xyz',
            'currency_ids': [(6, 0, [cls.usd.id])],
            'payment_method_ids': [(6, 0, [cls.method.id])],
        })
        existing_map = cls.env['paynow.journal.mapping'].search([
            ('merchant_id', '=', cls.merchant.id),
            ('currency_id', '=', cls.usd.id),
            ('payment_method_id', '=', cls.method.id),
        ], limit=1)
        if existing_map:
            existing_map.write({'journal_id': cls.journal.id})
        else:
            cls.env['paynow.journal.mapping'].create({
                'company_id': cls.company.id,
                'merchant_id': cls.merchant.id,
                'currency_id': cls.usd.id,
                'payment_method_id': cls.method.id,
                'journal_id': cls.journal.id,
            })

    def test_01_public_portal_accessible_without_login_and_no_secret_leak(self):
        res = self.url_open('/paynow/pay')
        self.assertEqual(res.status_code, 200)
        body = res.text
        self.assertIn('Customer Payment ID', body)
        self.assertNotIn('super-secret-key-xyz', body)
        self.assertNotIn('123 Secret Street', body)

    def test_02_receipt_blocked_for_pending_transaction(self):
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method.id,
            'journal_id': self.journal.id,
            'amount': 40.0,
            'state': 'pending',
        })
        res = self.url_open(f'/paynow/receipt/{tx.access_token}')
        self.assertEqual(res.status_code, 200)
        self.assertIn('only available for confirmed and posted payments', res.text)

    def test_03_forged_callback_rejected(self):
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method.id,
            'journal_id': self.journal.id,
            'amount': 40.0,
            'state': 'pending',
        })
        res = self.url_open(
            f'/paynow/callback/{self.merchant.id}',
            data={'reference': tx.name, 'status': 'Paid', 'amount': '40.00', 'hash': 'FORGED'},
        )
        self.assertEqual(res.status_code, 400)

    def test_04_multi_company_isolation(self):
        other_company = self.env['res.company'].create({'name': 'Other Company Ltd'})
        user_company_a = self.env['res.users'].create({
            'name': 'Paynow User A',
            'login': 'paynow_user_a',
            'company_id': self.company.id,
            'company_ids': [(6, 0, [self.company.id])],
            'group_ids': [(6, 0, [self.env.ref('odoo_paynow.group_paynow_user').id])],
        })
        tx_other = self.env['paynow.transaction'].sudo().create({
            'company_id': other_company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method.id,
            'journal_id': self.journal.id,
            'amount': 20.0,
        })
        found = self.env['paynow.transaction'].with_user(user_company_a).search([('id', '=', tx_other.id)])
        self.assertFalse(found)

    def test_05_website_make_payment_button_visible(self):
        res = self.url_open('/web/login')
        self.assertEqual(res.status_code, 200)
        self.assertIn('/paynow/pay', res.text)
        self.assertIn('Make Payment', res.text)
