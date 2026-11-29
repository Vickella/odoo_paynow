{
    'name': 'Odoo Paynow Payment Gateway',
    'version': '19.0.2.0.0',
    'category': 'Accounting/Payment Providers',
    'summary': 'Paynow Zimbabwe gateway with secure 8-character customer IDs and automated accounting',
    'description': """
Odoo Paynow Payment Gateway
===========================
Production-ready Paynow Zimbabwe payment gateway integration for Odoo 19 (Community & Enterprise).

Key Features:
- Unique 8-character Customer Payment IDs (^[A-Z][0-9]{6}[A-Z]$) on Contacts
- Public loginless payment portal (/paynow/pay) with EcoCash, OneMoney & Bank/Card hosted checkout
- Multi-company & multi-integration support (separate USD and ZWG/ZiG Paynow integrations)
- Strict Currency + Payment Method -> Odoo Accounting Journal mapping
- Verified server-side SHA-512 callback validation & pollurl status verification
- Idempotent, lock-protected automatic customer payment creation & invoice reconciliation
- Paynow Clearing / Outstanding Receipts & Bank Settlement Reconciliation (with processing fees)
- Tokenized invoice payment links & verified QWeb PDF/HTML receipts
- Administrative Dashboard & Audit Trail
    """,
    'author': 'Odoo Paynow Contributors',
    'website': 'https://github.com/Vickella/odoo_paynow',
    'support': 'https://github.com/Vickella/odoo_paynow/issues',
    'license': 'LGPL-3',
    'depends': [
        'base',
        'contacts',
        'account',
        'mail',
        'portal',
        'website',
    ],
    'data': [
        'security/odoo_paynow_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/ir_cron_data.xml',
        'data/paynow_payment_method_data.xml',
        'data/website_menu_data.xml',
        'views/res_partner_views.xml',
        'views/account_move_views.xml',
        'views/paynow_merchant_views.xml',
        'views/paynow_payment_method_views.xml',
        'views/paynow_journal_mapping_views.xml',
        'views/paynow_transaction_views.xml',
        'views/paynow_settlement_views.xml',
        'views/paynow_dashboard_views.xml',
        'views/res_config_settings_views.xml',
        'views/paynow_portal_templates.xml',
        'views/paynow_menus.xml',
        'report/paynow_receipt_report.xml',
        'report/paynow_receipt_templates.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'odoo_paynow/static/src/css/paynow_portal.css',
            'odoo_paynow/static/src/js/paynow_portal.js',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': True,
    'auto_install': False,
}
