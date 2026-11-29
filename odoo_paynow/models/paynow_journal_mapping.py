from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PaynowJournalMapping(models.Model):
    _name = 'paynow.journal.mapping'
    _description = 'Paynow Currency and Payment Method Journal Mapping'
    _order = 'company_id, currency_id, payment_method_id'

    name = fields.Char(string='Mapping Name', compute='_compute_name', store=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    merchant_id = fields.Many2one(
        'paynow.merchant',
        string='Merchant Integration',
        required=True,
        domain="[('company_id', '=', company_id)]",
        ondelete='cascade',
    )
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        required=True,
        domain=[('active', '=', True)],
    )
    payment_method_id = fields.Many2one(
        'paynow.payment.method',
        string='Payment Method',
        required=True,
    )
    journal_id = fields.Many2one(
        'account.journal',
        string='Odoo Accounting Journal',
        required=True,
        check_company=True,
        domain="[('company_id', '=', company_id), ('type', 'in', ('bank', 'cash'))]",
    )
    clearing_account_id = fields.Many2one(
        'account.account',
        string='Clearing / Outstanding Receipts Account',
        check_company=True,
        domain="[('account_type', 'in', ('asset_current', 'asset_cash'))]",
        help='Account debited when Paynow confirms customer payment, cleared upon bank settlement.',
    )
    payment_method_line_id = fields.Many2one(
        'account.payment.method.line',
        string='Journal Payment Method Line',
        domain="[('journal_id', '=', journal_id), ('payment_type', '=', 'inbound')]",
        help='Optional inbound payment method line on the selected journal.',
    )

    @api.depends('company_id.name', 'currency_id.name', 'payment_method_id.name', 'journal_id.name')
    def _compute_name(self):
        for rec in self:
            parts = [
                rec.currency_id.name or '',
                rec.payment_method_id.name or '',
                '->',
                rec.journal_id.name or '',
            ]
            rec.name = ' '.join(p for p in parts if p)

    @api.constrains('company_id', 'merchant_id', 'currency_id', 'payment_method_id', 'journal_id', 'active')
    def _check_mapping_consistency(self):
        for rec in self:
            if rec.merchant_id.company_id != rec.company_id:
                raise ValidationError(_('Merchant integration must belong to the same company as the mapping.'))
            if rec.journal_id.company_id != rec.company_id:
                raise ValidationError(_('Accounting journal must belong to the same company as the mapping.'))
            if rec.active and not rec.journal_id.active:
                raise ValidationError(_(
                    'Cannot use a disabled journal "%s" in an active mapping.',
                    rec.journal_id.display_name,
                ))
            if rec.currency_id not in rec.merchant_id.currency_ids:
                raise ValidationError(_(
                    'Currency "%s" is not enabled on merchant integration "%s".',
                    rec.currency_id.name,
                    rec.merchant_id.name,
                ))
            journal_currency = rec.journal_id.currency_id or rec.company_id.currency_id
            if journal_currency != rec.currency_id:
                raise ValidationError(_(
                    'Journal "%s" currency (%s) does not match mapping currency (%s).',
                    rec.journal_id.display_name,
                    journal_currency.name,
                    rec.currency_id.name,
                ))
            if rec.active:
                conflict = self.search_count([
                    ('id', '!=', rec.id),
                    ('active', '=', True),
                    ('company_id', '=', rec.company_id.id),
                    ('merchant_id', '=', rec.merchant_id.id),
                    ('currency_id', '=', rec.currency_id.id),
                    ('payment_method_id', '=', rec.payment_method_id.id),
                ])
                if conflict:
                    raise ValidationError(_(
                        'An active journal mapping already exists for %s / %s / %s.',
                        rec.merchant_id.name,
                        rec.currency_id.name,
                        rec.payment_method_id.name,
                    ))

    @api.constrains('journal_id', 'payment_method_line_id')
    def _check_payment_method_line(self):
        for rec in self:
            line = rec.payment_method_line_id
            if line and (line.journal_id != rec.journal_id or line.payment_type != 'inbound'):
                raise ValidationError(_(
                    'The journal payment method line must be an inbound method on the selected journal.'
                ))

    def write(self, vals):
        values = dict(vals)
        if 'journal_id' in values and 'payment_method_line_id' not in values:
            journal = self.env['account.journal'].browse(values['journal_id'])
            inbound_line = journal.inbound_payment_method_line_ids[:1]
            values['payment_method_line_id'] = inbound_line.id or False
        return super().write(values)

    @api.model
    def resolve_mapping(self, company, merchant, currency, payment_method):
        """Resolve exactly one active journal mapping or raise ValidationError."""
        mappings = self.sudo().search([
            ('active', '=', True),
            ('company_id', '=', company.id),
            ('merchant_id', '=', merchant.id),
            ('currency_id', '=', currency.id),
            ('payment_method_id', '=', payment_method.id),
        ])
        if not mappings:
            raise ValidationError(_(
                'No active Paynow journal mapping configured for %s (%s - %s).',
                merchant.name,
                currency.name,
                payment_method.name,
            ))
        if len(mappings) > 1:
            raise ValidationError(_(
                'Conflicting Paynow journal mappings found for %s (%s - %s).',
                merchant.name,
                currency.name,
                payment_method.name,
            ))
        return mappings[0]

    @api.model
    def _get_or_create_paynow_currency(self, code: str):
        Currency = self.env['res.currency'].sudo().with_context(active_test=False)
        currency = Currency.search([('name', '=', code)], limit=1)
        if not currency:
            currency = Currency.create({
                'name': code,
                'symbol': '$' if code == 'USD' else code,
                'rounding': 0.01,
                'active': True,
            })
        elif not currency.active:
            currency.active = True
        return currency

    @api.model
    def _get_or_create_clearing_account(self, company, name: str, base_code: int):
        Account = self.env['account.account'].sudo().with_company(company)
        existing = Account.search([
            ('company_ids', 'in', company.id),
            ('name', '=', name),
        ], limit=1)
        if existing:
            return existing
        code_num = base_code
        while Account.search_count([('company_ids', 'in', company.id), ('code', '=', str(code_num))]):
            code_num += 1
        return Account.create({
            'name': name,
            'code': str(code_num),
            'account_type': 'asset_current',
            'reconcile': True,
            'company_ids': [(4, company.id)],
        })

    @api.model
    def _ensure_default_journals_and_mappings(self, companies=None):
        """Provision default Paynow journals (incoming/outgoing accounts) and auto-create mappings."""
        target_companies = companies or self.env['res.company'].sudo().search([])
        usd = self._get_or_create_paynow_currency('USD')
        zwg = self._get_or_create_paynow_currency('ZWG')

        journal_specs = [
            ('EcoCash USD', 'ECOU', usd, 'ecocash'),
            ('EcoCash ZWG', 'ECOZ', zwg, 'ecocash'),
            ('OneMoney USD', 'ONEU', usd, 'onemoney'),
            ('Bank USD', 'BNKU', usd, 'bank_card'),
            ('Bank ZWG', 'BNKZ', zwg, 'bank_card'),
        ]
        Method = self.env['paynow.payment.method'].sudo()
        methods_by_code = {m.code: m for m in Method.search([])}

        for company in target_companies:
            incoming_acc = self._get_or_create_clearing_account(company, 'Paynow Outstanding Receipts', 105500)
            outgoing_acc = self._get_or_create_clearing_account(company, 'Paynow Outstanding Payments', 105600)
            Journal = self.env['account.journal'].sudo().with_company(company)

            created_journals = {}
            for j_name, j_code, curr, method_code in journal_specs:
                journal = Journal.search([
                    ('company_id', '=', company.id),
                    '|', ('code', '=', j_code), ('name', '=', j_name),
                ], limit=1)
                if not journal:
                    journal = Journal.create({
                        'name': j_name,
                        'code': j_code,
                        'type': 'bank',
                        'currency_id': curr.id,
                        'company_id': company.id,
                    })
                if journal.inbound_payment_method_line_ids:
                    journal.inbound_payment_method_line_ids.filtered(
                        lambda line: not line.payment_account_id
                    ).write({'payment_account_id': incoming_acc.id})
                if journal.outbound_payment_method_line_ids:
                    journal.outbound_payment_method_line_ids.filtered(
                        lambda line: not line.payment_account_id
                    ).write({'payment_account_id': outgoing_acc.id})
                created_journals[(curr.id, method_code)] = journal

            merchants = self.env['paynow.merchant'].sudo().search([
                ('company_id', '=', company.id),
                ('active', '=', True),
            ])
            for merchant in merchants:
                if not merchant.default_clearing_account_id:
                    merchant.default_clearing_account_id = incoming_acc.id
                for (curr_id, method_code), journal in created_journals.items():
                    method = methods_by_code.get(method_code)
                    if not method:
                        continue
                    if curr_id not in merchant.currency_ids.ids or method.id not in merchant.payment_method_ids.ids:
                        continue
                    exists = self.sudo().search_count([
                        ('company_id', '=', company.id),
                        ('merchant_id', '=', merchant.id),
                        ('currency_id', '=', curr_id),
                        ('payment_method_id', '=', method.id),
                    ])
                    if not exists:
                        inbound_line = journal.inbound_payment_method_line_ids[:1]
                        self.sudo().create({
                            'company_id': company.id,
                            'merchant_id': merchant.id,
                            'currency_id': curr_id,
                            'payment_method_id': method.id,
                            'journal_id': journal.id,
                            'clearing_account_id': incoming_acc.id,
                            'payment_method_line_id': inbound_line.id if inbound_line else False,
                        })
        return True
