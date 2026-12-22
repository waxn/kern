"""manage.py kern_addresses: show, set or clear Kern's addresses (Settings → Server → Addresses).

For when a wrong address locks you out of the page that would fix it:
    docker compose exec backend python manage.py kern_addresses --clear
"""
from django.core.management.base import BaseCommand, CommandError

from accounts import site


class Command(BaseCommand):
    help = ("Show Kern's addresses, set them (--set home=https://… apps=… for Kern on one address and apps on "
            "another, or all four: home=… notes=… mail=… apps=…) or go back to one address for everything (--clear).")

    def add_arguments(self, parser):
        g = parser.add_mutually_exclusive_group()
        g.add_argument("--clear", action="store_true", help="Serve everything on one address again.")
        g.add_argument("--set", nargs="+", metavar="PART=URL",
                       help="home=… apps=… (Kern and its apps), or all four: home=… notes=… mail=… apps=…")

    def handle(self, *args, clear=False, set=None, **options):
        if clear:
            site.update({"addresses": {}})
            self.stdout.write("Kern answers on one address again: open it on the home port (KERN_PORT, 8420).")
            return
        if set:
            pairs = dict(item.split("=", 1) for item in set if "=" in item)
            try:
                site.update({"addresses": pairs})
            except ValueError as e:
                raise CommandError(str(e)) from e
        addrs = site.addresses()
        if not addrs:
            self.stdout.write("One address for everything (no separate addresses are set).")
            return
        for part in site.SURFACES:
            if addrs.get(part):
                self.stdout.write(f"{part:6} {addrs[part]}")
