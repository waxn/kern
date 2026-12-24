"""Encrypted copies of backups on S3 storage (Amazon S3 or anything that speaks its protocol).

After each daily or manual backup the newest one is encrypted here and then uploaded, so the storage provider only ever
sees ciphertext, sizes and times. The format is age (https://age-encryption.org), so a copy opens with
the recovery key even without Kern:  ``age -d -i key.txt kern-….zip.age > kern.zip``

SECURITY (read carefully):

- The server keeps only the public half of the recovery key. The key itself is shown once, when it is
  made, and it is not used until the user says it is saved ("pending" until then). Restoring asks for it. It is on purpose
  not stored: a copy that needs something from the lost server would be useless exactly when it is needed.
- The S3 secret is sealed with ``kern.secretbox`` and never returned by the API.
- Users type the address, so it goes through ``remote_guard`` (public addresses only, unless the
  administrator allows local ones) when it is saved and before every use.
- A copy that is fetched is untrusted input and is checked like an uploaded backup.

The settings are files in the user's folder, not rows in the database: a restore replaces the database,
and going back to last month's notes must not turn off or redirect today's copies.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import tempfile

import pyrage
from django.utils import timezone

from kern import secretbox, tenancy

from . import backup, remote_guard

log = logging.getLogger(__name__)

CONFIG = "offsite.json"
SYNC = "offsite-sync.json"    # the last upload: {"state", "name", "size", "ok_at", "error", "error_at", "warning"}
FETCH = "offsite-fetch.json"  # the last copy brought back: {"state", "name", "local", "error"}
AGE_MAGIC = b"age-encryption.org/v1"
TMP_PREFIX = ".offsite-work-"
CHECK_NAME = "kern-connection-check"
KEEP_DEFAULT = 30
_sync_lock = backup._UserLock("offsite-sync")
_fetch_lock = backup._UserLock("offsite-fetch")


class OffsiteError(ValueError):
    """Something the user can act on, in words for them."""


# ------------------------------------------------------------------ encryption


def new_key() -> tuple[str, str]:
    """(recovery key, its public half)"""
    i = pyrage.x25519.Identity.generate()
    return str(i), str(i.to_public())


def _identity(key):
    """The recovery key as typed or pasted (also a whole age key file, with its comment lines)."""
    found = re.findall(r"AGE-SECRET-KEY-1[A-Z0-9]+", str(key or "").upper())  # a text field drops line breaks
    try:
        if len(found) == 1:
            return pyrage.x25519.Identity.from_str(found[0])
    except pyrage.IdentityError:
        pass
    raise OffsiteError("That isn't a recovery key. It starts with AGE-SECRET-KEY-1.")


def is_encrypted(path) -> bool:
    with open(path, "rb") as f:
        return f.read(len(AGE_MAGIC)) == AGE_MAGIC


def decrypt_file(src, dst, key) -> None:
    identity = _identity(key)
    need, free = os.path.getsize(src), shutil.disk_usage(os.path.dirname(os.path.abspath(dst))).free
    if need + backup.RESTORE_DISK_HEADROOM > free:
        raise OffsiteError("Not enough free disk space to decrypt this backup.")
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        try:
            pyrage.decrypt_io(fin, fout, [identity])
            return
        except (pyrage.DecryptError, OSError) as e:
            if isinstance(e, OSError) and e.errno:  # a real disk error, not a failed check
                raise
            if "matching keys" in str(e):
                raise OffsiteError("This recovery key doesn't open this copy.") from None
            raise OffsiteError("This copy is damaged or incomplete.") from None


def open_upload(path, key) -> None:
    """Decrypt an uploaded backup in place if it is an encrypted copy; leave a plain one alone."""
    if not is_encrypted(path):
        return
    if not str(key or "").strip():
        raise OffsiteError("This backup is encrypted. Enter its recovery key.")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=TMP_PREFIX)
    os.close(fd)
    try:
        decrypt_file(path, tmp, key)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ------------------------------------------------------------------ settings

FIELDS = ("endpoint", "region", "bucket", "prefix", "keep")


def _clean(data: dict) -> dict:
    """The settings that are not secret, checked; raises OffsiteError."""
    endpoint = str(data.get("endpoint") or "").strip().rstrip("/")
    if endpoint and "://" not in endpoint:
        endpoint = "https://" + endpoint
    region = str(data.get("region") or "").strip().lower()
    if region and not re.fullmatch(r"[a-z0-9-]{1,40}", region):
        raise OffsiteError("The region looks like eu-central-1.")
    if not endpoint and not region:
        raise OffsiteError("Enter the region of your bucket, like eu-central-1.")
    bucket = str(data.get("bucket") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,61}[A-Za-z0-9]", bucket) or ".." in bucket:
        raise OffsiteError("Enter the name of the bucket (letters, digits, dots and dashes).")
    prefix = str(data.get("prefix") or "").strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{0,200}", prefix) or ".." in prefix or "//" in prefix:
        raise OffsiteError("The folder may have letters, digits, dots, dashes and slashes.")
    try:
        keep = int(data.get("keep", KEEP_DEFAULT))
    except (TypeError, ValueError):
        raise OffsiteError("How many copies to keep is a number.") from None
    if not 0 <= keep <= 3650:
        raise OffsiteError("Keep between 1 and 3650 daily copies, or 0 to keep all of them.")
    return {"endpoint": endpoint, "region": region, "bucket": bucket, "prefix": prefix + "/" if prefix else "", "keep": keep}


def config() -> dict:
    return backup.read_state(CONFIG)


def ready(cfg: dict) -> bool:
    return bool(cfg.get("recipient") and cfg.get("access_key") and cfg.get("secret_enc"))


def portable() -> dict | None:
    """What goes into a backup: where the copies are, for setting it up again on a new server. No keys."""
    cfg = config()
    return {k: cfg[k] for k in FIELDS if k in cfg} if cfg.get("bucket") else None


def adopt(raw: bytes) -> None:
    """After a restore: remember where the copies went, if this server has no settings of its own. It
    stays off until the S3 keys and a recovery key are entered (the backup may come from anyone)."""
    if config():
        return
    try:
        backup.write_state(CONFIG, _clean(json.loads(raw)))
    except (ValueError, AttributeError, OSError):
        log.info("restore: the S3 settings in the backup were not usable")


def public() -> dict:
    cfg, sync, fetch = config(), backup.read_state(SYNC), backup.read_state(FETCH)
    running, fetching = _sync_lock.locked(), _fetch_lock.locked()
    if sync.get("state") == "running" and not running:
        sync = {**sync, "state": "error", "error": "The upload was interrupted. It is tried again by itself."}
    if fetch.get("state") == "running" and not fetching:
        fetch = {**fetch, "state": "error", "error": "The download was interrupted. Try again."}
    return {
        "configured": bool(cfg), "enabled": ready(cfg), "has_secret": bool(cfg.get("secret_enc")),
        "needs_confirm": bool(cfg.get("pending") and not cfg.get("recipient")),
        "endpoint": "", "region": "", "bucket": "", "keep": KEEP_DEFAULT, "prefix": _default_prefix(),
        **{k: cfg[k] for k in (*FIELDS, "access_key", "recipient", "pending") if k in cfg},
        "sync": {**sync, "running": running}, "fetch": {**fetch, "running": fetching},
    }


def _default_prefix() -> str:
    """Two people using one bucket must not share a folder: each would tidy up the other's copies."""
    from django.contrib.auth.models import User
    name = User.objects.filter(id=tenancy.current_uid()).values_list("username", flat=True).first() or ""
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")
    return f"kern/{name}/" if name else "kern/"


def save(data: dict) -> dict:
    """Check the settings against the bucket and keep them. Returns public() and, when a recovery key
    was made, that key: the only time it is ever shown."""
    old = config()
    cfg = {**{k: old[k] for k in ("recipient",) if k in old}, **_clean(data)}
    cfg["access_key"] = str(data.get("access_key") or "").strip()
    secret = str(data.get("secret_key") or "").strip()
    if not cfg["access_key"]:
        raise OffsiteError("Enter the access key ID.")
    if secret:
        cfg["secret_enc"] = secretbox.encrypt(secret)
    elif old.get("secret_enc") and old.get("access_key") == cfg["access_key"]:
        cfg["secret_enc"] = old["secret_enc"]
    else:
        raise OffsiteError("Enter the secret access key.")
    made = None
    if str(data.get("recovery_key") or "").strip():  # one the user already has, from another server say
        cfg["recipient"] = str(_identity(data["recovery_key"]).to_public())
    elif not cfg.get("recipient"):  # none yet, or one nobody saved
        made, cfg["pending"] = new_key()
    warning = check(cfg)
    backup.write_state(CONFIG, cfg)
    backup.write_state(SYNC, {"warning": warning} if warning else {})  # an old error is about the old settings
    return {**public(), "recovery_key": made}


def renew_key() -> dict:
    """A new recovery key. Copies use the one before it until the new one is confirmed as saved."""
    cfg = config()
    if not cfg.get("secret_enc"):
        raise OffsiteError("Set up S3 first.")
    key, cfg["pending"] = new_key()
    backup.write_state(CONFIG, cfg)
    return {**public(), "recovery_key": key}


def confirm(recipient: str) -> dict:
    """The user has saved the key that belongs to ``recipient``: start uploading."""
    cfg = config()
    if not cfg.get("pending") or cfg["pending"] != recipient:  # made anew in another tab
        raise OffsiteError("This recovery key was replaced by a newer one. Reload the page.")
    cfg["recipient"] = cfg.pop("pending")
    backup.write_state(CONFIG, cfg)
    return public()


def disconnect() -> None:
    """Forget the settings and the S3 keys. The copies in the bucket stay."""
    for n in (CONFIG, SYNC, FETCH):
        (tenancy.data_dir() / n).unlink(missing_ok=True)


# ------------------------------------------------------------------ S3


def _client(cfg: dict):
    import boto3
    from botocore.config import Config
    if cfg["endpoint"]:
        try:
            remote_guard.check_url(cfg["endpoint"], http="local")
        except remote_guard.RemoteNotAllowed as e:
            raise OffsiteError(str(e)) from None
    try:
        secret = secretbox.decrypt(cfg["secret_enc"])
    except (KeyError, secretbox.SecretBoxError):
        raise OffsiteError("The saved S3 secret can't be opened on this server. Enter it again.") from None
    # The keys are always given: boto3 must never fall back to the server's own AWS identity.
    session = boto3.session.Session(aws_access_key_id=cfg["access_key"], aws_secret_access_key=secret)
    return session.client(
        "s3", region_name=cfg["region"] or "us-east-1", endpoint_url=cfg["endpoint"] or None,
        config=Config(
            signature_version="s3v4", connect_timeout=15, read_timeout=60, retries={"max_attempts": 4, "mode": "standard"},
            s3={"addressing_style": "path" if cfg["endpoint"] else "virtual"}, ignore_configured_endpoint_urls=True,
            # Many S3-compatible services don't know the newer checksum headers. age finds any damage itself.
            request_checksum_calculation="when_required", response_checksum_validation="when_required"))


def _explain(e: BaseException) -> str:
    from botocore import exceptions as x
    if isinstance(e, OffsiteError):
        return str(e)
    if isinstance(e, x.ClientError):
        code = str(e.response.get("Error", {}).get("Code", ""))
        status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code == "InvalidAccessKeyId":
            return "S3 doesn't know this access key ID."
        if code == "SignatureDoesNotMatch":
            return "S3 refused the secret access key."
        if code == "NoSuchBucket":
            return "There is no bucket with this name at this address."
        if code in ("RequestTimeTooSkewed",):
            return "This server's clock is wrong, so S3 refuses its requests."
        if code == "AccessDenied" or status == 403:
            return f"S3 refused access ({e.operation_name}). The key needs to list, read and write in this bucket."
        if status in (301, 307, 400) and code in ("PermanentRedirect", "AuthorizationHeaderMalformed", "301", "307"):
            return "The bucket is in another region. Check the region."
        return f"S3 answered with an error: {code or status} ({e.operation_name})."
    if isinstance(e, x.SSLError):
        return "The connection to the S3 server is not secure (its certificate was refused)."
    if isinstance(e, (x.HTTPClientError, x.ConnectionError)):
        return "Couldn't reach the S3 server. Check the address."
    if type(e).__module__.startswith(("boto", "s3transfer")):
        cause = e.__cause__ or e.__context__
        return _explain(cause) if cause else "The transfer to or from S3 failed."
    return backup.explain(e)


def check(cfg: dict) -> str | None:
    """Write, find, read back and delete a small encrypted object, so what is saved is known to work.
    Raises OffsiteError; returns a warning if only deleting is not allowed."""
    key = cfg["prefix"] + CHECK_NAME
    try:
        s3 = _client(cfg)
        body = pyrage.encrypt(b"kern", [pyrage.x25519.Recipient.from_str(cfg.get("recipient") or cfg["pending"])])
        s3.put_object(Bucket=cfg["bucket"], Key=key, Body=body)
        found = s3.list_objects_v2(Bucket=cfg["bucket"], Prefix=key).get("Contents") or []
        if key not in [o["Key"] for o in found] or s3.get_object(Bucket=cfg["bucket"], Key=key)["Body"].read() != body:
            raise OffsiteError("The bucket didn't give back what was written to it.")
    except Exception as e:
        log.info("S3 check failed: %s", e)
        raise OffsiteError(_explain(e)) from e
    try:
        s3.delete_object(Bucket=cfg["bucket"], Key=key)
    except Exception as e:
        log.info("S3 check: deleting is not allowed: %s", e)
        return NO_DELETE
    return None


NO_DELETE = "This key may not delete, so old copies stay until you remove them (or a lifecycle rule does)."
REMOTE_RE = re.compile(r"^(kern-(\d{8}-\d{6})(?:-\d+)?(?:-([a-z]+))?\.zip)\.age$")


def _objects(s3, cfg: dict) -> list[dict]:
    """The copies in our folder of the bucket, newest first. Anything else there is not ours: left out."""
    out = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=cfg["bucket"], Prefix=cfg["prefix"]):
        for o in page.get("Contents") or []:
            name = o["Key"][len(cfg["prefix"]):]
            m = REMOTE_RE.match(name)
            if m:
                out.append({"name": name, "size": o["Size"], "kind": m.group(3) or "manual",
                            "created_at": _stamp(m.group(2)).isoformat()})
    return sorted(out, key=lambda o: (o["created_at"], o["name"]), reverse=True)


def _stamp(text: str) -> dt.datetime:
    try:
        return dt.datetime.strptime(text, "%Y%m%d-%H%M%S").replace(tzinfo=dt.UTC)
    except ValueError:
        return dt.datetime.fromtimestamp(0, dt.UTC)


def remote_list() -> list[dict]:
    cfg = config()
    if not cfg.get("secret_enc"):
        return []
    try:
        return _objects(_client(cfg), cfg)
    except Exception as e:
        log.info("listing the copies on S3 failed: %s", e)
        raise OffsiteError(_explain(e)) from e


# ------------------------------------------------------------------ uploading


def _newest():
    """The newest backup made here (not a safety copy, nor one brought back from S3)."""
    d = backup._bdir()
    best = None
    for n in os.listdir(d) if d.exists() else ():
        if not backup.NAME_RE.match(n) or not (backup.AUTO_RE.match(n) or re.search(r"\d\.zip$", n)):
            continue
        try:
            t = os.stat(d / n).st_mtime_ns
        except OSError:
            continue
        if best is None or (t, n) > best[0]:
            best = ((t, n), d / n)
    return best[1] if best else None


def sync(now: bool = False) -> bool:
    """Upload the newest backup if it is not on S3 yet. True if one was uploaded. Never raises.
    After a failure it waits a while before the next try (``now``: the user asked, so don't wait)."""
    try:
        if not ready(config()):
            return False
        lock = _sync_lock._l()
        if not lock.acquire(blocking=False):
            return False  # another worker is at it; the next pass sees whether something is left
        try:
            return _sync(now)
        finally:
            lock.release()
    except Exception:
        log.exception("the S3 copy could not run")
        return False


def _sync(now: bool) -> bool:
    cfg, st, path = config(), backup.read_state(SYNC), _newest()
    if path is None or (st.get("name") == path.name and st.get("ok_at")):
        return False
    failed = backup._parse_time(st.get("error_at"))
    if failed and not now and timezone.now() - failed < backup.RETRY:
        return False
    keep = {k: st[k] for k in ("name", "size", "ok_at", "warning") if k in st}
    backup.write_state(SYNC, {**keep, "state": "running"})
    try:
        size, warning = _upload(cfg, path)
    except Exception as e:
        log.warning("copying %s to S3 failed", path.name, exc_info=True)
        backup.write_state(SYNC, {**keep, "state": "error", "error": _explain(e), "error_at": timezone.now().isoformat()})
        return False
    done = {"state": "ok", "name": path.name, "size": size, "ok_at": timezone.now().isoformat()}
    backup.write_state(SYNC, {**done, "warning": warning} if warning else done)
    return True


def _clean_leftovers(kind: str) -> None:
    """Working files of a transfer that was cut short. The caller holds that kind's lock."""
    for n in os.listdir(tenancy.data_dir()):
        if n.startswith(f"{TMP_PREFIX}{kind}-"):
            (tenancy.data_dir() / n).unlink(missing_ok=True)


def _upload(cfg: dict, path) -> tuple[int, str | None]:
    from boto3.s3.transfer import TransferConfig
    _clean_leftovers("up")
    s3 = _client(cfg)
    key = cfg["prefix"] + path.name + ".age"
    with open(path, "rb") as src:  # stays readable even if the backup is deleted meanwhile
        need, free = os.fstat(src.fileno()).st_size, shutil.disk_usage(tenancy.data_dir()).free
        if need + backup.RESTORE_DISK_HEADROOM > free:
            raise OffsiteError("Not enough free disk space to encrypt the backup.")
        with tempfile.NamedTemporaryFile(dir=tenancy.data_dir(), prefix=TMP_PREFIX + "up-") as tmp:
            pyrage.encrypt_io(src, tmp, [pyrage.x25519.Recipient.from_str(cfg["recipient"])])
            tmp.flush()
            size = os.path.getsize(tmp.name)
            # In parts when it is big; a failed upload removes its parts.
            s3.upload_file(tmp.name, cfg["bucket"], key, Config=TransferConfig(max_concurrency=4),
                           ExtraArgs={"ContentType": "application/octet-stream"})
    stored = {o["name"]: o for o in _objects(s3, cfg)}
    if stored.get(path.name + ".age", {}).get("size") != size:
        raise OffsiteError("The copy on S3 is not complete.")
    return size, _prune(s3, cfg, list(stored.values()), path.name + ".age")


def _prune(s3, cfg: dict, stored: list[dict], just_uploaded: str) -> str | None:
    """Delete daily copies beyond the number to keep. Manual ones stay until the user deletes them."""
    if not cfg["keep"]:
        return None
    old = [o["name"] for o in stored if o["kind"] == "auto"][cfg["keep"]:]
    for name in old:
        if name == just_uploaded:
            continue
        try:
            s3.delete_object(Bucket=cfg["bucket"], Key=cfg["prefix"] + name)
        except Exception as e:
            log.warning("deleting the old copy %s on S3 failed: %s", name, e)
            return NO_DELETE
    return None


# ------------------------------------------------------------------ bringing a copy back


def fetch(name: str, key: str) -> dict:
    """Download and decrypt a copy into the list of backups, in the background (big ones take longer
    than a request may). It then restores like any other backup."""
    if not REMOTE_RE.match(name or ""):
        raise OffsiteError("There is no such copy.")
    _identity(key)  # a typo is told at once
    cfg = config()
    if not cfg.get("secret_enc"):
        raise OffsiteError("Set up S3 first.")
    lock = _fetch_lock._l()
    if not lock.acquire(blocking=False):
        raise OffsiteError("Another copy is being downloaded. Wait until it is done.")
    try:
        backup.write_state(FETCH, {"state": "running", "name": name})
    except BaseException:
        lock.release()
        raise

    def run():
        try:
            try:
                local = _fetch(cfg, name, key)
                backup.write_state(FETCH, {"state": "ok", "name": name, "local": local})
            except Exception as e:
                log.warning("getting %s from S3 failed", name, exc_info=not isinstance(e, OffsiteError))
                backup.write_state(FETCH, {"state": "error", "name": name, "error": _explain(e)})
        finally:
            lock.release()
            tenancy.close_connections()

    tenancy.spawn(run)
    return public()


def _fetch(cfg: dict, name: str, key: str) -> str:
    _clean_leftovers("down")
    m = REMOTE_RE.match(name)
    plain_name = m.group(1)[:-4]
    if m.group(3):
        plain_name = plain_name[: -len(m.group(3)) - 1]
    local = plain_name + "-remote.zip"  # a kind of its own: not counted or tidied up as a daily backup
    s3 = _client(cfg)
    size = s3.head_object(Bucket=cfg["bucket"], Key=cfg["prefix"] + name)["ContentLength"]
    if 2 * size + backup.RESTORE_DISK_HEADROOM > shutil.disk_usage(tenancy.data_dir()).free:
        raise OffsiteError("Not enough free disk space to download this copy.")
    tmp = tempfile.mkstemp(dir=tenancy.data_dir(), prefix=TMP_PREFIX + "down-")
    out = tempfile.mkstemp(dir=tenancy.data_dir(), prefix=TMP_PREFIX + "down-")
    for fd, _p in (tmp, out):
        os.close(fd)
    try:
        s3.download_file(cfg["bucket"], cfg["prefix"] + name, tmp[1])
        decrypt_file(tmp[1], out[1], key)
        backup.validate(out[1])
        t = _stamp(m.group(2)).timestamp()
        os.utime(out[1], (t, t))  # listed under the time the backup was made
        backup._bdir().mkdir(parents=True, exist_ok=True)
        os.replace(out[1], backup._bdir() / local)
    finally:
        for _fd, p in (tmp, out):
            if os.path.exists(p):
                os.unlink(p)
    return local
