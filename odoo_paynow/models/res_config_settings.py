from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    odoo_paynow_portal_title = fields.Char(
        string='Paynow Portal Title',
        config_parameter='odoo_paynow.portal_title',
        default='Make a Payment',
    )
    odoo_paynow_rate_limit_max = fields.Integer(
        string='Portal Rate Limit (Requests / Minute)',
        config_parameter='odoo_paynow.rate_limit_max',
        default=30,
    )
