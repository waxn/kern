"""Contacts (mail/contacts.py) and contact pictures (mail/contact_photos.py)."""
import base64
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from mail import brand, contact_photos, contacts, imgproxy, lifecycle, preferences, spamfilter
from mail.models import ContactPhoto, Correspondent, Folder, FolderRole, Message
from mail.testing import corpus

pytestmark = pytest.mark.django_db

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg==")


def mail(n, sender, to=corpus.ME, extra=()):
    return corpus.msg([("From", f"Pat Person <{sender}>"), ("To", to), ("Subject", f"Hello {n}"),
                       ("Message-ID", f"<con{n}@x.test>"), ("Date", f"Mon, 16 Nov 2026 10:0{n}:00 +0000"), *extra], "Body")


def folder(role):
    return Folder.objects.get(role=role)


@pytest.fixture
def mailbox(server, engine):
    server.deliver("INBOX", mail(1, "friend@acme.test"))
    server.deliver("INBOX", mail(2, "stranger@other.test"))
    server.deliver("INBOX", mail(3, "news@shop.test", extra=[("List-Unsubscribe", "<mailto:u@shop.test>")]))
    server.deliver("Sent", mail(4, corpus.ME, to="friend@acme.test"))
    engine.sync_all()
    return server


def addrs(view, q=""):
    return [c.address for c in contacts.view_queryset(view, q)]


def row(addr):
    return Correspondent.objects.get(address=addr)


def test_split_between_contacts_and_other(mailbox):
    # Like Google: Contacts are the people you chose; writing to someone makes them a suggestion.
    assert addrs("contacts") == []
    assert addrs("frequent") == ["friend@acme.test"]
    assert set(addrs("other")) == {"friend@acme.test", "stranger@other.test"}  # the newsletter is left out
    assert addrs("other", "shop") == ["news@shop.test"]       # but a search finds it
    assert [c.address for c in contacts.suggestions()] == ["friend@acme.test"]
    contacts.change(row("friend@acme.test"), {"saved": True})
    assert addrs("contacts") == ["friend@acme.test"] and "friend@acme.test" not in addrs("other")
    assert contacts.suggestions() == []
    friend = row("friend@acme.test")
    assert (friend.sent_count, friend.received_count) == (1, 1) and friend.last_sent


def test_drafts_are_not_contact(loaded, server, engine):
    drafts = Folder.objects.filter(role=FolderRole.DRAFTS).first()
    name = drafts.name if drafts else "Drafts"
    server.deliver(name, mail(5, corpus.ME, to="maybe@later.test"), ["\\Draft"])
    engine.sync_all()
    assert not Correspondent.objects.filter(address="maybe@later.test").exists()


def test_api_add_edit_remove(mailbox, api):
    made = api.post("/api/contacts", {"address": "New@Person.test", "name": "New Person"}).json()
    assert made["addr"] == "new@person.test" and made["saved"]
    c = row("friend@acme.test")
    got = api.patch(f"/api/contacts/{c.id}", {"name": "Bestie", "notes": "likes tea", "starred": True}).json()
    assert got["name"] == "Bestie" and got["mailName"] == "Pat Person" and len(got["threads"]) == 2
    listed = api.get("/api/contacts/list", view="contacts").json()
    assert [x["addr"] for x in listed["contacts"]] == ["friend@acme.test", "new@person.test"]
    assert api.get("/api/contacts", q="best").json()[0]["addr"] == "friend@acme.test"
    assert api.delete(f"/api/contacts/{c.id}").status_code == 200
    assert "friend@acme.test" not in addrs("contacts")
    assert api.get("/api/contacts", q="friend@acme").json() == []
    assert row("friend@acme.test").sent_count == 1            # history stays for the safety rules
    assert api.post("/api/contacts", {"address": corpus.ME}).status_code == 400
    assert api.post("/api/contacts", {"address": "nonsense"}).status_code == 400


def test_saved_contacts_are_never_auto_junked(mailbox):
    m = Message.objects.get(message_id="con2@x.test")
    assert not spamfilter.protected(m, {corpus.ME})
    contacts.change(row("stranger@other.test"), {"saved": True})
    assert spamfilter.protected(m, {corpus.ME})


def test_yours_survive_resync_and_disconnect(mailbox, engine):
    contacts.change(row("friend@acme.test"), {"notes": "keep me"})
    lifecycle.clear_cache()
    assert row("friend@acme.test").sent_count == 0
    engine.sync_all()
    assert row("friend@acme.test").sent_count == 1            # rebuilt, not doubled
    lifecycle.forget_local_mail()
    assert list(Correspondent.objects.values_list("address", "notes")) == [("friend@acme.test", "keep me")]


def card(addr, photo=PNG):
    b = base64.b64encode(photo).decode()
    return f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Pat\r\nEMAIL;TYPE=work:{addr}\r\nPHOTO;ENCODING=b;TYPE=PNG:{b[:20]}\r\n {b[20:]}\r\nEND:VCARD\r\n"


def test_card_photo_only_for_the_senders_own_address():
    assert contact_photos.card_photo(card("Pat@Acme.test"), "pat@acme.test") == PNG
    assert contact_photos.card_photo(card("victim@bank.test"), "pat@acme.test") is None
    v4 = f"BEGIN:VCARD\nEMAIL:a@b.test\nPHOTO:data:image/png;base64,{base64.b64encode(PNG).decode()}\nEND:VCARD"
    assert contact_photos.card_photo(v4, "a@b.test") == PNG
    link = "BEGIN:VCARD\nEMAIL:a@b.test\nPHOTO;VALUE=uri:https://evil.test/p.png\nEND:VCARD"
    assert contact_photos.card_photo(link, "a@b.test") is None


def verified(raw: bytes, domain: str) -> bytes:
    """The mail as your provider stamps it when DKIM verified a signature of ``domain``."""
    return f"Authentication-Results: {corpus.AUTHSERV}; spf=none; dkim=pass header.d={domain}; dmarc=none\r\n".encode() + raw


def test_picture_from_a_face_header(loaded, server, engine, api):
    face = [("Face", base64.b64encode(PNG).decode())]
    server.deliver("INBOX", corpus.msg([("From", "Pat Person <forged@acme.test>"), ("To", corpus.ME),
                                        ("Subject", "Hi"), ("Message-ID", "<con7@x.test>"),
                                        ("Date", "Mon, 16 Nov 2026 10:07:00 +0000"), *face], "Body", auth=None))
    engine.sync_all()
    assert not ContactPhoto.objects.filter(address="forged@acme.test").exists()  # nobody vouched for the sender
    server.deliver("INBOX", verified(mail(6, "faced@acme.test", extra=face), "acme.test"))
    engine.sync_all()
    p = ContactPhoto.objects.get(address="faced@acme.test")
    assert p.source == "email" and bytes(p.data) == PNG
    assert api.get("/api/avatars").json()["faced@acme.test"] == p.version
    r = api.get("/api/avatar", a="faced@acme.test")
    assert r.content == PNG and r["Content-Type"] == "image/png" and "sandbox" in r["Content-Security-Policy"]
    assert api.get("/api/avatar", a="nobody@acme.test").status_code == 404


def test_upload_wins_and_svg_is_refused(mailbox, api):
    c = row("friend@acme.test")
    url = f"/api/contacts/{c.id}/photo"
    assert api.upload(url, SimpleUploadedFile("x.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>")).status_code == 400
    assert api.upload(url, SimpleUploadedFile("x.png", PNG)).json()["photoSource"] == "upload"
    assert not contact_photos.store(c.address, "gravatar", PNG)
    assert api.delete(url).json()["photoSource"] == ""


def test_outside_lookups_are_off_by_default(mailbox, monkeypatch):
    monkeypatch.setattr(imgproxy, "fetch", lambda *a, **k: pytest.fail("went outside"))
    monkeypatch.setattr(brand, "_txt", lambda *a, **k: pytest.fail("went outside"))
    assert contact_photos.refresh() == 0
    assert contact_photos.refresh_brands() == 0               # on, but no mail here passed DMARC for its domain


def fake_web(monkeypatch, pictures):
    asked = []

    def fetch(url):
        asked.append(url)
        for part, answer in pictures.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                return imgproxy.Fetched("image/png", answer)
        raise imgproxy.ProxyError("upstream status 404", 404)

    monkeypatch.setattr(imgproxy, "fetch", fetch)
    monkeypatch.setattr(contact_photos, "PAUSE", 0)
    return asked


def test_gravatar_sends_only_a_hash_and_remembers_misses(mailbox, monkeypatch):
    asked = fake_web(monkeypatch, {})
    preferences.update({"photos_gravatar": True})
    assert contact_photos.refresh() == 3                      # businesses too: their pictures help most
    assert asked and all(u.startswith("https://gravatar.com/avatar/") and "@" not in u for u in asked)
    assert contact_photos.refresh() == 0                      # not again for a month


def test_websites_only_for_senders_you_engaged_with(mailbox, monkeypatch):
    asked = fake_web(monkeypatch, {"acme.test/apple": PNG})
    preferences.update({"photos_site_icons": True})
    contact_photos.refresh()
    assert ContactPhoto.objects.get(address="friend@acme.test").source == "site"
    assert not any("other.test" in u or "shop.test" in u for u in asked)  # unread, never written to
    assert contact_photos.site_domain("a@gmail.com") == ""
    assert contact_photos.site_domain("a@tracking123.mail.acme.com") == "acme.com"


def test_turning_a_source_off_deletes_its_pictures(mailbox, api):
    preferences.update({"photos_gravatar": True})
    contact_photos.store("friend@acme.test", "gravatar", PNG)
    api.patch("/api/preferences", {"photos_gravatar": False})
    assert not ContactPhoto.objects.filter(source="gravatar").exists()


def test_local_addresses_are_refused(monkeypatch):
    monkeypatch.setattr(imgproxy.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("127.0.0.1", 443))])
    with pytest.raises(contact_photos.Unreachable):
        contact_photos._get("https://intranet.test/apple-touch-icon.png")


# --- suggestions and details -----------------------------------------------------------

def test_suggestions_can_be_dismissed_and_details_saved(mailbox, api):
    c = row("friend@acme.test")
    listed = api.get("/api/contacts/list", view="contacts").json()
    assert listed["contacts"] == [] and [x["addr"] for x in listed["suggestions"]] == ["friend@acme.test"]
    api.patch(f"/api/contacts/{c.id}", {"dismissed": True})
    assert api.get("/api/contacts/list", view="contacts").json()["suggestions"] == []
    got = api.patch(f"/api/contacts/{c.id}", {"phone": " +1 555  0100 ", "company": "Acme", "jobTitle": "Boss"}).json()
    assert (got["phone"], got["company"], got["jobTitle"], got["saved"]) == ("+1 555 0100", "Acme", "Boss", True)
    assert addrs("contacts", "acme") == ["friend@acme.test"] and addrs("contacts", "555") == ["friend@acme.test"]
    api.delete(f"/api/contacts/{c.id}")
    assert (row(c.address).phone, row(c.address).company) == ("", "")


# --- company logos (BIMI) --------------------------------------------------------------

SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" version="1.2" baseProfile="tiny-ps" viewBox="0 0 10 10">'
       b'<title>Acme</title><rect width="10" height="10" fill="#c00"/></svg>')


def signed(n, sender, result="pass", header_from=None, extra=()):
    dom = header_from or sender.rpartition("@")[2]
    ar = f"{corpus.AUTHSERV}; spf={result} smtp.mailfrom={dom}; dkim={result} header.d={dom}; dmarc={result} header.from={dom}"
    return corpus.msg([("Authentication-Results", ar), ("From", f"Acme <{sender}>"), ("To", corpus.ME),
                       ("Subject", f"Receipt {n}"), ("Message-ID", f"<b{n}@x.test>"),
                       ("Date", f"Mon, 16 Nov 2026 11:0{n}:00 +0000"), *extra], "Thanks", auth=None)


def test_logo_only_next_to_mail_that_passed_for_its_own_domain(loaded, server, engine):
    server.deliver("INBOX", signed(1, "receipts@acme.test"))
    server.deliver("INBOX", signed(2, "spoof@acme.test", result="fail"))
    server.deliver("INBOX", signed(3, "relay@acme.test", header_from="elsewhere.test"))
    server.deliver("INBOX", signed(4, "someone@gmail.com"))
    engine.sync_all()
    shown = {m.from_addr: brand.shows_logo(m) for m in Message.objects.filter(message_id__regex=r"^b\d@x\.test$")}
    assert shown == {"receipts@acme.test": True, "spoof@acme.test": False, "relay@acme.test": False,
                     "someone@gmail.com": False}
    assert row("receipts@acme.test").brand and not row("spoof@acme.test").brand


def test_logos_are_looked_up_per_domain(loaded, server, engine, api, monkeypatch):
    server.deliver("INBOX", signed(1, "receipts@acme.test"))
    server.deliver("INBOX", signed(2, "news@acme.test"))
    server.deliver("INBOX", signed(3, "spoof@evil.test", result="fail"))
    engine.sync_all()
    asked = []
    monkeypatch.setattr(brand, "look_up", lambda d: asked.append(d) or PNG)
    monkeypatch.setattr(contact_photos, "PAUSE", 0)
    contact_photos.refresh_brands(limit=50)
    assert asked.count("acme.test") == 1 and "evil.test" not in asked       # once for the domain
    assert api.get("/api/avatars").json()["@acme.test"]
    assert api.get("/api/avatar", a="@acme.test").content == PNG
    m = Message.objects.get(message_id="b1@x.test")
    got = api.get(f"/api/threads/{m.thread_id}").json()["messages"]
    assert [x["from"]["brand"] for x in got if x["id"] == m.id] == [True]
    assert contact_photos.refresh_brands() == 0                               # not again for a month
    api.patch("/api/preferences", {"photos_brand_logos": False})
    assert not ContactPhoto.objects.filter(source="bimi").exists()


def test_unsafe_logos_are_refused():
    assert brand.safe_svg(SVG)
    for bad in (b'<svg><image href="file:///etc/passwd"/></svg>',
                b'<svg><use xlink:href="https://evil.test/a.svg#x"/></svg>',
                b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>',
                b'<svg><script>alert(1)</script></svg>',
                b'<svg><rect style="fill:url(https://evil.test/p)"/></svg>',
                b'<svg>' + b' ' * brand.MAX_SVG + b'</svg>'):
        assert brand.safe_svg(bad) is None, bad[:40]
    assert brand.safe_svg(b'<svg><use href="#a"/><rect fill="url(#g)"/></svg>')
    png = brand.render(brand.safe_svg(SVG))
    assert png.startswith(b"\x89PNG")


def test_bimi_needs_an_enforced_dmarc_policy(monkeypatch):
    records = {"_dmarc.acme.test": ["v=DMARC1; p=reject"], "default._bimi.acme.test": ["v=BIMI1; l=https://acme.test/l.svg"],
               "_dmarc.lax.test": ["v=DMARC1; p=none"], "default._bimi.lax.test": ["v=BIMI1; l=https://lax.test/l.svg"],
               "_dmarc.http.test": ["v=DMARC1; p=quarantine"], "default._bimi.http.test": ["v=BIMI1; l=http://http.test/l.svg"]}
    monkeypatch.setattr(brand, "_txt", lambda name: records.get(name, []))
    monkeypatch.setattr(brand, "fetch_logo", lambda url: PNG)
    assert brand.look_up("acme.test") == PNG
    assert brand.look_up("mail.acme.test") == PNG             # the organization's record covers it
    assert brand.look_up("lax.test") is None                  # anyone could send as them
    assert brand.look_up("http.test") is None                 # not over https


def test_opening_a_message_puts_its_sender_first(mailbox, api, monkeypatch):
    asked = fake_web(monkeypatch, {})
    preferences.update({"photos_gravatar": True})
    contact_photos.refresh(limit=3)
    before = timezone.now()
    api.post("/api/avatar/want", {"addr": "Stranger@Other.test"})
    p = ContactPhoto.objects.get(address="stranger@other.test")
    assert p.wanted_at and p.checked_at                       # looked up minutes ago and found none: not again
    assert not ContactPhoto.objects.filter(address="@other.test").exists()   # its mail can't show a logo
    assert contact_photos.has_wanted(before)                  # still wakes the worker, once
    ContactPhoto.objects.all().update(checked_at=timezone.now() - timedelta(days=1), wanted_at=None)
    contact_photos.want("stranger@other.test")
    asked.clear()
    pass_started = timezone.now()
    contact_photos.refresh(limit=1)
    assert asked == [contact_photos.gravatar_url("stranger@other.test")]   # first in line
    assert not contact_photos.has_wanted(pass_started)        # nothing new: the worker can sleep


def test_wanting_with_default_settings_doesnt_keep_the_worker_awake(mailbox, monkeypatch):
    monkeypatch.setattr(imgproxy, "fetch", lambda *a, **k: pytest.fail("went outside"))
    before = timezone.now()
    contact_photos.want("stranger@other.test")                # gravatar and site icons are off
    assert not ContactPhoto.objects.filter(address="stranger@other.test").exists()
    started = timezone.now()
    assert contact_photos.refresh() == 0 and contact_photos.refresh_brands() == 0
    assert not contact_photos.has_wanted(started) and not contact_photos.has_wanted(before)


def test_a_dns_failure_is_retried_not_remembered_as_no_logo(monkeypatch):
    import dns.resolver

    class Broken:
        def resolve(self, *a, **k):
            raise dns.resolver.NoNameservers()

    monkeypatch.setattr(brand, "_resolvers", lambda: [Broken(), Broken()])
    with pytest.raises(brand.Unreachable):
        brand.look_up("acme.test")
