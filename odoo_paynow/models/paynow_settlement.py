import base64
import csv
import io

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class PaynowSettlement(models.Model):
    _name = 'paynow.settlement'
    _description = 'Paynow Bank Settlement & Reconciliation'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'settlement_date desc, id desc'

    name = fields.Char(
        string='Settlement Reference',
        required=True,
        copy=False,
        default=lambda self: _('New'),
        index=True,
    )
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
    )
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        required=True,
    )
    settlement_date = fields.Date(
        string='Settlement Date',
        required=True,
        default=fields.Date.context_today,
    )
    bank_reference = fields.Char(string='Bank / Paynow Payout Reference')
    bank_journal_id = fields.Many2one(
        'account.journal',
        string='Settlement Bank Journal',
        required=True,
        check_company=True,
        domain="[('company_id', '=', company_id), ('type', '=', 'bank')]",
    )
    clearing_account_id = fields.Many2one(
        'account.account',
        string='Paynow Clearing Account',
        required=True,
        check_company=True,
    )
    fee_account_id = fields.Many2one(
        'account.account',
        string='Processing Fee Account',
        check_company=True,
    )
    transaction_ids = fields.One2many(
        'paynow.transaction',
        'settlement_id',
        string='Settled Transactions',
        domain=(
            "[('company_id', '=', company_id), ('currency_id', '=', currency_id), "
            "('state', '=', 'posted'), ('settlement_id', '=', False)]"
        ),
    )
    gross_amount = fields.Monetary(
        string='Gross Amount',
        currency_field='currency_id',
        compute='_compute_amounts',
        store=True,
    )
    fee_amount = fields.Monetary(
        string='Processing Fees',
        currency_field='currency_id',
        default=0.0,
    )
    net_amount = fields.Monetary(
        string='Net Bank Settlement',
        currency_field='currency_id',
        compute='_compute_amounts',
        store=True,
    )
    move_id = fields.Many2one(
        'account.move',
        string='Settlement Journal Entry',
        readonly=True,
        copy=False,
    )
    statement_file = fields.Binary(string='Bank / Paynow Statement (CSV)', attachment=False)
    statement_filename = fields.Char(string='Statement Filename')
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('posted', 'Posted'),
            ('reconciled', 'Reconciled'),
        ],
        string='Status',
        default='draft',
        required=True,
        tracking=True,
    )

    @api.depends('transaction_ids.amount', 'fee_amount')
    def _compute_amounts(self):
        for rec in self:
            gross = sum(rec.transaction_ids.mapped('amount'))
            rec.gross_amount = gross
            rec.net_amount = gross - rec.fee_amount

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                company_id = vals.get('company_id') or self.env.company.id
                vals['name'] = (
                    self.env['ir.sequence'].with_company(company_id).next_by_code('paynow.settlement')
                    or _('New')
                )
        return super().create(vals_list)

    def action_post_settlement(self):
        """Create settlement journal entry (Debit Bank, Debit Fees, Credit Clearing) and reconcile clearing lines."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only draft settlements can be posted.'))
            if not rec.transaction_ids:
                raise ValidationError(_('Select at least one posted Paynow transaction to settle.'))
            if rec.fee_amount < 0 or rec.net_amount < 0:
                raise ValidationError(_('Fee amount cannot be negative or exceed gross settlement amount.'))
            if rec.fee_amount > 0 and not rec.fee_account_id:
                raise ValidationError(_('Please configure a Processing Fee Account when fees are non-zero.'))

            bank_account = rec.bank_journal_id.default_account_id
            if not bank_account:
                raise ValidationError(_(
                    'Settlement bank journal "%s" has no default account.',
                    rec.bank_journal_id.name,
                ))

            line_vals = [
                (0, 0, {
                    'name': f'Paynow Settlement {rec.name}',
                    'account_id': bank_account.id,
                    'debit': rec.net_amount,
                    'credit': 0.0,
                    'currency_id': rec.currency_id.id,
                }),
                (0, 0, {
                    'name': f'Clear Paynow Receipts {rec.name}',
                    'account_id': rec.clearing_account_id.id,
                    'debit': 0.0,
                    'credit': rec.gross_amount,
                    'currency_id': rec.currency_id.id,
                }),
            ]
            if rec.fee_amount > 0:
                line_vals.append((0, 0, {
                    'name': f'Paynow Processing Fees {rec.name}',
                    'account_id': rec.fee_account_id.id,
                    'debit': rec.fee_amount,
                    'credit': 0.0,
                    'currency_id': rec.currency_id.id,
                }))

            move = self.env['account.move'].with_company(rec.company_id).create({
                'move_type': 'entry',
                'journal_id': rec.bank_journal_id.id,
                'date': rec.settlement_date,
                'ref': rec.bank_reference or rec.name,
                'line_ids': line_vals,
            })
            move.action_post()

            # Attempt to reconcile clearing account lines if account is marked reconcilable
            if rec.clearing_account_id.reconcile:
                payment_moves = rec.transaction_ids.mapped('payment_id.move_id')
                clearing_lines = (move.line_ids + payment_moves.line_ids).filtered(
                    lambda line: line.account_id == rec.clearing_account_id and not line.reconciled
                )
                if clearing_lines:
                    clearing_lines.reconcile()
                    new_state = 'reconciled'
                else:
                    new_state = 'posted'
            else:
                new_state = 'posted'

            rec.write({'move_id': move.id, 'state': new_state})
            # Transition linked In Process payments to Paid once settled
            in_process_payments = rec.transaction_ids.mapped('payment_id').filtered(
                lambda p: p.state == 'in_process'
            )
            if in_process_payments:
                in_process_payments.sudo().action_validate()
        return True

    def action_match_statement_csv(self):
        """Parse uploaded Bank/Paynow/EcoCash CSV statement and match unsettled transactions by reference."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Statement matching is only available on draft settlements.'))
            if not rec.statement_file:
                raise UserError(_('Please upload a CSV statement file first.'))

            raw_bytes = base64.b64decode(rec.statement_file)
            text = raw_bytes.decode('utf-8-sig', errors='replace')
            tokens = set()
            for row in csv.reader(io.StringIO(text)):
                for cell in row:
                    val = (cell or '').strip()
                    if val:
                        tokens.add(val)

            if not tokens:
                raise UserError(_('No references found in the uploaded CSV statement.'))

            candidates = self.env['paynow.transaction'].search([
                ('company_id', '=', rec.company_id.id),
                ('currency_id', '=', rec.currency_id.id),
                ('state', '=', 'posted'),
                ('settlement_id', '=', False),
                '|',
                ('name', 'in', list(tokens)),
                ('paynow_reference', 'in', list(tokens)),
            ])
            if not candidates:
                raise UserError(_('No matching unsettled Paynow transactions were found in the uploaded CSV.'))

            rec.write({'transaction_ids': [(4, tx.id) for tx in candidates]})
            rec.message_post(body=_('Matched %s Paynow transaction(s) from CSV statement.', len(candidates)))
        return True
