import base64
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged

from ..services.paynow_client import PaynowError, PaynowHashError, compute_paynow_hash


@tagged('post_install', '-at_install')
class TestPaynowAccounting(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.usd = cls.env.ref('base.USD')
        cls.usd.active = True
        cls.zwg = cls.env['res.currency'].search([('name', '=', 'ZWG')], limit=1)
        if not cls.zwg:
            cls.zwg = cls.env['res.currency'].create({
                'name': 'ZWG',
                'symbol': 'ZiG',
                'rounding': 0.01,
                'active': True,
            })
        cls.zwg.active = True

        cls.customer = cls.env['res.partner'].create({
            'name': 'Acme Zimbabwe (Pvt) Ltd',
            'email': 'accounts@acme.co.zw',
        })

        cls.clearing_account = cls.env['account.account'].create({
            'name': 'Paynow Clearing USD',
            'code': '105501',
            'account_type': 'asset_current',
            'reconcile': True,
        })
        cls.fee_account = cls.env['account.account'].create({
            'name': 'Paynow Processing Fees',
            'code': '605501',
            'account_type': 'expense',
        })
        cls.ecocash_journal = cls.env['account.journal'].create({
            'name': 'EcoCash USD',
            'code': 'TECU',
            'type': 'bank',
            'currency_id': cls.usd.id,
        })
        cls.bank_journal = cls.env['account.journal'].create({
            'name': 'FBC Bank USD',
            'code': 'TFBU',
            'type': 'bank',
            'currency_id': cls.usd.id,
        })

        cls.method_ecocash = cls.env.ref('odoo_paynow.paynow_method_ecocash')
        cls.method_bank = cls.env.ref('odoo_paynow.paynow_method_bank_card')

        cls.merchant_usd = cls.env['paynow.merchant'].create({
            'name': 'Test Paynow USD',
            'company_id': cls.company.id,
            'mode': 'test',
            'integration_id': '12345',
            'integration_key': 'test-secret-key-001',
            'currency_ids': [(6, 0, [cls.usd.id])],
            'payment_method_ids': [(6, 0, [cls.method_ecocash.id, cls.method_bank.id])],
            'default_clearing_account_id': cls.clearing_account.id,
            'default_fee_account_id': cls.fee_account.id,
        })

        cls.mapping_ecocash_usd = cls.env['paynow.journal.mapping'].search([
            ('merchant_id', '=', cls.merchant_usd.id),
            ('currency_id', '=', cls.usd.id),
            ('payment_method_id', '=', cls.method_ecocash.id),
        ], limit=1)
        if cls.mapping_ecocash_usd:
            cls.mapping_ecocash_usd.write({
                'journal_id': cls.ecocash_journal.id,
                'clearing_account_id': cls.clearing_account.id,
            })
        else:
            cls.mapping_ecocash_usd = cls.env['paynow.journal.mapping'].create({
                'company_id': cls.company.id,
                'merchant_id': cls.merchant_usd.id,
                'currency_id': cls.usd.id,
                'payment_method_id': cls.method_ecocash.id,
                'journal_id': cls.ecocash_journal.id,
                'clearing_account_id': cls.clearing_account.id,
            })

    def _signed_payload(self, fields_dict, key='test-secret-key-001'):
        data = dict(fields_dict)
        data['hash'] = compute_paynow_hash(data, key)
        return data

    def test_01_ecocash_payment_and_idempotent_callback(self):
        payments_before = self.env['account.payment'].search_count([])
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_mapping_id': self.mapping_ecocash_usd.id,
            'journal_id': self.ecocash_journal.id,
            'clearing_account_id': self.clearing_account.id,
            'amount': 100.0,
            'payer_phone': '0771234567',
        })

        init_resp = self._signed_payload({
            'status': 'Ok',
            'pollurl': 'https://www.paynow.co.zw/Interface/CheckPayment/?guid=test-guid-1',
            'paynowreference': 'PN123456',
        })
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_mobile_transaction',
            return_value=init_resp,
        ) as mock_mobile:
            tx.action_initiate_paynow(base_url='https://example.com')

        self.assertEqual(tx.state, 'pending')
        self.assertIn(
            f'Customer Payment ID: {self.customer.odoo_paynow_customer_id}',
            mock_mobile.call_args.kwargs['additional_info'],
        )

        paid_payload = self._signed_payload({
            'reference': tx.name,
            'paynowreference': 'PN123456',
            'amount': '100.00',
            'status': 'Paid',
            'pollurl': tx.poll_url,
        })
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.poll_transaction',
            return_value=paid_payload,
        ):
            tx.process_paynow_payload(paid_payload, source='callback', verify_with_poll=True)
            # Duplicate callback must NOT create a second payment
            tx.process_paynow_payload(paid_payload, source='callback', verify_with_poll=True)

        self.assertEqual(tx.state, 'posted')
        self.assertTrue(tx.payment_id)
        self.assertIn(tx.payment_id.state, ('in_process', 'paid'))
        self.assertEqual(tx.payment_id.partner_id, self.customer)
        self.assertEqual(tx.payment_id.journal_id, self.ecocash_journal)
        self.assertEqual(tx.payment_id.currency_id, self.usd)
        self.assertEqual(tx.payment_id.amount, 100.0)
        self.assertTrue(tx.receipt_number)
        self.assertEqual(self.env['account.payment'].search_count([]), payments_before + 1)

        payment_move = tx.payment_id.move_id
        self.assertEqual(payment_move.state, 'posted')
        self.assertEqual(payment_move.journal_id, self.ecocash_journal)
        self.assertEqual(sum(payment_move.line_ids.mapped('debit')), 100.0)
        self.assertEqual(sum(payment_move.line_ids.mapped('credit')), 100.0)
        self.assertTrue(payment_move.line_ids.filtered(
            lambda line: line.account_id == self.clearing_account and line.debit == 100.0
        ))
        self.assertTrue(payment_move.line_ids.filtered(
            lambda line: line.account_id == tx.payment_id.destination_account_id
            and line.partner_id == self.customer
            and line.credit == 100.0
        ))

        # Settlement & fee accounting: Gross 100, Fee 2, Net 98
        settlement = self.env['paynow.settlement'].create({
            'company_id': self.company.id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'bank_journal_id': self.bank_journal.id,
            'clearing_account_id': self.clearing_account.id,
            'fee_account_id': self.fee_account.id,
            'fee_amount': 2.0,
            'transaction_ids': [(4, tx.id)],
        })
        settlement.action_post_settlement()
        self.assertIn(settlement.state, ('posted', 'reconciled'))
        self.assertEqual(settlement.gross_amount, 100.0)
        self.assertEqual(settlement.net_amount, 98.0)
        self.assertTrue(tx.is_settled)

    def test_02_tampered_amount_and_forged_hash_rejected(self):
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_mapping_id': self.mapping_ecocash_usd.id,
            'journal_id': self.ecocash_journal.id,
            'clearing_account_id': self.clearing_account.id,
            'amount': 50.0,
            'payer_phone': '0771234567',
            'state': 'pending',
        })

        forged = {'reference': tx.name, 'amount': '50.00', 'status': 'Paid', 'hash': 'BADHASH'}
        with self.assertRaises(PaynowHashError):
            tx.process_paynow_payload(forged, source='callback', verify_with_poll=False)
        self.assertFalse(tx.payment_id)

        tampered = self._signed_payload({
            'reference': tx.name,
            'amount': '10.00',
            'status': 'Paid',
        })
        with self.assertRaises(ValidationError):
            tx.process_paynow_payload(tampered, source='callback', verify_with_poll=False)
        self.assertFalse(tx.payment_id)

    def test_03_failed_payment_does_not_post_accounting(self):
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_mapping_id': self.mapping_ecocash_usd.id,
            'journal_id': self.ecocash_journal.id,
            'amount': 25.0,
            'state': 'pending',
        })
        failed_payload = self._signed_payload({
            'reference': tx.name,
            'amount': '25.00',
            'status': 'Failed',
        })
        tx.process_paynow_payload(failed_payload, source='poll', verify_with_poll=False)
        self.assertEqual(tx.state, 'failed')
        self.assertFalse(tx.payment_id)
        self.assertFalse(tx.receipt_number)

    def test_04_currency_mismatch_mapping_rejected(self):
        with self.assertRaises(ValidationError):
            self.env['paynow.journal.mapping'].create({
                'company_id': self.company.id,
                'merchant_id': self.merchant_usd.id,
                'currency_id': self.zwg.id,
                'payment_method_id': self.method_ecocash.id,
                'journal_id': self.ecocash_journal.id,
            })

    def test_05_invoice_reconciliation_and_hosted_checkout(self):
        income_account = self.env['account.account'].search([
            ('account_type', '=', 'income'),
        ], limit=1)
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.customer.id,
            'currency_id': self.usd.id,
            'invoice_line_ids': [(0, 0, {
                'name': 'Consulting Service',
                'quantity': 1,
                'price_unit': 75.0,
                'account_id': income_account.id,
            })],
        })
        invoice.action_post()
        invoice.action_generate_paynow_link()
        self.assertTrue(invoice.paynow_payment_token)

        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_bank.id,
            'journal_id': self.bank_journal.id,
            'clearing_account_id': self.clearing_account.id,
            'amount': 75.0,
            'invoice_id': invoice.id,
            'payer_email': 'accounts@acme.co.zw',
        })
        init_resp = self._signed_payload({
            'status': 'Ok',
            'browserurl': 'https://www.paynow.co.zw/Payment/ConfirmPayment/12345',
            'pollurl': 'https://www.paynow.co.zw/Interface/CheckPayment/?guid=test-guid-2',
            'paynowreference': 'PN789012',
        })
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_web_transaction',
            return_value=init_resp,
        ):
            tx.action_initiate_paynow(base_url='https://example.com')

        paid_payload = self._signed_payload({
            'reference': tx.name,
            'paynowreference': 'PN789012',
            'amount': '75.00',
            'status': 'Paid',
        })
        tx.process_paynow_payload(paid_payload, source='poll', verify_with_poll=False)
        self.assertEqual(tx.state, 'posted')
        self.assertEqual(invoice.amount_residual, 0.0)

    def test_06_auto_provision_journals_and_mappings(self):
        self.env['paynow.journal.mapping']._ensure_default_journals_and_mappings(self.company)
        expected_names = {
            'EcoCash USD', 'EcoCash ZWG', 'OneMoney USD', 'Bank USD', 'Bank ZWG',
        }
        journals = self.env['account.journal'].search([
            ('company_id', '=', self.company.id),
            ('name', 'in', list(expected_names)),
        ])
        self.assertEqual(set(journals.mapped('name')), expected_names)
        for journal in journals:
            self.assertTrue(journal.inbound_payment_method_line_ids.mapped('payment_account_id'))
            self.assertTrue(journal.outbound_payment_method_line_ids.mapped('payment_account_id'))

        method_onemoney = self.env.ref('odoo_paynow.paynow_method_onemoney')
        merchant_all = self.env['paynow.merchant'].create({
            'name': 'Auto-Mapped Dual Currency Merchant',
            'company_id': self.company.id,
            'mode': 'test',
            'integration_id': '77777',
            'integration_key': 'auto-map-secret',
            'currency_ids': [(6, 0, [self.usd.id, self.zwg.id])],
            'payment_method_ids': [(6, 0, [self.method_ecocash.id, method_onemoney.id, self.method_bank.id])],
        })
        self.assertEqual(len(merchant_all.journal_mapping_ids), 5)

    def test_07_test_vs_live_mode_auth_email(self):
        self.merchant_usd.write({
            'mode': 'test',
            'test_auth_email': 'merchant-test@example.com',
        })
        tx_test = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_id': self.ecocash_journal.id,
            'amount': 15.0,
            'payer_phone': '0771234567',
            'payer_email': 'customer@example.com',
        })
        init_resp = self._signed_payload({'status': 'Ok', 'pollurl': 'https://www.paynow.co.zw/poll/1'})
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_mobile_transaction',
            return_value=init_resp,
        ) as mock_mobile:
            tx_test.action_initiate_paynow(base_url='https://example.com')
            self.assertEqual(mock_mobile.call_args.kwargs['auth_email'], 'merchant-test@example.com')

        self.merchant_usd.write({'mode': 'live'})
        tx_live = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_id': self.ecocash_journal.id,
            'amount': 15.0,
            'payer_phone': '0771234567',
            'payer_email': 'customer@example.com',
        })
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_mobile_transaction',
            return_value=init_resp,
        ) as mock_mobile_live:
            tx_live.action_initiate_paynow(base_url='https://example.com')
            self.assertEqual(mock_mobile_live.call_args.kwargs['auth_email'], 'customer@example.com')

    def test_08_input_validations_and_safeguards(self):
        base_vals = {
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_id': self.ecocash_journal.id,
            'amount': 10.0,
        }
        with self.assertRaises(ValidationError):
            self.env['paynow.transaction'].create(dict(base_vals, payer_phone='077123456789'))
        with self.assertRaises(ValidationError):
            self.env['paynow.transaction'].create(dict(base_vals, payer_phone='1234567890'))
        with self.assertRaises(ValidationError):
            self.env['paynow.transaction'].create(dict(base_vals, payer_email='not-an-email'))
        with self.assertRaises(ValidationError):
            self.env['paynow.transaction'].create(dict(base_vals, amount=-5.0))

    def test_09_settlement_csv_match_and_payment_paid_state(self):
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_ecocash.id,
            'journal_id': self.ecocash_journal.id,
            'clearing_account_id': self.clearing_account.id,
            'amount': 60.0,
            'payer_phone': '0771234567',
            'state': 'pending',
        })
        paid_payload = self._signed_payload({
            'reference': tx.name,
            'paynowreference': 'PNCSV999',
            'amount': '60.00',
            'status': 'Paid',
        })
        tx.process_paynow_payload(paid_payload, source='poll', verify_with_poll=False)
        self.assertEqual(tx.payment_id.state, 'in_process')

        csv_content = 'Date,Reference,Amount\n2026-11-24,PNCSV999,60.00\n'.encode('utf-8')
        settlement = self.env['paynow.settlement'].create({
            'company_id': self.company.id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'bank_journal_id': self.bank_journal.id,
            'clearing_account_id': self.clearing_account.id,
            'fee_account_id': self.fee_account.id,
            'fee_amount': 1.50,
            'statement_file': base64.b64encode(csv_content),
            'statement_filename': 'ecocash_statement.csv',
        })
        settlement.action_match_statement_csv()
        self.assertIn(tx, settlement.transaction_ids)

        settlement.action_post_settlement()
        self.assertEqual(tx.payment_id.state, 'paid')
        self.assertTrue(tx.is_settled)

    def test_10_hosted_checkout_uses_web_flow_and_requires_browser_url(self):
        tx = self.env['paynow.transaction'].create({
            'company_id': self.company.id,
            'partner_id': self.customer.id,
            'customer_payment_id': self.customer.odoo_paynow_customer_id,
            'merchant_id': self.merchant_usd.id,
            'currency_id': self.usd.id,
            'payment_method_id': self.method_bank.id,
            'journal_id': self.bank_journal.id,
            'amount': 25.0,
            'description': 'Account top-up',
            'payer_email': 'payer@example.com',
        })
        init_resp = self._signed_payload({
            'status': 'Ok',
            'browserurl': 'https://www.paynow.co.zw/payment/checkout/example',
            'pollurl': 'https://www.paynow.co.zw/interface/checkpayment/example',
        })
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_web_transaction',
            return_value=init_resp,
        ) as mock_web, patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_mobile_transaction',
        ) as mock_mobile:
            tx.action_initiate_paynow(base_url='https://example.com')

        self.assertEqual(tx.redirect_url, init_resp['browserurl'])
        mock_mobile.assert_not_called()
        self.assertIn(
            f'Customer Payment ID: {self.customer.odoo_paynow_customer_id}',
            mock_web.call_args.kwargs['additional_info'],
        )

        tx_missing_url = tx.copy({'state': 'draft'})
        with patch(
            'odoo.addons.odoo_paynow.services.paynow_client.PaynowClient.initiate_web_transaction',
            return_value=self._signed_payload({'status': 'Ok', 'pollurl': 'https://paynow.test/poll'}),
        ), self.assertRaises(PaynowError):
            tx_missing_url.action_initiate_paynow(base_url='https://example.com')

    def test_11_manifest_has_only_standard_odoo_dependencies(self):
        module = self.env['ir.module.module'].search([('name', '=', 'odoo_paynow')], limit=1)
        self.assertTrue(module)
        self.assertEqual(
            set(module.dependencies_id.mapped('name')),
            {'base', 'contacts', 'account', 'mail', 'portal', 'website'},
        )
