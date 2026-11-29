# Accounting & Bank Reconciliation

## Customer Payment Confirmation
When Paynow confirms a transaction (`Paid`, `Awaiting Delivery`, or `Delivered`) and the SHA-512 hash + `pollurl` verification succeed:
- Odoo creates and posts one inbound `account.payment` on the mapped journal:
  - **Debit:** Paynow Clearing / Outstanding Receipts Account (Gross Amount)
  - **Credit:** Customer Receivable Account (Gross Amount)
- If the transaction is linked to a posted customer invoice, the receivable lines are automatically reconciled.
- If no invoice is linked, the payment remains as an unapplied customer credit.
- If accounting posting fails for any reason, the transaction is marked **Requires Review** with full verification evidence preserved and can be safely retried via **Retry Accounting Posting**.

## Bank Settlement & Fee Reconciliation (`Odoo Paynow -> Reconciliation`)
When Paynow settles funds to the company's bank account (net of processing fees):
1. Create a **Paynow Bank Settlement** (`paynow.settlement`), select the settled transactions, enter the **Processing Fees**, and select the **Settlement Bank Journal**, **Clearing Account**, and **Processing Fee Account**.
2. Click **Post & Reconcile Settlement**:
   - **Debit:** Bank Account (Net Settlement)
   - **Debit:** Payment Processing Fees (Fee Amount)
   - **Credit:** Paynow Clearing Account (Gross Amount)
3. If the Clearing Account is marked **Allow Reconciliation**, Odoo automatically reconciles the clearing lines.
4. Use **Odoo Paynow -> Reports -> Unsettled Clearing Report** to monitor confirmed payments awaiting bank settlement.
