import re
import secrets
import string

from psycopg2 import IntegrityError

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

CUSTOMER_ID_PATTERN = re.compile(r'^[A-Z][0-9]{6}[A-Z]$')
UPPER_LETTERS = string.ascii_uppercase
DIGITS = string.digits


def generate_customer_payment_id() -> str:
    """Generate a cryptographically random 8-character ID matching ^[A-Z][0-9]{6}[A-Z]$."""
    first = secrets.choice(UPPER_LETTERS)
    middle = ''.join(secrets.choice(DIGITS) for _ in range(6))
    last = secrets.choice(UPPER_LETTERS)
    return f'{first}{middle}{last}'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    odoo_paynow_customer_id = fields.Char(
        string='Customer Payment ID',
        size=8,
        copy=False,
        index=True,
        readonly=True,
        tracking=True,
        help='Unique 8-character Customer Payment ID used on the public Paynow payment portal.',
    )
    odoo_paynow_eligible = fields.Boolean(
        string='Paynow Payment Eligible',
        default=True,
        tracking=True,
        help='Allow this customer to initiate payments via the public Paynow portal.',
    )
    odoo_paynow_transaction_ids = fields.One2many(
        'paynow.transaction',
        'partner_id',
        string='Paynow Transactions',
    )
    odoo_paynow_transaction_count = fields.Integer(
        string='Paynow Transactions Count',
        compute='_compute_odoo_paynow_transaction_count',
    )

    _paynow_customer_id_uniq = models.Constraint(
        'UNIQUE(odoo_paynow_customer_id)',
        'Customer Payment ID must be unique across all contacts.',
    )

    def _compute_odoo_paynow_transaction_count(self):
        counts = {}
        if self.ids:
            grouped = self.env['paynow.transaction']._read_group(
                [('partner_id', 'in', self.ids)],
                ['partner_id'],
                ['__count'],
            )
            counts = {partner.id: count for partner, count in grouped}
        for partner in self:
            partner.odoo_paynow_transaction_count = counts.get(partner.id, 0)

    @api.constrains('odoo_paynow_customer_id')
    def _check_odoo_paynow_customer_id_format(self):
        for partner in self:
            cid = partner.odoo_paynow_customer_id
            if cid and not CUSTOMER_ID_PATTERN.match(cid):
                raise ValidationError(_(
                    'Customer Payment ID "%s" must contain one letter, six digits, and one '
                    'final letter (for example R127645T).',
                    cid,
                ))

    @api.model
    def _is_paynow_id_eligible_vals(self, vals):
        """Determine whether a partner being created should receive a Customer Payment ID."""
        if vals.get('odoo_paynow_eligible') is False:
            return False
        partner_type = vals.get('type', 'contact')
        if partner_type not in ('contact', 'invoice', False):
            return False
        # Exclude internal user-only child addresses unless explicitly marked eligible
        if vals.get('parent_id') and not vals.get('is_company') and vals.get('customer_rank', 0) <= 0:
            return False
        return True

    def _generate_unique_paynow_id(self, max_attempts=50):
        """Generate a unique Customer Payment ID checking existing DB records."""
        for _attempt in range(max_attempts):
            candidate = generate_customer_payment_id()
            if not self.sudo().search_count([('odoo_paynow_customer_id', '=', candidate)]):
                return candidate
        raise ValidationError(_('Unable to allocate a unique Customer Payment ID after %s attempts.', max_attempts))

    @api.model_create_multi
    def create(self, vals_list):
        prepared_list = []
        for vals in vals_list:
            vals_copy = dict(vals)
            if not vals_copy.get('odoo_paynow_customer_id') and self._is_paynow_id_eligible_vals(vals_copy):
                vals_copy['odoo_paynow_customer_id'] = self._generate_unique_paynow_id()
            prepared_list.append(vals_copy)

        # Retry safely if a concurrent transaction grabbed the same candidate ID
        for attempt in range(5):
            try:
                with self.env.cr.savepoint():
                    return super().create(prepared_list)
            except IntegrityError as exc:
                if 'odoo_paynow_customer_id' not in str(exc) or attempt == 4:
                    raise
                for vals_copy in prepared_list:
                    if vals_copy.get('odoo_paynow_customer_id'):
                        vals_copy['odoo_paynow_customer_id'] = self._generate_unique_paynow_id()

    def write(self, vals):
        if 'odoo_paynow_customer_id' in vals and not self.env.context.get('allow_paynow_id_write'):
            if not self.env.su:
                raise AccessError(_(
                    'Customer Payment IDs are permanent and cannot be edited manually. '
                    'Use the manager regeneration action if an administrative override is required.'
                ))
        return super().write(vals)

    def action_regenerate_paynow_customer_id(self):
        """Allow Paynow Managers to generate/regenerate a Customer Payment ID."""
        if not self.env.user.has_group('odoo_paynow.group_paynow_manager') and not self.env.su:
            raise AccessError(_('Only Paynow Managers can regenerate Customer Payment IDs.'))
        for partner in self:
            new_id = partner._generate_unique_paynow_id()
            partner.sudo().with_context(allow_paynow_id_write=True).write({
                'odoo_paynow_customer_id': new_id,
            })
        return True

    def action_view_paynow_transactions(self):
        self.ensure_one()
        return {
            'name': _('Paynow Transactions'),
            'type': 'ir.actions.act_window',
            'res_model': 'paynow.transaction',
            'view_mode': 'list,form',
            'domain': [('partner_id', '=', self.id)],
            'context': {'default_partner_id': self.id},
        }

    def _is_paynow_eligible_for_company(self, company):
        """Validate that the customer is active, eligible, and belongs to/is shared with company."""
        self.ensure_one()
        if not self.active or not self.odoo_paynow_eligible:
            return False
        if self.company_id and self.company_id != company:
            return False
        return True

    @api.model
    def _backfill_paynow_customer_ids(self):
        """Assign Customer Payment IDs to existing eligible contacts missing one."""
        eligible_partners = self.sudo().with_context(active_test=False).search([
            ('odoo_paynow_customer_id', '=', False),
            ('odoo_paynow_eligible', '=', True),
            ('type', 'in', ('contact', 'invoice', False)),
            '|', ('parent_id', '=', False), ('is_company', '=', True),
        ])
        for partner in eligible_partners:
            new_id = partner._generate_unique_paynow_id()
            partner.with_context(allow_paynow_id_write=True).write({
                'odoo_paynow_customer_id': new_id,
            })
