"""manage.py kern_disable_2fa <username>: for someone who lost their authenticator and recovery codes."""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from accounts import throttle, totp


class Command(BaseCommand):
    help = ("Turn off two-factor sign-in for an account (removes its authenticator and recovery codes), "
            "sign it out everywhere and lift any sign-in lock. The password is not changed.")

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, username, **options):
        user = User.objects.filter(username__iexact=username.strip()).first()
        if user is None:
            raise CommandError(f"No account named {username!r}.")
        if totp.device(user) is None:
            self.stdout.write(f"Two-factor sign-in is not set up for {user.username}. Nothing to do.")
            return
        totp.disable(user)
        signed_out = totp.end_other_sessions(user, None)
        throttle.clear(f"2fa:{user.id}")
        throttle.unlock_login(user.username)
        self.stdout.write(f"Two-factor sign-in is off for {user.username}. Signed out {signed_out} session(s).")
        self.stdout.write("Mail needs two-factor sign-in: they have to turn it on again (Settings → Account) "
                          "before they can read mail.")
