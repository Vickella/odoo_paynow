const cdpBase = process.env.CDP_BASE || 'http://127.0.0.1:9223';
const portalUrl = process.env.PORTAL_URL || 'http://127.0.0.1:8073/paynow/pay';

async function waitForDevTools() {
    for (let attempt = 0; attempt < 30; attempt += 1) {
        try {
            const response = await fetch(`${cdpBase}/json/version`);
            if (response.ok) return;
        } catch {
            // Chrome is still starting.
        }
        await new Promise((resolve) => setTimeout(resolve, 250));
    }
    throw new Error(`Chrome DevTools did not become ready at ${cdpBase}`);
}

await waitForDevTools();
const targetResponse = await fetch(`${cdpBase}/json/new?about:blank`, {method: 'PUT'});
if (!targetResponse.ok) throw new Error(`Unable to create browser target: ${targetResponse.status}`);
const target = await targetResponse.json();
const socket = new WebSocket(target.webSocketDebuggerUrl);

let nextId = 1;
const pending = new Map();
const events = new Map();

function waitForEvent(method) {
    return new Promise((resolve) => {
        const listeners = events.get(method) || [];
        listeners.push(resolve);
        events.set(method, listeners);
    });
}

const opened = new Promise((resolve, reject) => {
    socket.onopen = resolve;
    socket.onerror = reject;
});

socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id) {
        const handler = pending.get(message.id);
        if (!handler) return;
        pending.delete(message.id);
        if (message.error) handler.reject(new Error(message.error.message));
        else handler.resolve(message.result);
        return;
    }
    const listeners = events.get(message.method) || [];
    events.delete(message.method);
    for (const resolve of listeners) resolve(message.params);
};

await opened;

function command(method, params = {}) {
    const id = nextId;
    nextId += 1;
    return new Promise((resolve, reject) => {
        pending.set(id, {resolve, reject});
        socket.send(JSON.stringify({id, method, params}));
    });
}

async function evaluate(expression) {
    const result = await command('Runtime.evaluate', {
        expression,
        awaitPromise: true,
        returnByValue: true,
    });
    if (result.exceptionDetails) {
        const detail = result.exceptionDetails.exception?.description || result.exceptionDetails.text;
        throw new Error(detail);
    }
    return result.result.value;
}

await command('Page.enable');
await command('Runtime.enable');
const loaded = waitForEvent('Page.loadEventFired');
await command('Page.navigate', {url: portalUrl});
await loaded;

async function waitForExpression(expression, timeoutMs = 10000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
        if (await evaluate(expression)) return;
        await new Promise((resolve) => setTimeout(resolve, 100));
    }
    throw new Error(`Timed out waiting for browser expression: ${expression}`);
}

await waitForExpression(`Boolean(
    document.getElementById('payer_phone')?.required
    && document.getElementById('paynow-email-group')?.hidden
)`);

const readState = `(() => {
    const method = document.getElementById('payment_method_id');
    const phone = document.getElementById('payer_phone');
    const email = document.getElementById('payer_email');
    const cid = document.getElementById('customer_payment_id');
    return {
        title: document.title,
        selectedMethod: method.options[method.selectedIndex]?.textContent.trim(),
        phoneHidden: document.getElementById('paynow-mobile-group').hidden,
        phoneRequired: phone.required,
        emailHidden: document.getElementById('paynow-email-group').hidden,
        emailRequired: email.required,
        customerId: {
            minLength: cid.minLength,
            maxLength: cid.maxLength,
            pattern: cid.pattern,
            placeholder: cid.placeholder,
        },
    };
})()`;

async function selectMethod(textFragment) {
    await evaluate(`(() => {
        const method = document.getElementById('payment_method_id');
        const option = [...method.options].find((item) => item.textContent.includes(${JSON.stringify(textFragment)}));
        if (!option) throw new Error('Payment method not found: ' + ${JSON.stringify(textFragment)});
        method.value = option.value;
        method.dispatchEvent(new Event('change', {bubbles: true}));
    })()`);
    return evaluate(readState);
}

const initial = await evaluate(readState);
const bankCard = await selectMethod('Bank / Card');
const oneMoney = await selectMethod('OneMoney');

const assertions = [
    [initial.selectedMethod === 'EcoCash', 'EcoCash is the initial payment method'],
    [!initial.phoneHidden && initial.phoneRequired, 'EcoCash shows and requires mobile number'],
    [initial.emailHidden && !initial.emailRequired, 'EcoCash hides optional email field'],
    [bankCard.phoneHidden && !bankCard.phoneRequired, 'Bank/Card hides mobile number'],
    [!bankCard.emailHidden && bankCard.emailRequired, 'Bank/Card shows and requires email'],
    [!oneMoney.phoneHidden && oneMoney.phoneRequired, 'OneMoney shows and requires mobile number'],
    [oneMoney.emailHidden && !oneMoney.emailRequired, 'OneMoney hides optional email field'],
    [initial.customerId.minLength === 8 && initial.customerId.maxLength === 8, 'Customer ID length is 8'],
    [initial.customerId.pattern === '[A-Z][0-9]{6}[A-Z]', 'Customer ID browser pattern is correct'],
];

const failures = assertions.filter(([passed]) => !passed).map(([, message]) => message);
console.log(JSON.stringify({initial, bankCard, oneMoney, assertions}, null, 2));
socket.close();

if (failures.length) {
    console.error(`Browser smoke test failed: ${failures.join('; ')}`);
    process.exitCode = 1;
} else {
    console.log(`Browser smoke test passed (${assertions.length} assertions).`);
}
