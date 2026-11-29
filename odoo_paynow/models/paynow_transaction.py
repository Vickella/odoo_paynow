import logging
import math
import re
import secrets
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools.float_utils import float_compare

from ..services.paynow_client import (
    PaynowClient,
    PaynowError,
    PaynowHashError,
    mask_sensitive_value,
    normalize_paynow_status,
    verify_paynow_hash,
)

_logger = logging.getLogger(__name__)


class PaynowTransactionLog(models.Model):
    _name = 'paynow.transaction.log'
    _description = 'Paynow Transaction Event Log'
    _order = 'create_date desc, id desc'

    transaction_id = fields.Many2one(
        'paynow.transaction',
        string='Transaction',
        required=True,
        ondelete='cascade',
        index=True,
    )
    event_type = fields.Selection(
        [
            ('initiate', 'Initiation'),
            ('callback', 'Webhook Callback'),
            ('poll', 'Status Poll'),
            ('accounting', 'Accounting Posting'),
            ('error', 'Error'),
        ],
        required=True,
    )
    status_reported = fields.Char(string='Reported Status')
    hash_valid = fields.Boolean(string='Hash Valid')
    message = fields.Text(string='Details')


class PaynowTransaction(models.Model):
    _name = 'paynow.transaction'
    _description = 'Paynow Payment Transaction'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc, id desc'

    name = fields.Char(
        string='Transaction Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
        index=True,
    )
    access_token = fields.Char(
        string='Public Access Token',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: secrets.token_urlsafe(32),
        index=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    partner_id = fields.Many2one(
        'res.partner',
        string='Customer',
        required=True,
        ondelete='restrict',
        index=True,
        tracking=True,
    )
    customer_payment_id = fields.Char(
        string='Customer Payment ID',
        size=8,
        required=True,
        index=True,
    )
    merchant_id = fields.Many2one(
        'paynow.merchant',
        string='Merchant Integration',
        required=True,
        ondelete='restrict',
    )
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        required=True,
        ondelete='restrict',
    )
    payment_method_id = fields.Many2one(
        'paynow.payment.method',
        string='Payment Method',
        required=True,
        ondelete='restrict',
    )
    journal_mapping_id = fields.Many2one(
        'paynow.journal.mapping',
        string='Journal Mapping',
        ondelete='restrict',
    )
    journal_id = fields.Many2one(
        'account.journal',
        string='Accounting Journal',
        required=True,
        ondelete='restrict',
        help='Snapshot of the mapped Odoo journal at transaction initiation.',
    )
    clearing_account_id = fields.Many2one(
        'account.account',
        string='Clearing Account',
        ondelete='restrict',
        help='Snapshot of the Paynow clearing / outstanding receipts account.',
    )
    amount = fields.Monetary(
        string='Amount',
        currency_field='currency_id',
        required=True,
        tracking=True,
    )
    description = fields.Char(string='Payment Description')
    payer_phone = fields.Char(string='Payer Mobile')
    payer_email = fields.Char(string='Payer Email')

    invoice_id = fields.Many2one(
        'account.move',
        string='Linked Invoice',
        domain="[('move_type', '=', 'out_invoice'), ('partner_id', '=', partner_id)]",
        ondelete='restrict',
    )
    payment_id = fields.Many2one(
        'account.payment',
        string='Odoo Customer Payment',
        readonly=True,
        copy=False,
        ondelete='restrict',
    )
    settlement_id = fields.Many2one(
        'paynow.settlement',
        string='Bank Settlement',
        readonly=True,
        copy=False,
        ondelete='set null',
    )

    paynow_reference = fields.Char(string='Paynow Reference', copy=False, index=True, tracking=True)
    poll_url = fields.Char(string='Paynow Poll URL', copy=False)
    redirect_url = fields.Char(string='Paynow Redirect URL', copy=False)
    paynow_status = fields.Char(string='Last Paynow Status', copy=False, tracking=True)

    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('initiated', 'Initiated'),
            ('pending', 'Pending'),
            ('confirmed', 'Confirmed'),
            ('posted', 'Accounting Posted'),
            ('failed', 'Failed'),
            ('cancelled', 'Cancelled'),
            ('expired', 'Expired'),
            ('requires_review', 'Requires Review'),
            ('refunded', 'Refunded'),
        ],
        string='Status',
        default='draft',
        required=True,
        index=True,
        tracking=True,
    )
    initiated_at = fields.Datetime(string='Initiated At', readonly=True)
    confirmed_at = fields.Datetime(string='Confirmed At', readonly=True)
    posted_at = fields.Datetime(string='Posted At', readonly=True)
    last_polled_at = fields.Datetime(string='Last Polled At', readonly=True)
    poll_count = fields.Integer(string='Poll Attempts', default=0, readonly=True)
    failure_reason = fields.Text(string='Failure / Review Reason', readonly=True)
    receipt_number = fields.Char(string='Receipt Number', compute='_compute_receipt_number', store=True)
    is_settled = fields.Boolean(string='Settled', compute='_compute_is_settled', store=True)

    log_ids = fields.One2many('paynow.transaction.log', 'transaction_id', string='Audit Logs')

    _name_uniq = models.Constraint('UNIQUE(name)', 'Transaction reference must be unique.')
    _token_uniq = models.Constraint('UNIQUE(access_token)', 'Transaction access token must be unique.')
    _payment_uniq = models.Constraint(
        'UNIQUE(payment_id)',
        'An Odoo payment can only be linked to one Paynow transaction.',
    )

    @api.constrains('amount', 'payer_phone', 'payer_email')
    def _check_input_safeguards(self):
        for tx in self:
            if not math.isfinite(tx.amount) or tx.amount <= 0:
                raise ValidationError(_('Payment amount must be a positive finite number.'))
            if tx.payer_phone and not re.match(r'^07[0-9]{8}$', tx.payer_phone):
                raise ValidationError(_(
                    'Mobile number must be exactly 10 digits starting with 07 (e.g. 0771234567).'
                ))
            invalid_email = tx.payer_email and (
                len(tx.payer_email) > 120
                or not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', tx.payer_email)
            )
            if invalid_email:
                raise ValidationError(_('Invalid payer email address.'))

    @api.depends('name', 'state')
    def _compute_receipt_number(self):
        for tx in self:
            tx.receipt_number = f'RCPT-{tx.name}' if tx.state == 'posted' and tx.name else False

    @api.depends('settlement_id', 'settlement_id.state')
    def _compute_is_settled(self):
        for tx in self:
            tx.is_settled = bool(tx.settlement_id and tx.settlement_id.state in ('posted', 'reconciled'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                company_id = vals.get('company_id') or self.env.company.id
                vals['name'] = (
                    self.env['ir.sequence'].with_company(company_id).next_by_code('paynow.transaction')
                    or _('New')
                )
        return super().create(vals_list)

    def _add_log(self, event_type, status_reported='', hash_valid=False, message=''):
        self.ensure_one()
        self.env['paynow.transaction.log'].sudo().create({
            'transaction_id': self.id,
            'event_type': event_type,
            'status_reported': status_reported or '',
            'hash_valid': hash_valid,
            'message': message or '',
        })

    def _get_paynow_client(self) -> PaynowClient:
        self.ensure_one()
        merchant = self.merchant_id.sudo()
        return PaynowClient(merchant.integration_id, merchant.integration_key)

    def action_initiate_paynow(self, base_url=None):
        """Initiate the transaction with Paynow and store pollurl/redirecturl."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Only draft transactions can be initiated.'))

        merchant = self.merchant_id.sudo()
        if self.amount < merchant.min_amount or (merchant.max_amount and self.amount > merchant.max_amount):
            raise ValidationError(_(
                'Payment amount must be between %(min)s and %(max)s %(curr)s.',
                min=merchant.min_amount,
                max=merchant.max_amount,
                curr=self.currency_id.name,
            ))

        return_url, result_url = merchant.get_effective_urls(base_url, self.access_token)
        client = self._get_paynow_client()

        # Paynow may display additionalinfo on its hosted journey and proof of payment.
        # Always include the customer-facing payment ID so the payer and merchant can reconcile it.
        info_parts = [f'Customer Payment ID: {self.customer_payment_id}']
        if self.description:
            info_parts.append(self.description)
        info_parts.append(f'Transaction: {self.name}')
        info = ' | '.join(info_parts)[:200]
        auth_email = (
            (merchant.mode == 'test' and merchant.test_auth_email)
            or self.payer_email
            or self.partner_id.email
            or self.company_id.email
            or ''
        )
        try:
            if self.payment_method_id.flow_type == 'express_mobile':
                if not self.payer_phone:
                    raise ValidationError(_('A mobile number is required for %s.', self.payment_method_id.name))
                if not auth_email:
                    raise ValidationError(_(
                        'An email address is required for Paynow mobile checkout. '
                        'Please enter an email address or configure a Test Mode Merchant Email.'
                    ))
                resp = client.initiate_mobile_transaction(
                    reference=self.name,
                    amount=self.amount,
                    phone=self.payer_phone,
                    method=self.payment_method_id.paynow_method_code or self.payment_method_id.code,
                    return_url=return_url,
                    result_url=result_url,
                    additional_info=info,
                    auth_email=auth_email,
                )
            else:
                resp = client.initiate_web_transaction(
                    reference=self.name,
                    amount=self.amount,
                    return_url=return_url,
                    result_url=result_url,
                    additional_info=info,
                    auth_email=auth_email,
                )
            if not resp.get('pollurl'):
                raise PaynowError(_('Paynow returned no status poll URL. The payment was not started safely.'))
            if self.payment_method_id.flow_type == 'hosted_checkout' and not resp.get('browserurl'):
                raise PaynowError(_('Paynow returned no hosted checkout URL. Please try again.'))
        except PaynowError as exc:
            self.write({
                'state': 'failed',
                'failure_reason': str(exc),
                'paynow_status': 'Error',
            })
            self._add_log('initiate', status_reported='Error', hash_valid=False, message=str(exc))
            raise

        self.write({
            'state': 'pending',
            'initiated_at': fields.Datetime.now(),
            'poll_url': resp.get('pollurl') or '',
            'redirect_url': resp.get('browserurl') or '',
            'paynow_reference': resp.get('paynowreference') or '',
            'paynow_status': resp.get('status') or 'Ok',
        })
        self._add_log(
            'initiate',
            status_reported=resp.get('status', 'Ok'),
            hash_valid=True,
            message=f"Initiated {self.payment_method_id.code} for {mask_sensitive_value(self.payer_phone)}",
        )
        return resp

    def process_paynow_payload(self, payload: dict, source: str = 'callback', verify_with_poll: bool = True):
        """Idempotently verify a Paynow callback/poll payload and trigger accounting on confirmed payment."""
        self.ensure_one()
        # Acquire row-level lock to prevent concurrent duplicate callbacks/polls
        self.env.cr.execute('SELECT id FROM paynow_transaction WHERE id = %s FOR UPDATE', (self.id,))
        self.invalidate_recordset()

        merchant = self.merchant_id.sudo()
        if not verify_paynow_hash(payload, merchant.integration_key):
            self._add_log(
                source,
                status_reported=payload.get('status', ''),
                hash_valid=False,
                message='Invalid SHA-512 hash rejected.',
            )
            raise PaynowHashError('Invalid Paynow signature hash.')

        # If payload arrived via unauthenticated webhook, independently poll Paynow when poll_url exists
        verified_data = dict(payload)
        if verify_with_poll and source == 'callback' and self.poll_url:
            client = self._get_paynow_client()
            verified_data = client.poll_transaction(self.poll_url)
            self.write({'last_polled_at': fields.Datetime.now(), 'poll_count': self.poll_count + 1})

        # Verify reference & amount integrity
        reported_ref = (verified_data.get('reference') or '').strip()
        if reported_ref and reported_ref != self.name:
            msg = f'Reference mismatch: expected {self.name}, got {reported_ref}'
            self._add_log(source, status_reported=verified_data.get('status', ''), hash_valid=True, message=msg)
            raise ValidationError(_(msg))

        reported_amount_str = verified_data.get('amount')
        if reported_amount_str not in (None, ''):
            try:
                reported_amount = float(reported_amount_str)
            except ValueError as exc:
                raise ValidationError(_('Invalid amount in Paynow response.')) from exc
            if float_compare(reported_amount, self.amount, precision_rounding=self.currency_id.rounding) != 0:
                msg = f'Amount mismatch: expected {self.amount:.2f}, got {reported_amount:.2f}'
                self.write({'state': 'requires_review', 'failure_reason': msg})
                self._add_log(source, status_reported=verified_data.get('status', ''), hash_valid=True, message=msg)
                raise ValidationError(_(msg))

        raw_status = verified_data.get('status') or ''
        normalized = normalize_paynow_status(raw_status)
        paynow_ref = verified_data.get('paynowreference') or self.paynow_reference

        self._add_log(
            source,
            status_reported=raw_status,
            hash_valid=True,
            message=f'Verified status={raw_status} (normalized={normalized}), paynow_ref={paynow_ref}',
        )

        # Already posted: idempotent return
        if self.state == 'posted' and self.payment_id:
            return self.state

        if normalized == 'paid':
            vals = {
                'paynow_status': raw_status,
                'paynow_reference': paynow_ref,
            }
            if not self.confirmed_at:
                vals['confirmed_at'] = fields.Datetime.now()
            if self.state not in ('confirmed', 'posted'):
                vals['state'] = 'confirmed'
            self.write(vals)
            self._create_and_post_accounting_payment()
        elif normalized == 'cancelled':
            if self.state not in ('confirmed', 'posted'):
                self.write({'state': 'cancelled', 'paynow_status': raw_status, 'paynow_reference': paynow_ref})
        elif normalized == 'failed':
            if self.state not in ('confirmed', 'posted'):
                self.write({'state': 'failed', 'paynow_status': raw_status, 'paynow_reference': paynow_ref})
        else:
            self.write({'paynow_status': raw_status, 'paynow_reference': paynow_ref})

        return self.state

    def _create_and_post_accounting_payment(self):
        """Create and post exactly one inbound account.payment for a confirmed transaction."""
        self.ensure_one()
        if self.state not in ('confirmed', 'requires_review'):
            return False

        # Idempotency guard: never create a second payment if one already exists
        if self.payment_id:
            if self.payment_id.state in ('in_process', 'paid'):
                self.write({
                    'state': 'posted',
                    'posted_at': self.posted_at or fields.Datetime.now(),
                    'failure_reason': False,
                })
                return self.payment_id
            raise UserError(_(
                'Linked payment %s exists in unexpected state %s.',
                self.payment_id.name,
                self.payment_id.state,
            ))

        try:
            with self.env.cr.savepoint():
                payment_vals = {
                    'payment_type': 'inbound',
                    'partner_type': 'customer',
                    'partner_id': self.partner_id.id,
                    'company_id': self.company_id.id,
                    'currency_id': self.currency_id.id,
                    'amount': self.amount,
                    'journal_id': self.journal_id.id,
                    'date': fields.Date.context_today(self),
                    'memo': f'Paynow {self.name} ({self.paynow_reference or self.customer_payment_id})',
                }
                if self.journal_mapping_id and self.journal_mapping_id.payment_method_line_id:
                    payment_vals['payment_method_line_id'] = self.journal_mapping_id.payment_method_line_id.id

                payment = self.env['account.payment'].with_company(self.company_id).sudo().create(payment_vals)
                if self.clearing_account_id:
                    payment.sudo().write({'outstanding_account_id': self.clearing_account_id.id})
                payment.sudo().action_post()

                # Reconcile against specific invoice if linked and open
                if self.invoice_id and self.invoice_id.state == 'posted' and self.invoice_id.amount_residual > 0:
                    dest_account = payment.destination_account_id
                    lines_to_reconcile = (payment.move_id.line_ids + self.invoice_id.line_ids).filtered(
                        lambda line: line.account_id == dest_account and not line.reconciled
                    )
                    if lines_to_reconcile:
                        lines_to_reconcile.reconcile()

                self.write({
                    'payment_id': payment.id,
                    'state': 'posted',
                    'posted_at': fields.Datetime.now(),
                    'failure_reason': False,
                })
                self._add_log(
                    'accounting',
                    status_reported='Posted',
                    hash_valid=True,
                    message=f'Created & posted payment {payment.name} on journal {self.journal_id.name}.',
                )
                return payment
        except Exception as exc:
            _logger.exception('Failed to post accounting for confirmed Paynow transaction %s', self.name)
            self.write({
                'state': 'requires_review',
                'failure_reason': str(exc),
            })
            self._add_log('error', status_reported='Posting Failed', hash_valid=True, message=str(exc))
            return False

    def action_poll_status(self):
        """Manually poll Paynow for current transaction status."""
        for tx in self:
            if not tx.poll_url:
                raise UserError(_('Transaction %s has no Paynow Poll URL.', tx.name))
            client = tx._get_paynow_client()
            data = client.poll_transaction(tx.poll_url)
            tx.write({'last_polled_at': fields.Datetime.now(), 'poll_count': tx.poll_count + 1})
            tx.process_paynow_payload(data, source='poll', verify_with_poll=False)
        return True

    def action_retry_posting(self):
        """Safely retry accounting posting for a confirmed transaction stuck in Requires Review."""
        for tx in self:
            if tx.state != 'requires_review':
                raise UserError(_('Only transactions in "Requires Review" can be retried.'))
            tx._create_and_post_accounting_payment()
        return True

    @api.model
    def _cron_poll_pending_transactions(self):
        """Scheduled job to poll pending transactions and expire stale ones."""
        now = fields.Datetime.now()
        pending_txs = self.sudo().search([
            ('state', 'in', ('initiated', 'pending')),
            ('poll_url', '!=', False),
        ], limit=50)
        for tx in pending_txs:
            merchant = tx.merchant_id.sudo()
            if tx.initiated_at and merchant.expiry_minutes:
                if now > tx.initiated_at + timedelta(minutes=merchant.expiry_minutes):
                    tx.write({'state': 'expired', 'paynow_status': 'Expired'})
                    tx._add_log('poll', status_reported='Expired', hash_valid=True, message='Expired after timeout.')
                    continue
            if tx.poll_count >= (merchant.max_poll_retries or 24):
                continue
            try:
                tx.action_poll_status()
            except Exception as exc:
                _logger.warning('Cron poll failed for %s: %s', tx.name, exc)
