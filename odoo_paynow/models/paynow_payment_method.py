from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PaynowPaymentMethod(models.Model):
    _name = 'paynow.payment.method'
    _description = 'Paynow Payment Method'
    _order = 'sequence, id'

    name = fields.Char(string='Method Name', required=True, translate=True)
    code = fields.Char(string='Internal Code', required=True, index=True)
    flow_type = fields.Selection(
        [
            ('express_mobile', 'Express Mobile Checkout'),
            ('hosted_checkout', 'Paynow Hosted Checkout'),
        ],
        string='Checkout Flow',
        required=True,
        default='hosted_checkout',
    )
    paynow_method_code = fields.Char(
        string='Paynow API Method Code',
        help='Method identifier sent to Paynow remotetransaction (e.g. ecocash, onemoney). '
             'Leave empty for hosted web checkout.',
    )
    requires_mobile = fields.Boolean(string='Requires Mobile Number', default=False)
    requires_email = fields.Boolean(string='Requires Email Address', default=False)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    icon_name = fields.Char(string='Icon Class', default='fa-credit-card')
    instructions = fields.Text(
        string='Default Payer Instructions',
        translate=True,
        help='Shown to customers on the portal when this method is selected.',
    )

    _code_uniq = models.Constraint(
        'UNIQUE(code)',
        'Payment method code must be unique.',
    )

    @api.constrains('flow_type', 'paynow_method_code', 'requires_mobile')
    def _check_flow_configuration(self):
        for method in self:
            if method.flow_type == 'express_mobile':
                if not method.requires_mobile:
                    raise ValidationError(_('Express mobile methods must require a mobile number.'))
                if method.paynow_method_code not in ('ecocash', 'onemoney'):
                    raise ValidationError(_(
                        'Express mobile methods must use a Paynow method code of ecocash or onemoney.'
                    ))
            elif method.paynow_method_code:
                raise ValidationError(_('Hosted checkout methods must not set a remote transaction method code.'))
