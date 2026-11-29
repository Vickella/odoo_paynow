import logging
import re
import time
from collections import defaultdict
from urllib.parse import urlencode

from odoo import http, _
from odoo.exceptions import ValidationError
from odoo.http import request

from ..services.paynow_client import PaynowError, PaynowHashError

_logger = logging.getLogger(__name__)

CUSTOMER_ID_RE = re.compile(r'^[A-Z][0-9]{6}[A-Z]$')
ZW_MOBILE_RE = re.compile(r'^07[0-9]{8}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_RATE_LIMIT_BUCKETS = defaultdict(list)


def _check_rate_limit(remote_addr: str, max_requests: int = 30, window_seconds: int = 60) -> bool:
    """Simple in-memory sliding window rate limiter per client IP."""
    now = time.monotonic()
    key = remote_addr or 'unknown'
    bucket = [ts for ts in _RATE_LIMIT_BUCKETS[key] if now - ts < window_seconds]
    if len(bucket) >= max_requests:
        _RATE_LIMIT_BUCKETS[key] = bucket
        return False
    bucket.append(now)
    _RATE_LIMIT_BUCKETS[key] = bucket
    return True


class PaynowPortalController(http.Controller):

    def _get_active_company(self):
        return request.website.company_id if getattr(request, 'website', None) else request.env.company

    def _get_portal_options(self, company):
        """Return enabled merchants, currencies, and payment methods for the company."""
        merchants = request.env['paynow.merchant'].sudo().search([
            ('active', '=', True),
            ('company_id', '=', company.id),
        ])
        currencies = merchants.mapped('currency_ids').filtered(lambda c: c.active)
        methods = merchants.mapped('payment_method_ids').filtered(lambda m: m.active)
        return merchants, currencies, methods

    def _resolve_merchant_and_mapping(self, company, currency, method):
        """Find an active merchant supporting (currency, method) with a valid journal mapping."""
        merchants = request.env['paynow.merchant'].sudo().search([
            ('active', '=', True),
            ('company_id', '=', company.id),
            ('currency_ids', 'in', currency.id),
            ('payment_method_ids', 'in', method.id),
        ])
        for merchant in merchants:
            try:
                mapping = request.env['paynow.journal.mapping'].resolve_mapping(
                    company, merchant, currency, method
                )
                return merchant, mapping
            except ValidationError:
                continue
        raise ValidationError(_('Selected currency and payment method combination is not currently available.'))

    def _validate_payer_details(self, method, payer_phone, payer_email):
        """Apply the same payment-method validation to portal and invoice checkouts."""
        if method.requires_mobile and not payer_phone:
            raise ValidationError(_('Mobile number is required for %s.', method.name))
        if payer_phone and not ZW_MOBILE_RE.fullmatch(payer_phone):
            raise ValidationError(_(
                'Mobile number must be exactly 10 digits starting with 07 (e.g. 0771234567).'
            ))
        if method.requires_email and not payer_email:
            raise ValidationError(_('Email address is required for %s.', method.name))
        if payer_email and (len(payer_email) > 120 or not EMAIL_RE.fullmatch(payer_email)):
            raise ValidationError(_('Please enter a valid email address.'))

    @http.route('/paynow/pay', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def paynow_portal(self, **kwargs):
        company = self._get_active_company()
        _merchants, currencies, methods = self._get_portal_options(company)
        portal_title = request.env['ir.config_parameter'].sudo().get_param(
            'odoo_paynow.portal_title', 'Make a Payment'
        )
        return request.render('odoo_paynow.paynow_portal_page', {
            'company': company,
            'portal_title': portal_title,
            'currencies': currencies,
            'payment_methods': methods,
            'error': kwargs.get('error'),
            'prefill_cid': (kwargs.get('cid') or '').strip().upper(),
        })

    @http.route('/paynow/pay/submit', type='http', auth='public', website=True, methods=['POST'], csrf=True)
    def paynow_portal_submit(self, **post):
        company = self._get_active_company()
        rate_max = int(request.env['ir.config_parameter'].sudo().get_param('odoo_paynow.rate_limit_max', 30))
        if not _check_rate_limit(request.httprequest.remote_addr, max_requests=rate_max):
            return request.render('odoo_paynow.paynow_portal_page', {
                'company': company,
                'portal_title': 'Make a Payment',
                'currencies': self._get_portal_options(company)[1],
                'payment_methods': self._get_portal_options(company)[2],
                'error': _('Too many payment attempts. Please wait a moment and try again.'),
            })

        raw_cid = (post.get('customer_payment_id') or '').strip().upper()
        raw_amount = (post.get('amount') or '').strip()
        currency_id = post.get('currency_id')
        method_id = post.get('payment_method_id')
        payer_phone = (post.get('payer_phone') or '').strip()
        payer_email = (post.get('payer_email') or '').strip()
        description = (post.get('description') or '').strip()

        def _render_error(msg):
            _m, currs, meths = self._get_portal_options(company)
            return request.render('odoo_paynow.paynow_portal_page', {
                'company': company,
                'portal_title': 'Make a Payment',
                'currencies': currs,
                'payment_methods': meths,
                'error': msg,
                'prefill_cid': raw_cid,
            })

        # Generic error for invalid or unavailable Customer Payment ID to prevent enumeration
        if not CUSTOMER_ID_RE.match(raw_cid):
            return _render_error(_(
                'Unable to process payment. Please verify your Customer Payment ID and payment details.'
            ))

        partner = request.env['res.partner'].sudo().search([
            ('odoo_paynow_customer_id', '=', raw_cid),
            ('active', '=', True),
        ], limit=1)
        if not partner or not partner._is_paynow_eligible_for_company(company):
            return _render_error(_(
                'Unable to process payment. Please verify your Customer Payment ID and payment details.'
            ))

        try:
            amount = float(raw_amount)
            if amount <= 0:
                raise ValueError()
        except ValueError:
            return _render_error(_('Please enter a valid positive payment amount.'))

        try:
            currency = request.env['res.currency'].sudo().browse(int(currency_id))
            method = request.env['paynow.payment.method'].sudo().browse(int(method_id))
        except (TypeError, ValueError):
            return _render_error(_('Invalid currency or payment method selected.'))

        if not currency.exists() or not currency.active or not method.exists() or not method.active:
            return _render_error(_('Selected currency or payment method is unavailable.'))

        try:
            self._validate_payer_details(method, payer_phone, payer_email)
        except ValidationError as exc:
            return _render_error(str(exc))
        if len(description) > 120:
            description = description[:120]

        try:
            merchant, mapping = self._resolve_merchant_and_mapping(company, currency, method)
            tx = request.env['paynow.transaction'].sudo().create({
                'company_id': company.id,
                'partner_id': partner.id,
                'customer_payment_id': partner.odoo_paynow_customer_id,
                'merchant_id': merchant.id,
                'currency_id': currency.id,
                'payment_method_id': method.id,
                'journal_mapping_id': mapping.id,
                'journal_id': mapping.journal_id.id,
                'clearing_account_id': (
                    mapping.clearing_account_id or merchant.default_clearing_account_id
                ).id or False,
                'amount': amount,
                'description': description,
                'payer_phone': payer_phone,
                'payer_email': payer_email,
            })
            base_url = request.httprequest.url_root.rstrip('/')
            tx.action_initiate_paynow(base_url=base_url)
        except (ValidationError, PaynowError) as exc:
            return _render_error(str(exc))

        if tx.redirect_url and method.flow_type == 'hosted_checkout':
            return request.redirect(tx.redirect_url, local=False)
        return request.redirect(f'/paynow/status/{tx.access_token}')

    @http.route(
        '/paynow/invoice/<string:token>',
        type='http', auth='public', website=True, methods=['GET'], sitemap=False,
    )
    def paynow_invoice_page(self, token, **kwargs):
        invoice = request.env['account.move'].sudo().search([
            ('paynow_payment_token', '=', token),
            ('move_type', '=', 'out_invoice'),
            ('state', '=', 'posted'),
        ], limit=1)
        if not invoice or invoice.amount_residual <= 0:
            return request.render('odoo_paynow.paynow_error_page', {
                'message': _('This invoice payment link is invalid or has already been settled.'),
            })

        company = invoice.company_id
        _m, currencies, methods = self._get_portal_options(company)
        currencies = currencies.filtered(lambda c: c == invoice.currency_id)
        return request.render('odoo_paynow.paynow_invoice_page', {
            'company': company,
            'invoice': invoice,
            'currencies': currencies,
            'payment_methods': methods,
            'token': token,
            'error': kwargs.get('error'),
        })

    @http.route(
        '/paynow/invoice/<string:token>/submit',
        type='http', auth='public', website=True, methods=['POST'], csrf=True,
    )
    def paynow_invoice_submit(self, token, **post):
        invoice = request.env['account.move'].sudo().search([
            ('paynow_payment_token', '=', token),
            ('move_type', '=', 'out_invoice'),
            ('state', '=', 'posted'),
        ], limit=1)
        if not invoice or invoice.amount_residual <= 0:
            return request.render('odoo_paynow.paynow_error_page', {
                'message': _('This invoice payment link is invalid or has already been settled.'),
            })

        company = invoice.company_id
        partner = invoice.partner_id
        if not partner._is_paynow_eligible_for_company(company) or not partner.odoo_paynow_customer_id:
            return request.render('odoo_paynow.paynow_error_page', {
                'message': _('Customer is not eligible for online Paynow payments.'),
            })

        try:
            amount = float((post.get('amount') or '').strip())
            method = request.env['paynow.payment.method'].sudo().browse(int(post.get('payment_method_id')))
        except (TypeError, ValueError):
            return request.redirect(f'/paynow/invoice/{token}?{urlencode({"error": "Invalid amount or method"})}')

        if amount <= 0:
            return request.redirect(f'/paynow/invoice/{token}?{urlencode({"error": "Amount must be positive"})}')

        payer_phone = (post.get('payer_phone') or '').strip()
        payer_email = (post.get('payer_email') or '').strip()

        try:
            if not method.exists() or not method.active:
                raise ValidationError(_('Selected payment method is unavailable.'))
            self._validate_payer_details(method, payer_phone, payer_email)
            merchant, mapping = self._resolve_merchant_and_mapping(company, invoice.currency_id, method)
            if not merchant.allow_overpayment and amount > invoice.amount_residual:
                query = urlencode({'error': _('Amount exceeds invoice balance.')})
                return request.redirect(f'/paynow/invoice/{token}?{query}')

            tx = request.env['paynow.transaction'].sudo().create({
                'company_id': company.id,
                'partner_id': partner.id,
                'customer_payment_id': partner.odoo_paynow_customer_id,
                'merchant_id': merchant.id,
                'currency_id': invoice.currency_id.id,
                'payment_method_id': method.id,
                'journal_mapping_id': mapping.id,
                'journal_id': mapping.journal_id.id,
                'clearing_account_id': (
                    mapping.clearing_account_id or merchant.default_clearing_account_id
                ).id or False,
                'amount': amount,
                'description': f'Invoice {invoice.name}',
                'invoice_id': invoice.id,
                'payer_phone': payer_phone,
                'payer_email': payer_email,
            })
            base_url = request.httprequest.url_root.rstrip('/')
            tx.action_initiate_paynow(base_url=base_url)
        except (ValidationError, PaynowError) as exc:
            return request.redirect(f'/paynow/invoice/{token}?{urlencode({"error": str(exc)})}')

        if tx.redirect_url and method.flow_type == 'hosted_checkout':
            return request.redirect(tx.redirect_url, local=False)
        return request.redirect(f'/paynow/status/{tx.access_token}')

    @http.route(
        '/paynow/status/<string:access_token>',
        type='http', auth='public', website=True, methods=['GET'], sitemap=False,
    )
    def paynow_status_page(self, access_token, **kwargs):
        tx = request.env['paynow.transaction'].sudo().search([('access_token', '=', access_token)], limit=1)
        if not tx:
            return request.render('odoo_paynow.paynow_error_page', {
                'message': _('Transaction not found.'),
            })
        return request.render('odoo_paynow.paynow_status_page', {
            'tx': tx,
            'company': tx.company_id,
        })

    @http.route(
        '/paynow/receipt/<string:access_token>',
        type='http', auth='public', website=True, methods=['GET'], sitemap=False,
    )
    def paynow_receipt_page(self, access_token, **kwargs):
        tx = request.env['paynow.transaction'].sudo().search([('access_token', '=', access_token)], limit=1)
        if not tx or tx.state != 'posted':
            return request.render('odoo_paynow.paynow_error_page', {
                'message': _('A verified receipt is only available for confirmed and posted payments.'),
            })
        return request.render('odoo_paynow.paynow_receipt_public_page', {
            'tx': tx,
            'company': tx.company_id,
        })

    @http.route(
        ['/paynow/callback', '/paynow/callback/<int:merchant_id>'],
        type='http',
        auth='public',
        csrf=False,
        methods=['POST'],
    )
    def paynow_callback(self, merchant_id=None, **post):
        reference = (post.get('reference') or '').strip()
        if not reference:
            return request.make_response('Missing reference', status=400)

        domain = [('name', '=', reference)]
        if merchant_id:
            domain.append(('merchant_id', '=', merchant_id))
        tx = request.env['paynow.transaction'].sudo().search(domain, limit=1)
        if not tx:
            _logger.warning('Paynow callback received for unknown reference: %s', reference)
            return request.make_response('Unknown transaction', status=404)

        try:
            tx.process_paynow_payload(post, source='callback', verify_with_poll=True)
        except PaynowHashError:
            return request.make_response('Invalid hash', status=400)
        except (ValidationError, PaynowError) as exc:
            _logger.warning('Paynow callback validation error for %s: %s', reference, exc)
            return request.make_response('Validation failed', status=400)

        return request.make_response('OK', status=200)
