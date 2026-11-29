from . import models
from . import controllers
from . import services


def post_init_hook(env):
    """Backfill Customer Payment IDs and provision default Paynow journals & mappings."""
    env['res.partner']._backfill_paynow_customer_ids()
    env['paynow.journal.mapping']._ensure_default_journals_and_mappings()
