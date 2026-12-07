"""manage.py kern_reset_password <username> [--password …]: for an administrator who is locked out."""
import getpass

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from accounts import throttle, totp
from accounts.views import check_password_ok


class Command(BaseCommand):
    help = ("Set a new password for an account (asks for it unless --password is given), sign it out "
            "everywhere and lift any sign-in lock. Two-factor sign-in stays on: see kern_disable_2fa.")

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--password", help="The new password. Without it you are asked (not echoed).")

    def handle(self, *args, username, password=None, **options):
        user = User.objects.filter(username__iexact=username.strip()).first()
        if user is None:
            raise CommandError(f"No account named {username!r}.")
        if password is None:
            password = getpass.getpass(f"New password for {user.username}: ")
            if getpass.getpass("Again: ") != password:
                raise CommandError("The two passwords are not the same. Nothing was changed.")
        try:
            password = check_password_ok(password, user.username, user.email)
        except ValueError as e:
            raise CommandError(str(e))
        user.set_password(password)
        user.save(update_fields=["password"])
        signed_out = totp.end_other_sessions(user, None)
        unlocked = throttle.unlock_login(user.username)
        self.stdout.write(f"New password set for {user.username}. Signed out {signed_out} session(s)"
                          + (f", removed {unlocked} sign-in lock(s)/counter(s)." if unlocked else "."))
        if not user.is_active:
            self.stdout.write("Note: this account is disabled; an administrator has to enable it again.")
        if totp.enabled(user):
            self.stdout.write("Two-factor sign-in is still on for this account (kern_disable_2fa turns it off).")
