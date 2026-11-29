# Configuration Guide

## 1. Merchant Integrations (`Odoo Paynow -> Configuration -> Merchant Integrations`)
Paynow Zimbabwe issues a separate **Integration ID** and **Integration Key** per currency (e.g., one for **USD** and one for **ZWG/ZiG**).
1. Create a merchant profile per company & currency.
2. Enter the **Integration ID** and **Integration Key** (visible only to `Odoo Paynow / Manager` users).
3. Select **Accepted Currencies** (e.g. `USD` on the USD profile, `ZWG` on the ZWG profile).
4. Select **Enabled Payment Methods** (EcoCash, OneMoney, Bank/Card Hosted Checkout).
5. Set **Mode** (`Test / Sandbox` or `Live / Production`).

## 2. Journal Mapping (`Odoo Paynow -> Configuration -> Journal Mapping`)
Map every `(Merchant Integration, Currency, Payment Method)` to an Odoo **Bank/Cash Journal** and **Clearing / Outstanding Receipts Account**:
- `USD` + `EcoCash` -> `EcoCash USD` journal + `Paynow Clearing USD` account
- `USD` + `OneMoney` -> `OneMoney USD` journal + `Paynow Clearing USD` account
- `USD` + `Bank/Card` -> `Paynow USD Clearing` journal + `Paynow Clearing USD` account
- `ZWG` + `EcoCash` -> `EcoCash ZiG` journal + `Paynow Clearing ZiG` account
