import os
import re
import shutil
import tempfile

from django.conf import settings
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from kern import tenancy

from . import site, throttle, totp
from .auth import IsAdmin
from .models import GitToken

BACKEND = "django.contrib.auth.backends.ModelBackend"
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
_dummy_hash = None
# Failed sign-ins in a 15-minute window before a lock (accounts/throttle.py).
LOGIN_LIMIT = 8          # one username from one address
LOGIN_USER_LIMIT = 50    # one username from all addresses together
LOGIN_IP_LIMIT = 60      # one address, any usernames
SETUP_IP_LIMIT = 8       # setup codes from one address
SETUP_ANY_KEY, SETUP_ANY_LIMIT = "setup:any", 50  # setup codes from all addresses together


def bad(msg, status=400, **extra):
    return Response({"detail": msg, **extra}, status=status)


def user_json(u: User) -> dict:
    return {
        "id": u.id, "username": u.username, "email": u.email, "is_admin": u.is_staff,
        "is_active": u.is_active, "date_joined": u.date_joined, "last_login": u.last_login,
        "two_factor": totp.enabled(u),
    }


def site_json(request, user=None) -> dict:
    u = user if user is not None else getattr(request, "user", None)
    signed_in = bool(u and u.is_authenticated and u.is_active)
    cfg = site.get_all()
    return {
        "needs_setup": not site.setup_complete(),
        "site_name": cfg["site_name"],
        "landing_enabled": cfg["landing_enabled"],
        "signup_mode": cfg["signup_mode"],
        "allow_git": cfg["allow_git"],
        "allow_mail": cfg["allow_mail"],
        "apps": _apps_allowed(u, cfg) if signed_in else False,
        "user": user_json(u) if signed_in else None,
        # Which part of Kern this address is ("all" on a single address) and where the others are.
        "surface": getattr(request, "surface", None) or _surface(request),
        "addresses": site.addresses(),
    }


def _surface(request) -> str:
    from kern.middleware import surface_of

    return surface_of(request)


def _apps_allowed(u, cfg) -> bool:
    mode = cfg.get("apps_access", "admins")
    return mode == "everyone" or (mode == "admins" and bool(u.is_staff))


def check_username(name: str, exclude_id=None) -> str:
    name = str(name or "").strip()
    if not USERNAME_RE.match(name):
        raise ValueError("Usernames are 3–32 characters: letters, digits, dots, dashes and underscores.")
    q = User.objects.filter(username__iexact=name)
    if exclude_id:
        q = q.exclude(id=exclude_id)
    if q.exists():
        raise ValueError("That username is taken.")
    return name


def check_password_ok(pw: str, username="", email="") -> str:
    pw = str(pw or "")
    try:
        validate_password(pw, User(username=username, email=email))
    except ValidationError as e:
        raise ValueError(" ".join(e.messages))
    return pw


def check_email(email) -> str:
    email = str(email or "").strip()[:254]
    if email:
        try:
            validate_email(email)
        except ValidationError:
            raise ValueError("That email address does not look right.")
    return email


def create_user(username: str, **fields) -> User:
    """Create an account unless the name is taken in any letter case. The check and the insert run
    in one transaction (SQLite takes the write lock at BEGIN), so two sign-ups for "Bob" and "bob"
    cannot both pass. Raises ValueError (name taken) or IntegrityError (same exact name)."""
    with transaction.atomic():
        check_username(username)
        return User.objects.create_user(username=username, **fields)


def _setup_code_step(request, data) -> tuple[str, Response | None]:
    """Check the setup code. Every attempt counts against the address and against all addresses
    together, before the code is compared, so neither a burst nor many addresses get far."""
    ip_key = f"setup:{throttle.client_ip(request)}"
    wait = throttle.hit((ip_key, SETUP_IP_LIMIT), (SETUP_ANY_KEY, SETUP_ANY_LIMIT))
    if wait:
        return ip_key, bad("Too many attempts. Try again later.", 429, retry_after=wait)
    if not site.check_setup_code(data.get("code")):
        return ip_key, bad("That setup code is not right. It is printed in the server log.", 403)
    throttle.refund(ip_key, SETUP_ANY_KEY)  # the right code; a typo in the form below costs nothing
    return ip_key, None


def sign_in(request, user: User) -> None:
    from . import handoff

    login(request._request, user, backend=BACKEND)
    handoff.family(request._request)  # a new sign-in family: signing out ends all of its sessions


def adopt_legacy_data(user: User) -> bool:
    """Installs from before accounts existed kept everything in the data folder. The first admin
    takes that over, so nothing is lost when upgrading."""
    if tenancy.testing():
        return False
    root = settings.DATA_DIR
    legacy = root / "kern.sqlite3"
    if not legacy.exists():
        return False
    dest = tenancy.user_dir(user.id)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("kern.sqlite3", "kern.sqlite3-wal", "kern.sqlite3-shm"):
        if (root / name).exists() and not (dest / name).exists():
            shutil.move(str(root / name), str(dest / name))
    for name in ("media", "git", "backups"):
        src, dst = root / name, dest / name
        if src.is_dir() and not dst.exists():
            shutil.move(str(src), str(dst))
    return True


# ------------------------------------------------------------------ public


@api_view(["GET"])
@permission_classes([AllowAny])
def site_info(request):
    return Response(site_json(request))


@api_view(["POST"])
@permission_classes([AllowAny])
def setup(request):
    """First run: create the first administrator and choose how the server behaves."""
    if site.setup_complete():
        return bad("Setup is already finished.", 409)
    data = request.data if isinstance(request.data, dict) else {}
    ip_key, err = _setup_code_step(request, data)
    if err:
        return err
    try:
        username = check_username(data.get("username"))
        email = check_email(data.get("email"))
        password = check_password_ok(data.get("password"), username, email)
        cfg = data.get("site") if isinstance(data.get("site"), dict) else {}
        with transaction.atomic():
            if site.setup_complete():
                return bad("Setup is already finished.", 409)
            user = User.objects.create_user(username=username, email=email, password=password,
                                            is_staff=True, is_superuser=True)
            site.update(cfg)
            site.mark_setup_complete()
    except ValueError as e:
        return bad(str(e))
    except IntegrityError:
        return bad("That username is taken.")
    adopt_legacy_data(user)
    tenancy.ensure_db(user.id)
    site.retire_setup_code()
    throttle.clear(ip_key)
    sign_in(request, user)
    return Response(site_json(request, user), status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
@parser_classes([MultiPartParser])
def setup_restore(request):
    """First run from a backup: recreate the administrator (and the server settings) saved in it
    and restore their whole workspace. Older backups without an account need a username and
    password in the form. An encrypted copy from S3 needs its recovery key too."""
    from notes import backup, offsite

    if site.setup_complete():
        return bad("Setup is already finished.", 409)
    data = request.data
    ip_key, err = _setup_code_step(request, data)
    if err:
        return err
    f = request.FILES.get("file")
    if not f:
        return bad("Choose a backup file.")
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False, dir=settings.DATA_DIR)
    user = None
    try:
        for chunk in f.chunks():
            tmp.write(chunk)
        tmp.close()
        try:
            offsite.open_upload(tmp.name, data.get("recovery_key"))
            backup.validate(tmp.name)
            acct = backup.read_account(tmp.name) or {}
        except Exception as e:
            return bad(f"Could not read this backup: {e}" if not isinstance(e, ValueError) else str(e))
        try:
            username = check_username(data.get("username") or acct.get("username"))
            email = check_email(data["email"] if data.get("email") else acct.get("email"))
            if data.get("password"):
                pw_hash = make_password(check_password_ok(data.get("password"), username, email))
            else:
                pw_hash = acct.get("password") or ""
                identify_hasher(pw_hash)  # a real Django password hash, or this raises
        except ValueError as e:
            gave_name = data.get("username") or acct.get("username")
            gave_password = data.get("password") or acct.get("password")
            if not gave_name or not gave_password:
                return bad("This backup is from an older version and has no account in it. "
                           "Choose a username and password for the administrator.", need_account=True)
            # They (or the backup) did give an account, but it was refused: say why.
            return bad(str(e), need_account=not (acct.get("username") and acct.get("password")))
        with transaction.atomic():
            if site.setup_complete():
                return bad("Setup is already finished.", 409)
            user = User(username=username, email=email, is_staff=True, is_superuser=True)
            user.password = pw_hash
            try:
                with transaction.atomic():
                    user.save()
            except IntegrityError:
                return bad("That username is taken.")
            cfg = acct.get("site") if isinstance(acct.get("site"), dict) else {}
            if isinstance(data.get("site_name"), str) and data["site_name"].strip():
                cfg = {**cfg, "site_name": data["site_name"]}
            site.update(cfg)
            site.mark_setup_complete()
        tenancy.ensure_db(user.id)
        try:
            with tenancy.use(user.id):
                result = backup.restore(tmp.name, safety=False)
        except Exception as e:
            # Leave the server as it was so setup can be tried again.
            tenancy.forget_db(user.id)
            shutil.rmtree(tenancy.user_dir(user.id), ignore_errors=True)
            GitToken.objects.filter(owner=user.id).delete()
            user.delete()
            from .models import SiteSetting
            SiteSetting.objects.filter(key="setup_complete").delete()
            user = None
            return bad(str(e) if isinstance(e, (ValueError, OSError)) else f"Could not restore this backup: {e}")
    finally:
        if os.path.exists(tmp.name):
            os.remove(tmp.name)
    site.retire_setup_code()
    throttle.clear(ip_key)
    sign_in(request, user)
    out = site_json(request, user)
    out["restored"] = {"counts": result["restored"].get("counts", {}), "created_at": result["restored"].get("created_at"),
                       "contents": result["contents"], "from_account": bool(acct)}
    return Response(out, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    if not site.setup_complete():
        return bad("Finish setup first.", 409)
    data = request.data if isinstance(request.data, dict) else {}
    username = str(data.get("username") or "").strip()[:150]
    password = str(data.get("password") or "")[:1024]
    ip = throttle.client_ip(request)
    # The strict lock is per username *and* address, so a stranger guessing cannot lock the real
    # person out; a much higher per-username limit still stops guessing spread over many addresses.
    ukey, gkey, ikey = f"login:u:{username.lower()}:{ip}", f"login:u:{username.lower()}", f"login:ip:{ip}"
    # Counted before the password check, so parallel guesses cannot all get past the lock.
    wait = throttle.hit((ukey, LOGIN_LIMIT), (gkey, LOGIN_USER_LIMIT), (ikey, LOGIN_IP_LIMIT))
    if wait:
        return bad(f"Too many failed attempts. Try again in {max(1, wait // 60)} min.", 429, retry_after=wait)
    user = User.objects.filter(username__iexact=username).first() if username else None
    global _dummy_hash
    if user is None:
        # Spend the same time as a real check so usernames cannot be probed by timing.
        _dummy_hash = _dummy_hash or make_password("kern-dummy")
        check_password(password, _dummy_hash)
        ok = False
    else:
        ok = user.check_password(password)
    if not ok:
        return bad("Wrong username or password.", 401)  # the attempt is already counted
    if not user.is_active:
        throttle.refund(ukey, gkey, ikey)
        return bad("This account is waiting for an administrator's approval, or has been disabled.", 403)
    second = False
    if totp.enabled(user):
        code = str(data.get("code") or "").strip()[:64]
        if not code:
            # Right password; ask for the second step. Not counted as a failure.
            throttle.refund(ukey, gkey, ikey)
            return bad("Enter the code from your authenticator app.", 401, needs_code=True)
        kind = totp.check_code(user, code)
        if not kind:
            return bad("That code didn't work. Codes change every 30 seconds.", 401, needs_code=True)
        second = True
    throttle.clear(ukey)
    throttle.refund(gkey, ikey)
    tenancy.ensure_db(user.id)
    sign_in(request, user)
    if second:
        totp.mark_session(request._request)
    return Response(site_json(request, user))


@api_view(["POST"])
@permission_classes([AllowAny])
def logout_view(request):
    from . import handoff

    handoff.sign_out_family(request._request)  # this browser on every one of Kern's addresses
    logout(request._request)
    return Response({"ok": True})


@api_view(["GET"])
@permission_classes([AllowAny])
def handoff_start(request):
    """On notes, mail or apps with no session: remember a random state on this address, then ask the home
    address for a ticket (accounts/handoff.py)."""
    from django.conf import settings as dj
    from django.http import HttpResponseRedirect
    from django.utils.http import urlencode

    from . import handoff

    surface = getattr(request._request, "surface", "all")
    home = site.addresses().get("home")
    if surface not in ("notes", "mail", "apps") or not home:
        return HttpResponseRedirect("/login")
    state = handoff.new_state()
    nxt = handoff.safe_next(request.GET.get("next"))
    r = HttpResponseRedirect(f"{home}/api/auth/handoff?" + urlencode({"to": surface, "state": state, "next": nxt}))
    r.set_cookie(handoff.STATE_COOKIE, state, max_age=300, path="/api/auth/", secure=dj.SESSION_COOKIE_SECURE,
                 httponly=True, samesite="Lax")
    r["Cache-Control"] = "no-store"
    return r


@api_view(["GET"])
@permission_classes([AllowAny])
def handoff_view(request):
    """On the home address: send this browser, signed in, to another of Kern's addresses (accounts/handoff.py)."""
    from django.http import HttpResponseRedirect
    from django.utils.http import urlencode

    from . import handoff

    to = str(request.GET.get("to") or "")
    nxt = handoff.safe_next(request.GET.get("next"))
    state = str(request.GET.get("state") or "")
    dest = handoff.target(to)
    surface = getattr(request._request, "surface", "all")
    if dest is None or surface not in ("home", "all") or not handoff.STATE_RE.match(state):
        return bad("Unknown address.", 404)
    u = request.user
    if not (u and u.is_authenticated and u.is_active):
        back = "/api/auth/handoff?" + urlencode({"to": to, "state": state, "next": nxt})
        return HttpResponseRedirect("/login?" + urlencode({"next": back}))
    ticket = handoff.issue(request._request, to, state)
    r = HttpResponseRedirect(f"{dest}/api/auth/accept?" + urlencode({"ticket": ticket, "next": nxt}))
    r["Cache-Control"] = "no-store"
    r["Referrer-Policy"] = "no-referrer"
    return r


@api_view(["GET"])
@permission_classes([AllowAny])
def accept_view(request):
    """On notes, mail or apps: use up a ticket from the home address and start this address's own session."""
    from django.http import HttpResponseRedirect

    from . import handoff

    surface = getattr(request._request, "surface", "all")
    nxt = handoff.safe_next(request.GET.get("next"))
    t = handoff.redeem(str(request.GET.get("ticket") or ""), surface,
                       request.COOKIES.get(handoff.STATE_COOKIE, ""))
    if t is None:
        home = site.addresses().get("home", "")
        r = HttpResponseRedirect(f"{home}/login" if home else "/login")
        r.delete_cookie(handoff.STATE_COOKIE, path="/api/auth/")
        return r
    tenancy.ensure_db(t.user.id)
    login(request._request, t.user, backend=BACKEND)
    request._request.session[handoff.FAMILY_KEY] = t.family
    if t.two_factor:
        totp.mark_session(request._request)
    r = HttpResponseRedirect(nxt)
    r.delete_cookie(handoff.STATE_COOKIE, path="/api/auth/")
    r["Cache-Control"] = "no-store"
    r["Referrer-Policy"] = "no-referrer"
    return r


@api_view(["POST"])
@permission_classes([AllowAny])
def signup(request):
    if not site.setup_complete():
        return bad("Finish setup first.", 409)
    mode = site.get_all()["signup_mode"]
    if mode == "closed":
        return bad("Sign-ups are closed. Ask an administrator for an account.", 403)
    ikey = f"signup:{throttle.client_ip(request)}"
    wait = throttle.locked(ikey)
    if wait:
        return bad("Too many sign-ups from here. Try again later.", 429, retry_after=wait)
    data = request.data if isinstance(request.data, dict) else {}
    try:
        username = check_username(data.get("username"))
        email = check_email(data.get("email"))
        password = check_password_ok(data.get("password"), username, email)
    except ValueError as e:
        return bad(str(e))
    try:
        user = create_user(username=username, email=email, password=password, is_active=(mode == "open"))
    except (IntegrityError, ValueError):
        return bad("That username is taken.")
    throttle.fail(ikey, 10)
    if mode == "approval":
        return Response({"pending": True}, status=202)
    tenancy.ensure_db(user.id)
    sign_in(request, user)
    return Response(site_json(request, user), status=201)


# ------------------------------------------------------------------ signed in


@api_view(["POST"])
def change_password(request):
    user = request.user
    data = request.data if isinstance(request.data, dict) else {}
    key = f"pw:{user.id}"
    wait = throttle.hit((key, 6))
    if wait:
        return bad("Too many attempts. Try again later.", 429, retry_after=wait)
    if not user.check_password(str(data.get("current") or "")):
        return bad("Your current password is wrong.", 403)
    throttle.refund(key)  # right; a new password that is refused below costs nothing
    try:
        pw = check_password_ok(data.get("new"), user.username, user.email)
    except ValueError as e:
        return bad(str(e))
    user.set_password(pw)
    user.save(update_fields=["password"])
    update_session_auth_hash(request._request, user)  # this browser stays signed in; others do not
    throttle.clear(key)
    return Response({"ok": True})


@api_view(["PATCH"])
def update_profile(request):
    data = request.data if isinstance(request.data, dict) else {}
    try:
        if "email" in data:
            request.user.email = check_email(data["email"])
            request.user.save(update_fields=["email"])
    except ValueError as e:
        return bad(str(e))
    return Response(user_json(request.user))


# ------------------------------------------------------------------ administrators


def _dir_size(path) -> int:
    total = 0
    for dp, _d, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def _other_admins(exclude_id) -> int:
    return User.objects.filter(is_staff=True, is_active=True).exclude(id=exclude_id).count()


@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def admin_users(request):
    if request.method == "POST":
        data = request.data if isinstance(request.data, dict) else {}
        try:
            username = check_username(data.get("username"))
            email = check_email(data.get("email"))
            password = check_password_ok(data.get("password"), username, email)
        except ValueError as e:
            return bad(str(e))
        admin = bool(data.get("is_admin"))
        try:
            u = create_user(username=username, email=email, password=password, is_staff=admin, is_superuser=admin)
        except (IntegrityError, ValueError):
            return bad("That username is taken.")
        tenancy.ensure_db(u.id)
        return Response(user_json(u), status=201)
    out = []
    for u in User.objects.order_by("date_joined"):
        j = user_json(u)
        d = tenancy.user_dir(u.id)
        j["storage_bytes"] = _dir_size(d) if d.exists() else 0
        out.append(j)
    return Response(out)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAdmin])
def admin_user_detail(request, user_id):
    u = User.objects.filter(id=user_id).first()
    if not u:
        return bad("No such user.", 404)
    me = request.user
    if request.method == "DELETE":
        if u.id == me.id:
            return bad("You cannot delete your own account.")
        if u.is_staff and u.is_active and not _other_admins(u.id):
            return bad("There must be at least one administrator.")
        tenancy.forget_db(u.id)
        shutil.rmtree(tenancy.user_dir(u.id), ignore_errors=True)
        GitToken.objects.filter(owner=u.id).delete()
        from kernapps.models import App
        App.objects.filter(owner=u.id).delete()  # the apps service stops them and removes their files
        u.delete()
        return Response(status=204)
    data = request.data if isinstance(request.data, dict) else {}
    losing_admin = (("is_admin" in data and not data["is_admin"]) or ("is_active" in data and not data["is_active"]))
    if losing_admin and u.is_staff and u.is_active and not _other_admins(u.id):
        return bad("There must be at least one administrator.")
    if u.id == me.id and "is_active" in data and not data["is_active"]:
        return bad("You cannot disable your own account.")
    try:
        if "email" in data:
            u.email = check_email(data["email"])
        if data.get("password"):
            u.set_password(check_password_ok(data["password"], u.username, u.email))
    except ValueError as e:
        return bad(str(e))
    if "is_admin" in data:
        u.is_staff = u.is_superuser = bool(data["is_admin"])
    if "is_active" in data:
        u.is_active = bool(data["is_active"])
        if u.is_active:
            tenancy.ensure_db(u.id)
    u.save()
    return Response(user_json(u))


@api_view(["POST"])
@permission_classes([IsAdmin])
def admin_user_sign_out(request, user_id):
    """Sign a user out on every browser and device (e.g. a lost phone or a stolen session).
    For the administrator's own account, this browser stays signed in."""
    u = User.objects.filter(id=user_id).first()
    if not u:
        return bad("No such user.", 404)
    keep = request._request.session.session_key if u.id == request.user.id else None
    return Response({"signed_out": totp.end_other_sessions(u, keep)})


@api_view(["GET", "PATCH"])
@permission_classes([IsAdmin])
def admin_site(request):
    if request.method == "PATCH":
        data = request.data if isinstance(request.data, dict) else {}
        try:
            return Response(site.update(data))
        except ValueError as e:
            return bad(str(e))
    return Response(site.get_all())


# ------------------------------------------------------------------ two-factor sign-in


def _mail_connected(user) -> bool:
    try:
        with tenancy.use(user.id):
            from mail.models import MailAccount

            return MailAccount.objects.filter(enabled=True).exists()
    except Exception:
        return False


def _check_password_step(request, user, data) -> Response | None:
    key = f"2fa:{user.id}"
    wait = throttle.hit((key, 6))
    if wait:
        return bad("Too many attempts. Try again later.", 429, retry_after=wait)
    if not user.check_password(str(data.get("password") or "")):
        return bad("Your password is wrong.", 403)
    throttle.refund(key)
    return None


@api_view(["GET"])
def two_factor(request):
    u = request.user
    d = totp.device(u)
    return Response({
        "enabled": bool(d and d.confirmed),
        "recovery_left": totp.recovery_left(u) if d and d.confirmed else 0,
        "session_verified": totp.session_verified(request._request),
        "mail_connected": _mail_connected(u),
    })


@api_view(["POST"])
def two_factor_setup(request):
    """Step 1: password again, then a new secret + QR code to scan."""
    u, data = request.user, request.data if isinstance(request.data, dict) else {}
    if totp.enabled(u):
        return bad("Two-factor sign-in is already on. Turn it off first to use a new authenticator.", 409)
    err = _check_password_step(request, u, data)
    if err:
        return err
    secret, uri = totp.start_setup(u)
    return Response({"secret": secret, "uri": uri, "qr_svg": totp.qr_svg(uri)})


@api_view(["POST"])
def two_factor_confirm(request):
    """Step 2: a first code from the app turns it on. Other sessions are signed out."""
    u, data = request.user, request.data if isinstance(request.data, dict) else {}
    key = f"2fa:{u.id}"
    d = totp.device(u)
    if d is None or d.confirmed:
        return bad("Start the setup first.", 409)
    wait = throttle.hit((key, 6))
    if wait:
        return bad("Too many attempts. Try again later.", 429, retry_after=wait)
    if not totp.verify(u, str(data.get("code") or ""), allow_unconfirmed=True):
        return bad("That code didn't work. Check the time on your phone and try again.")
    d.refresh_from_db()
    d.confirmed = True
    d.save(update_fields=["confirmed"])
    codes = totp.new_recovery_codes(u)
    totp.mark_session(request._request)
    signed_out = totp.end_other_sessions(u, request._request.session.session_key)
    throttle.clear(key)
    return Response({"enabled": True, "recovery_codes": codes, "signed_out": signed_out})


@api_view(["POST"])
def two_factor_disable(request):
    u, data = request.user, request.data if isinstance(request.data, dict) else {}
    if not totp.enabled(u):
        return Response({"enabled": False})
    if _mail_connected(u):
        return bad("Mail needs two-factor sign-in. Disconnect your mail account first (Settings → Mail).", 409)
    err = _check_password_step(request, u, data)
    if err:
        return err
    wait = throttle.hit((f"2fa:{u.id}", 6))
    if wait:
        return bad("Too many attempts. Try again later.", 429, retry_after=wait)
    if not totp.check_code(u, str(data.get("code") or "")):
        return bad("That code didn't work.", 403)
    throttle.refund(f"2fa:{u.id}")
    totp.disable(u)
    request._request.session.pop(totp.SESSION_KEY, None)
    return Response({"enabled": False})


@api_view(["POST"])
def two_factor_recovery(request):
    """New recovery codes (the old ones stop working)."""
    u, data = request.user, request.data if isinstance(request.data, dict) else {}
    if not totp.enabled(u):
        return bad("Two-factor sign-in is off.", 409)
    err = _check_password_step(request, u, data)
    if err:
        return err
    return Response({"recovery_codes": totp.new_recovery_codes(u)})
