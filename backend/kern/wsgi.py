import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "kern.settings")
application = get_wsgi_application()

# Watched bookmarks are checked for changes in the background (see notes/monitor.py).
from notes import monitor  # noqa: E402

monitor.start()

# Expired sessions and old sign-in counters are removed every few hours (accounts/housekeeping.py).
from accounts import housekeeping  # noqa: E402

housekeeping.start()

# The daily backup and its encrypted copy, also on days nobody opens Kern (notes/backup.py).
from notes import backup  # noqa: E402

backup.start()
