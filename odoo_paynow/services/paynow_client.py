import hashlib
import hmac
import logging
from urllib.parse import parse_qs, urlencode

import requests

_logger = logging.getLogger(__name__)

PAYNOW_INITIATE_URL = 'https://www.paynow.co.zw/interface/initiatetransaction'
PAYNOW_REMOTE_URL = 'https://www.paynow.co.zw/interface/remotetransaction'

PAID_STATUSES = frozenset({'paid', 'awaiting delivery', 'delivered'})
PENDING_STATUSES = frozenset({'created', 'sent'})
CANCELLED_STATUSES = frozenset({'cancelled', 'disputed'})
FAILED_STATUSES = frozenset({'failed', 'error'})


class PaynowError(Exception):
    """Raised when Paynow API communication or verification fails."""


class PaynowHashError(PaynowError):
    """Raised when Paynow response or callback SHA-512 hash verification fails."""


def compute_paynow_hash(values: dict, integration_key: str) -> str:
    """Compute uppercase SHA-512 hash per Paynow Zimbabwe specification.

    All field values (excluding 'hash') are concatenated in order, followed by
    the merchant's Integration Key, then hashed with SHA-512 and uppercased.
    """
    if not integration_key:
        raise PaynowError('Integration key is required to compute Paynow hash.')
    parts = []
    for key, val in values.items():
        if str(key).lower() == 'hash':
            continue
        parts.append('' if val is None else str(val))
    parts.append(integration_key)
    raw = ''.join(parts)
    return hashlib.sha512(raw.encode('utf-8')).hexdigest().upper()


def verify_paynow_hash(values: dict, integration_key: str) -> bool:
    """Verify Paynow payload hash using constant-time comparison."""
    received_hash = str(values.get('hash') or values.get('Hash') or '').strip().upper()
    if not received_hash or not integration_key:
        return False
    expected_hash = compute_paynow_hash(values, integration_key)
    return hmac.compare_digest(received_hash, expected_hash)


def parse_paynow_response(body: str) -> dict:
    """Parse URL-encoded key=value response from Paynow into a flat dict."""
    if not body or not isinstance(body, str):
        return {}
    parsed = parse_qs(body.strip(), keep_blank_values=True)
    return {k.lower(): v[0] if v else '' for k, v in parsed.items()}


def normalize_paynow_status(raw_status: str) -> str:
    """Map Paynow status string to internal normalized category."""
    status = (raw_status or '').strip().lower()
    if status in PAID_STATUSES:
        return 'paid'
    if status in PENDING_STATUSES:
        return 'pending'
    if status in CANCELLED_STATUSES:
        return 'cancelled'
    if status in FAILED_STATUSES:
        return 'failed'
    return 'unknown'


def mask_sensitive_value(value: str, visible_tail: int = 4) -> str:
    """Mask sensitive identifiers (e.g. phone, email) for safe logging."""
    if not value:
        return ''
    s = str(value)
    if len(s) <= visible_tail:
        return '*' * len(s)
    return '*' * (len(s) - visible_tail) + s[-visible_tail:]


class PaynowClient:
    """Stateless HTTP client for Paynow Zimbabwe Express & Hosted Checkout APIs."""

    def __init__(self, integration_id: str, integration_key: str, timeout=(5, 20)):
        self.integration_id = str(integration_id or '').strip()
        self.integration_key = str(integration_key or '').strip()
        self.timeout = timeout

    def initiate_web_transaction(
        self,
        reference: str,
        amount: float,
        return_url: str,
        result_url: str,
        additional_info: str = '',
        auth_email: str = '',
    ) -> dict:
        """Initiate a standard hosted web checkout transaction."""
        payload = {
            'id': self.integration_id,
            'reference': reference,
            'amount': f'{amount:.2f}',
            'additionalinfo': additional_info or '',
            'returnurl': return_url,
            'resulturl': result_url,
            'authemail': auth_email or '',
            'status': 'Message',
        }
        payload['hash'] = compute_paynow_hash(payload, self.integration_key)
        return self._post_form(PAYNOW_INITIATE_URL, payload)

    def initiate_mobile_transaction(
        self,
        reference: str,
        amount: float,
        phone: str,
        method: str,
        return_url: str,
        result_url: str,
        additional_info: str = '',
        auth_email: str = '',
    ) -> dict:
        """Initiate an Express Mobile Money transaction (EcoCash / OneMoney)."""
        payload = {
            'id': self.integration_id,
            'reference': reference,
            'amount': f'{amount:.2f}',
            'additionalinfo': additional_info or '',
            'returnurl': return_url,
            'resulturl': result_url,
            'authemail': auth_email or '',
            'phone': phone,
            'method': method,
            'status': 'Message',
        }
        payload['hash'] = compute_paynow_hash(payload, self.integration_key)
        return self._post_form(PAYNOW_REMOTE_URL, payload)

    def poll_transaction(self, poll_url: str) -> dict:
        """Query Paynow pollurl to independently verify transaction status."""
        if not poll_url or not poll_url.startswith(('https://', 'http://')):
            raise PaynowError('Invalid Paynow poll URL.')
        try:
            resp = requests.post(poll_url, data={}, timeout=self.timeout)
            resp.raise_for_status()
        except requests.RequestException as exc:
            _logger.warning('Paynow poll request failed: %s', exc)
            raise PaynowError(f'Paynow poll request failed: {exc}') from exc

        data = parse_paynow_response(resp.text)
        if not data:
            raise PaynowError('Empty response received from Paynow poll endpoint.')
        if not verify_paynow_hash(data, self.integration_key):
            raise PaynowHashError('Paynow poll response hash verification failed.')
        return data

    def _post_form(self, url: str, payload: dict) -> dict:
        """Send URL-encoded POST to Paynow and verify response hash."""
        try:
            resp = requests.post(
                url,
                data=urlencode(payload),
                headers={'Content-Type': 'application/x-www-form-urlencoded'},
                timeout=self.timeout,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            _logger.warning('Paynow initiation request failed for ref=%s: %s', payload.get('reference'), exc)
            raise PaynowError(f'Paynow connection error: {exc}') from exc

        data = parse_paynow_response(resp.text)
        if not data:
            raise PaynowError('Empty response received from Paynow.')

        status = (data.get('status') or '').strip().lower()
        if status == 'error':
            error_msg = data.get('error') or 'Unknown Paynow error'
            raise PaynowError(f'Paynow rejected transaction: {error_msg}')

        if not verify_paynow_hash(data, self.integration_key):
            raise PaynowHashError('Paynow initiation response hash verification failed.')

        return data
