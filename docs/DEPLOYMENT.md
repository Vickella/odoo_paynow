# Deployment Guide

1. **HTTPS Required:** Paynow `resulturl` callbacks and `returnurl` redirects require a publicly reachable HTTPS endpoint in production. Set Odoo `web.base.url` accordingly and configure `proxy_mode = True` behind Nginx/reverse proxy.
2. **Separate Live Integrations:** Create separate live `paynow.merchant` records for **USD** and **ZWG** using production Integration IDs and Keys.
3. **Clearing & Fee Accounts:** Ensure Paynow Clearing accounts have `Allow Reconciliation` enabled so `paynow.settlement` can automatically reconcile clearing lines.
4. **Scheduled Cron:** Verify `Paynow: Poll Pending Transactions` cron is active to handle delayed mobile money confirmations and expire stale pending transactions.
5. **Backups & Monitoring:** Monitor **Transactions -> Requires Review** and **Reports -> Unsettled Clearing Report** regularly.
