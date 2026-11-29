import secrets

from odoo import fields, models, _
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    paynow_payment_token = fields.Char(
        string='Paynow Payment Token',
        copy=False,
        readonly=True,
        index=True,
    )
    paynow_payment_url = fields.Char(
        string='Paynow Invoice Payment URL',
        compute='_compute_paynow_payment_url',
    )
    paynow_transaction_ids = fields.One2many(
        'paynow.transaction',
        'invoice_id',
        string='Paynow Transactions',
    )

    def _compute_paynow_payment_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        for move in self:
            if move.paynow_payment_token and move.move_type == 'out_invoice':
                move.paynow_payment_url = f'{base_url}/paynow/invoice/{move.paynow_payment_token}'
            else:
                move.paynow_payment_url = False

    def action_generate_paynow_link(self):
        """Generate an unguessable public payment token for a posted customer invoice."""
        for move in self:
            if move.move_type != 'out_invoice' or move.state != 'posted':
                raise UserError(_('Paynow payment links can only be generated for posted customer invoices.'))
            if move.amount_residual <= 0:
                raise UserError(_('This invoice has no remaining balance to pay.'))
            if not move.paynow_payment_token:
                move.paynow_payment_token = secrets.token_urlsafe(32)
        return True
