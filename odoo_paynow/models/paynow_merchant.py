from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PaynowMerchant(models.Model):
    _name = 'paynow.merchant'
    _description = 'Paynow Merchant Integration'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'company_id, sequence, id'

    name = fields.Char(string='Merchant Profile Name', required=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
        tracking=True,
    )
    mode = fields.Selection(
        [
            ('test', 'Test / Sandbox'),
            ('live', 'Live / Production'),
        ],
        string='Mode',
        required=True,
        default='test',
        tracking=True,
    )
    test_auth_email = fields.Char(
        string='Test Mode Merchant Email',
        help='Registered Paynow account email used as authemail when Mode is Test / Sandbox '
             '(Paynow requires authemail to match the merchant email in test mode).',
    )
    integration_id = fields.Char(
        string='Paynow Integration ID',
        required=True,
        tracking=True,
        groups='odoo_paynow.group_paynow_manager',
    )
    integration_key = fields.Char(
        string='Paynow Integration Key',
        required=True,
        groups='odoo_paynow.group_paynow_manager',
        help='Secret Paynow Integration Key. Restricted to Paynow Managers and never logged.',
    )
    currency_ids = fields.Many2many(
        'res.currency',
        string='Accepted Currencies',
        required=True,
        domain=[('active', '=', True)],
    )
    payment_method_ids = fields.Many2many(
        'paynow.payment.method',
        string='Enabled Payment Methods',
        required=True,
    )
    return_url = fields.Char(
        string='Return URL Override',
        help='Optional override for Paynow returnurl. Defaults to this Odoo instance /paynow/return.',
    )
    result_url = fields.Char(
        string='Result URL Override',
        help='Optional override for Paynow resulturl webhook. Defaults to this Odoo instance /paynow/callback.',
    )
    min_amount = fields.Float(string='Minimum Payment Amount', default=1.0)
    max_amount = fields.Float(string='Maximum Payment Amount', default=100000.0)
    default_clearing_account_id = fields.Many2one(
        'account.account',
        string='Default Clearing Account',
        check_company=True,
        domain="[('account_type', 'in', ('asset_current', 'asset_cash'))]",
        help='Default Paynow Clearing / Outstanding Receipts account for this merchant integration.',
    )
    default_fee_account_id = fields.Many2one(
        'account.account',
        string='Default Processing Fee Account',
        check_company=True,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]",
        help='Expense account for Paynow settlement processing fees.',
    )
    default_instructions = fields.Text(
        string='Default Payment Instructions',
        translate=True,
    )
    max_poll_retries = fields.Integer(string='Max Status Poll Retries', default=24)
    poll_interval_minutes = fields.Integer(string='Poll Interval (Minutes)', default=2)
    expiry_minutes = fields.Integer(string='Pending Transaction Expiry (Minutes)', default=60)
    receipt_send_email = fields.Boolean(string='Email Verified Receipts', default=True)
    allow_overpayment = fields.Boolean(string='Allow Invoice Overpayment', default=False)

    journal_mapping_ids = fields.One2many(
        'paynow.journal.mapping',
        'merchant_id',
        string='Journal Mappings',
    )

    @api.constrains('min_amount', 'max_amount')
    def _check_amount_limits(self):
        for rec in self:
            if rec.min_amount < 0:
                raise ValidationError(_('Minimum payment amount cannot be negative.'))
            if rec.max_amount and rec.max_amount < rec.min_amount:
                raise ValidationError(_('Maximum payment amount must be greater than or equal to minimum amount.'))

    def get_effective_urls(self, base_url: str, access_token: str) -> tuple[str, str]:
        """Return (return_url, result_url) for a specific transaction."""
        self.ensure_one()
        base = (base_url or self.get_base_url()).rstrip('/')
        return_url = (self.return_url or f'{base}/paynow/status/{access_token}').strip()
        result_url = (self.result_url or f'{base}/paynow/callback/{self.id}').strip()
        return return_url, result_url

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['paynow.journal.mapping']._ensure_default_journals_and_mappings(records.mapped('company_id'))
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(k in vals for k in ('currency_ids', 'payment_method_ids', 'active')):
            self.env['paynow.journal.mapping']._ensure_default_journals_and_mappings(self.mapped('company_id'))
        return res

    def action_provision_journals_and_mappings(self):
        """Create default EcoCash/OneMoney/Bank USD & ZWG journals and map them to this merchant."""
        self.env['paynow.journal.mapping']._ensure_default_journals_and_mappings(self.mapped('company_id'))
        return True
