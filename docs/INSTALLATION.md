# Installation Guide

## Requirements
- **Odoo:** 19.0 Community Edition (baseline) or Enterprise Edition
- **Python:** 3.10 – 3.12 (uses standard library + `requests`, which is bundled with Odoo 19)
- **PostgreSQL:** 13+
- **Odoo Dependencies:** `base`, `contacts`, `account`, `mail`, `portal`, `website`

## Steps
1. Place the `odoo_paynow` directory inside one of your Odoo `addons_path` directories.
2. Restart the Odoo service.
3. Enable Developer Mode, go to **Apps -> Update Apps List**, search for `Odoo Paynow Paynow Payment Gateway`, and click **Install**.
4. Or install via CLI:
   ```bash
   odoo-bin -d <your_db> -i odoo_paynow --stop-after-init
   ```
5. On installation, `post_init_hook` automatically backfills unique 8-character Customer Payment IDs for all existing eligible contacts.
