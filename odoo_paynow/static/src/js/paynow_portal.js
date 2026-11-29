function initializePaynowPortal() {
    const paymentForms = document.querySelectorAll('.paynow-payment-form');
    if (!paymentForms.length || document.documentElement.dataset.paynowPortalInitialized === '1') {
        return;
    }
    document.documentElement.dataset.paynowPortalInitialized = '1';

    const cidInput = document.getElementById('customer_payment_id');
    if (cidInput) {
        cidInput.addEventListener('input', function () {
            this.value = this.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8);
        });
    }

    const phoneInput = document.getElementById('payer_phone');
    if (phoneInput) {
        phoneInput.addEventListener('input', function () {
            this.value = this.value.replace(/\D/g, '').slice(0, 10);
        });
    }

    const methodSelect = document.getElementById('payment_method_id');
    const emailInput = document.getElementById('payer_email');
    const phoneGroup = document.getElementById('paynow-mobile-group');
    const emailGroup = document.getElementById('paynow-email-group');
    const instructionsEl = document.getElementById('paynow-method-instructions');

    function syncMethodFields() {
        if (!methodSelect) return;
        const opt = methodSelect.options[methodSelect.selectedIndex];
        if (!opt) return;
        const reqMobile = opt.getAttribute('data-requires-mobile') === '1';
        const reqEmail = opt.getAttribute('data-requires-email') === '1';
        const instr = opt.getAttribute('data-instructions') || '';
        if (phoneInput) phoneInput.required = reqMobile;
        if (emailInput) emailInput.required = reqEmail;
        if (phoneGroup) phoneGroup.hidden = !reqMobile;
        if (emailGroup) emailGroup.hidden = !reqEmail;
        if (phoneInput && !reqMobile) phoneInput.value = '';
        if (instructionsEl) instructionsEl.textContent = instr;
    }

    if (methodSelect) {
        methodSelect.addEventListener('change', syncMethodFields);
        syncMethodFields();
    }

    paymentForms.forEach(function (form) {
        form.addEventListener('submit', function (ev) {
            if (phoneInput && phoneInput.value && !/^07\d{8}$/.test(phoneInput.value)) {
                ev.preventDefault();
                phoneInput.setCustomValidity('Enter a valid 10-digit mobile number starting with 07 (e.g. 0771234567).');
                phoneInput.reportValidity();
                return;
            }
            if (phoneInput) {
                phoneInput.setCustomValidity('');
            }
            const btn = form.querySelector('.paynow-submit-btn');
            if (btn) {
                btn.disabled = true;
                btn.textContent = 'Processing...';
            }
        });
    });
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initializePaynowPortal, {once: true});
} else {
    initializePaynowPortal();
}
