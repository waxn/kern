import logging
import sys

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand

from accounts import housekeeping, site
from kern import tenancy

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Prepare the databases (shared and every user's) and show the setup code on first run."

    def handle(self, *args, **options):
        call_command("migrate", database="default", interactive=False, verbosity=0)
        failed = []
        for uid in User.objects.values_list("id", flat=True):
            # One damaged database must not keep the whole server down: report it and go on.
            # That user gets an error until it is fixed; everyone else can work.
            try:
                tenancy.ensure_db(uid)
            except Exception:
                failed.append(uid)
                log.exception("user %s: preparing the database failed", uid)
        if failed:
            self.stderr.write(f"kern: {len(failed)} user database(s) could not be prepared (users {failed}); "
                              "see the errors above. Everyone else can work.")
        try:
            housekeeping.run()
        except Exception:
            log.exception("housekeeping at boot failed")
        if site.setup_complete():
            return
        code = site.setup_code()
        legacy = (settings.DATA_DIR / "kern.sqlite3").exists()
        bar = "=" * 62
        lines = [
            "", bar, "  KERN IS NOT SET UP YET", "",
            "  Open the address of this server in a browser to finish setup.",
            f"  Setup code:  {code}", "",
        ]
        if legacy:
            lines += ["  Existing notes were found. The administrator you create",
                      "  first will take them over.", ""]
        lines += [bar, ""]
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
