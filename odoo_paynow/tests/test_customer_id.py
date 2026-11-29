import re
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, tagged

CID_REGEX = re.compile(r'^[A-Z][0-9]{6}[A-Z]$')


@tagged('post_install', '-at_install')
class TestCustomerPaymentId(TransactionCase):

    def test_01_auto_generation_and_format(self):
        partner = self.env['res.partner'].create({'name': 'Test Customer One'})
        cid = partner.odoo_paynow_customer_id
        self.assertTrue(cid, 'Eligible customer must receive a Customer Payment ID.')
        self.assertEqual(len(cid), 8)
        self.assertRegex(cid, CID_REGEX)

    def test_02_uniqueness_and_collision_retry(self):
        p1 = self.env['res.partner'].create({'name': 'Collision Customer 1'})
        existing_cid = p1.odoo_paynow_customer_id

        # Force first candidate to collide with p1, then return a fresh valid ID
        with patch(
            'odoo.addons.odoo_paynow.models.res_partner.generate_customer_payment_id',
            side_effect=[existing_cid, 'Z942001M'],
        ):
            p2 = self.env['res.partner'].create({'name': 'Collision Customer 2'})
        self.assertEqual(p2.odoo_paynow_customer_id, 'Z942001M')
        self.assertNotEqual(p1.odoo_paynow_customer_id, p2.odoo_paynow_customer_id)

    def test_03_immutability_for_normal_user(self):
        partner = self.env['res.partner'].create({'name': 'Immutable Customer'})
        normal_user = self.env['res.users'].create({
            'name': 'Normal Staff',
            'login': 'normal_staff_cid',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        with self.assertRaises(AccessError):
            partner.with_user(normal_user).write({'odoo_paynow_customer_id': 'A123456B'})

    def test_04_permanent_across_contact_updates(self):
        partner = self.env['res.partner'].create({'name': 'Original Name'})
        original_cid = partner.odoo_paynow_customer_id
        partner.write({'name': 'Updated Name', 'email': 'updated@example.com'})
        self.assertEqual(partner.odoo_paynow_customer_id, original_cid)

    def test_05_backfill_existing_customers(self):
        partner = self.env['res.partner'].create({'name': 'Backfill Target'})
        partner.sudo().with_context(allow_paynow_id_write=True).write({'odoo_paynow_customer_id': False})
        self.assertFalse(partner.odoo_paynow_customer_id)
        self.env['res.partner']._backfill_paynow_customer_ids()
        self.assertRegex(partner.odoo_paynow_customer_id, CID_REGEX)

    def test_06_invalid_format_rejected(self):
        partner = self.env['res.partner'].create({'name': 'Format Check'})
        with self.assertRaises(ValidationError):
            partner.sudo().with_context(allow_paynow_id_write=True).write({'odoo_paynow_customer_id': 'A12B456C'})
