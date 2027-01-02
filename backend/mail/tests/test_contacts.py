"""Contacts (mail/contacts.py) and contact pictures (mail/contact_photos.py)."""
import base64
import struct
import zlib
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from mail import brand, contact_photos, contacts, imgproxy, lifecycle, preferences, siteicon, spamfilter
from mail.models import ContactPhoto, Correspondent, Folder, FolderRole, Message
from mail.risk.auth import dmarc_aligned
from mail.testing import corpus

pytestmark = pytest.mark.django_db

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg==")
ICON = __import__("resvg_py").svg_to_bytes(  # a 64px website icon
    svg_string='<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="28" fill="#f60"/></svg>',
    width=64, height=64)
ICON = bytes(ICON)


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


def test_outside_lookups_need_their_setting(mailbox, monkeypatch):
    defaults = preferences.get()
    assert not defaults["photos_gravatar"] and defaults["photos_site_icons"]  # company icons: on, like logos
    preferences.update({"photos_site_icons": False})
    monkeypatch.setattr(imgproxy, "fetch", lambda *a, **k: pytest.fail("went outside"))
    monkeypatch.setattr(brand, "_txt", lambda *a, **k: pytest.fail("went outside"))
    assert contact_photos.refresh() == 0
    assert contact_photos.refresh_brands() == 0               # on, but no mail here passed DMARC for its domain


def fake_web(monkeypatch, pictures):
    asked = []

    def fetch(url, **k):
        asked.append(url)
        for part, answer in pictures.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                if isinstance(answer, imgproxy.Fetched):
                    return answer
                return imgproxy.Fetched("image/png", answer, url)
        raise imgproxy.ProxyError("upstream status 404", 404)

    monkeypatch.setattr(imgproxy, "fetch", fetch)
    monkeypatch.setattr(contact_photos, "PAUSE", 0)
    return asked


def test_gravatar_sends_only_a_hash_and_remembers_misses(mailbox, monkeypatch):
    asked = fake_web(monkeypatch, {})
    preferences.update({"photos_gravatar": True, "photos_site_icons": False})
    assert contact_photos.refresh() == 3                      # businesses too: their pictures help most
    assert asked and all(u.startswith("https://gravatar.com/avatar/") and "@" not in u for u in asked)
    assert contact_photos.refresh() == 0                      # not again for a month


def test_websites_for_senders_in_the_mailbox_but_not_junk(mailbox, engine, monkeypatch):
    mailbox.deliver("Junk", mail(6, "deals@spammy.test"))
    engine.sync_all()
    asked = fake_web(monkeypatch, {"acme.test/apple": ICON, "shop.test/apple": ICON})
    contact_photos.refresh()
    p = ContactPhoto.objects.get(address="friend@acme.test")
    assert p.source == "site" and bytes(p.data).startswith(b"\x89PNG")  # redrawn here, as one clean PNG
    assert ContactPhoto.objects.get(address="news@shop.test").source == "site"  # unread: a list still shows it
    assert not any("spammy.test" in u for u in asked)                          # junk: never contacted
    assert "~acme.test" not in contacts.photo_versions()  # the per-domain copy isn't anyone's picture
    for shared in ("a@gmail.com", "a@proton.me", "a@outlook.com", "x7@simplelogin.com", "x@privaterelay.appleid.com"):
        assert contact_photos.site_domain(shared) == ""
    assert contact_photos.site_domain("a@tracking123.mail.acme.com") == "acme.com"


def test_one_lookup_per_company(mailbox, engine, monkeypatch):
    mailbox.deliver("INBOX", mail(5, "billing@acme.test"))
    engine.sync_all()
    contacts.change(row("billing@acme.test"), {"saved": True})
    asked = fake_web(monkeypatch, {"acme.test/apple": ICON})
    contact_photos.refresh()
    assert {ContactPhoto.objects.get(address=a).source for a in ("friend@acme.test", "billing@acme.test")} == {"site"}
    assert sum("acme.test/apple" in u for u in asked) == 1


def test_unread_mail_that_really_came_from_the_company(loaded, server, engine, monkeypatch):
    server.deliver("INBOX", signed(5, "receipts@brandco.test"))
    server.deliver("INBOX", signed(6, "spoof@fakeco.test", result="fail"))
    engine.sync_all()
    asked = fake_web(monkeypatch, {"brandco.test/apple": ICON})
    for a in ("receipts@brandco.test", "spoof@fakeco.test"):
        contact_photos.want(a)                                # opened, so first in line
    contact_photos.refresh(limit=2)
    assert ContactPhoto.objects.get(address="receipts@brandco.test").source == "site"
    assert not any("fakeco.test" in u for u in asked)


def test_company_logo_beats_the_website_icon(mailbox, engine, monkeypatch):
    mailbox.deliver("INBOX", signed(5, "friend@acme.test"))   # passed DMARC, so the logo shows beside it
    engine.sync_all()
    contact_photos.store(brand.key("acme.test"), "bimi", PNG)
    asked = fake_web(monkeypatch, {"acme.test/apple": ICON})
    contact_photos.refresh()
    assert not ContactPhoto.objects.filter(address="friend@acme.test", source="site").exists()
    assert not any("acme.test" in u for u in asked)
    # A logo found later takes the website icon's place.
    ContactPhoto.objects.filter(address=brand.key("acme.test")).delete()
    contact_photos.store("friend@acme.test", "site", ICON)
    monkeypatch.setattr(contact_photos, "_brand_due", lambda limit: ["acme.test"])
    monkeypatch.setattr(brand, "look_up", lambda d: PNG)
    contact_photos.refresh_brands()
    assert not ContactPhoto.objects.filter(address="friend@acme.test", source="site").exists()


def picture_of(api, addr):
    """What the browser shows for an address when the message itself can't show a logo."""
    if addr not in api.get("/api/avatars").json():
        return None
    return api.get("/api/avatar", a=addr).content


def test_a_subdomain_shows_its_company_icon_unless_it_has_its_own(loaded, server, engine, api, monkeypatch):
    for n, a in enumerate(("news@e.acme.test", "hi@shop.acme.test", "x@u8f3a.acme.test"), 1):
        server.deliver("INBOX", signed(n, a))
    server.deliver("INBOX", mail(4, "plain@mail.acme.test"))  # nobody vouched for it
    engine.sync_all()
    other = brand.render(brand.safe_svg(SVG))
    monkeypatch.setattr(brand, "look_up", lambda d: None)
    asked = fake_web(monkeypatch, {"//acme.test/apple": ICON, "//shop.acme.test/apple": other,
                                   "//e.acme.test/": imgproxy.ProxyError("fetch failed: TimeoutError")})
    contact_photos.refresh(limit=50)
    company, shop = siteicon.picture(ICON, "image/png", True), siteicon.picture(other, "image/png", True)
    assert company != shop
    assert picture_of(api, "news@e.acme.test") == company
    assert picture_of(api, "hi@shop.acme.test") == shop
    assert picture_of(api, "x@u8f3a.acme.test") == picture_of(api, "plain@mail.acme.test") == company
    # A name that may be made for one person, and unverified mail, never make us ask the subdomain.
    assert not any("u8f3a" in u or "//mail.acme" in u for u in asked)
    assert sum("//e.acme.test/" in u for u in asked) == 1     # no answer: not waited for again
    # Someone new at the subdomain gets its icon too, before any lookup of their own.
    ContactPhoto.objects.filter(address="hi@shop.acme.test").delete()
    assert picture_of(api, "hi@shop.acme.test") == shop


def test_a_subdomain_that_redirects_elsewhere_has_no_icon_of_its_own(monkeypatch):
    fake_web(monkeypatch, {"//e.acme.test/favicon.ico": imgproxy.Fetched("image/png", ICON, "https://mailer.example/i.png")})
    assert siteicon.find("e.acme.test", subdomain=True) is None
    fake_web(monkeypatch, {"//e.acme.test/favicon.ico": imgproxy.Fetched("image/png", ICON, "https://www.acme.test/i.png")})
    assert siteicon.find("e.acme.test", subdomain=True)


def test_mail_that_cannot_show_the_logo_shows_the_website_icon(loaded, server, engine, api, monkeypatch):
    server.deliver("INBOX", signed(1, "news@e.acme.test"))
    server.deliver("INBOX", mail(2, "offers@e.acme.test"))    # same company, but no DMARC result
    server.deliver("INBOX", signed(3, "spoof@e.acme.test", result="fail"))
    engine.sync_all()
    fake_web(monkeypatch, {"//acme.test/apple": ICON})
    monkeypatch.setattr(brand, "look_up", lambda d: PNG)
    contact_photos.refresh_brands(limit=50)
    contact_photos.refresh(limit=50)
    versions = api.get("/api/avatars").json()
    assert "@e.acme.test" in versions and "news@e.acme.test" not in versions   # the logo goes first
    assert picture_of(api, "offers@e.acme.test") == siteicon.picture(ICON, "image/png", True)
    assert picture_of(api, "spoof@e.acme.test") is None
    Correspondent.objects.filter(address="offers@e.acme.test").update(brand=True)
    assert picture_of(api, "offers@e.acme.test") is None      # passes now: back to the logo


def test_favicon_is_found_when_the_home_page_hangs(monkeypatch):
    hangs = imgproxy.ProxyError("fetch failed: TimeoutError")
    asked = fake_web(monkeypatch, {"/favicon.ico": ICON, "acme.test/": hangs})
    assert siteicon.find("acme.test")
    assert len(asked) == 3                                    # both home pages, then straight to the favicon
    asked = fake_web(monkeypatch, {"acme.test/": hangs})
    with pytest.raises(siteicon.Unreachable):
        siteicon.find("acme.test")
    assert len(asked) == 4                                    # a dead site is given up on


def test_icons_a_home_page_names_best_first():
    page = ('<html><head><link rel="icon" href="/f16.png" sizes="16x16"><link rel="apple-touch-icon" href="/t.png">'
            '<link rel="icon" type="image/svg+xml" href="/i.svg"><link rel="mask-icon" href="/m.svg">'
            '<link rel="icon" href="http://acme.test/plain.png" sizes="64x64"></head>'
            '<body><link rel="icon" href="/late.png"></body></html>')
    assert siteicon.from_page("https://acme.test/", page) == [
        ("https://acme.test/i.svg", False), ("https://acme.test/t.png", True), ("https://acme.test/f16.png", False)]


def test_icons_are_redrawn_or_refused():
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 64, 64, 0, 0, 1, 32, len(ICON), 22) + ICON
    assert siteicon._from_ico(ico) == ICON
    assert siteicon.picture(ico, "image/x-icon", False).startswith(b"\x89PNG")
    unreadable = ico[:22] + b"BM" + ICON[2:]
    assert siteicon.picture(unreadable, "image/x-icon", False) == unreadable  # a browser may still draw it
    assert siteicon.picture(PNG, "image/png", False) is None                   # 1px: not an icon
    assert siteicon.picture(SVG, "image/svg+xml", False).startswith(b"\x89PNG")
    assert siteicon.picture(b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://x.test/a.png"/></svg>',
                            "image/svg+xml", False) is None                    # reaches outside itself


def rgba(png):
    """The pixels of a PNG written without row filters."""
    w, h = struct.unpack(">II", png[16:24])
    raw = zlib.decompress(png[41: 41 + struct.unpack(">I", png[33:37])[0]])
    return [[tuple(raw[y * (1 + 4 * w) + 1 + 4 * x:][:4]) for x in range(w)] for y in range(h)]


@pytest.mark.parametrize("bits", [1, 4, 8, 24, 32])
def test_bitmap_icons_become_png(bits):
    """Phones may not draw an .ico: red above blue on the left, see-through on the right, 16px."""
    red, blue = b"\0\0\xff", b"\xff\0\0"                      # stored blue, green, red
    def line(color, index):
        if bits == 32:
            return (color + b"\xff") * 8 + bytes(32)
        if bits == 24:
            return color * 16
        n = int("".join(format(index, f"0{bits}b") for _ in range(16)), 2).to_bytes(2 * bits, "big")
        return n + bytes(-len(n) % 4)
    palette = (red + b"\0" + blue + b"\0").ljust(4 << bits, b"\0") if bits <= 8 else b""
    dib = (struct.pack("<IiiHHIIiiII", 40, 16, 32, 1, bits, 0, 0, 0, 0, 0, 0) + palette
           + line(blue, 1) * 8 + line(red, 0) * 8 + b"\x00\xff\0\0" * 16)
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, bits, len(dib), 22) + dib
    px = rgba(siteicon._from_ico(ico))
    assert px[0][0] == (255, 0, 0, 255) and px[15][7] == (0, 0, 255, 255) and px[0][8][3] == px[15][15][3] == 0
    assert siteicon.picture(ico, "image/x-icon", False).startswith(b"\x89PNG")
    for cut in (22, 50, len(ico) // 2):                       # broken files never raise
        siteicon.picture(ico[:cut], "image/x-icon", False)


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


def test_dmarc_reported_for_the_parent_domain_counts_for_its_subdomain():
    def passed(sender, header_from, trusted=True):
        return dmarc_aligned({"trusted": trusted, "dmarc": "pass", "dmarc_from": header_from}, sender)

    assert passed("a@e.acme.test", "acme.test") and passed("a@e.acme.test", "e.acme.test") and passed("a@e.acme.test", "")
    assert not passed("a@acme.test", "e.acme.test") and not passed("a@e.acme.test", "f.acme.test")
    assert not passed("a@one.co.uk", "co.uk") and not passed("a@e.acme.test", "evil.test")
    assert not passed("a@e.acme.test", "acme.test", trusted=False)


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


def test_wanting_with_lookups_off_doesnt_keep_the_worker_awake(mailbox, monkeypatch):
    preferences.update({"photos_site_icons": False})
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


def company(n, sender):
    """Mail from a company sender (a name no contact has, so it isn't taken for an impersonation)."""
    return corpus.msg([("From", f"Acme Team {n} <{sender}>"), ("To", corpus.ME), ("Subject", f"Notice {n}"),
                       ("Message-ID", f"<co{n}@x.test>"), ("Date", "Mon, 16 Nov 2026 11:00:00 +0000")], "Body")


def test_a_company_icon_stands_for_every_address_under_its_domain(mailbox, engine, api, monkeypatch):
    for n, a in ((5, "noreply@eu.us.acme.test"), (6, "billing@acme.test")):
        mailbox.deliver("INBOX", company(n, a))
    mailbox.deliver("Junk", company(7, "security@acme.test"))
    engine.sync_all()
    asked = fake_web(monkeypatch, {"acme.test/apple": ICON})
    contact_photos.site_icon("acme.test")                     # one lookup, at the registrable domain
    assert sum("acme.test/apple" in u for u in asked) == 1 and not any("eu.us.acme.test" in u for u in asked)
    shown = contacts.photo_versions()
    assert shown["noreply@eu.us.acme.test"] == shown["billing@acme.test"] == contact_photos.SHARED_VERSIONS + 1  # an int
    assert "security@acme.test" not in shown                  # its mail went to Junk: no borrowed face
    r = api.get(f"/api/mail/avatar?a=noreply%40eu.us.acme.test&v={shown['noreply@eu.us.acme.test']}")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    assert api.get("/api/mail/avatar?a=security%40acme.test").status_code == 404
    # The company's own logo (BIMI) beats its website icon beside mail that passed DMARC; turning icons off hides them.
    contact_photos.store(brand.key("acme.test"), "bimi", PNG)
    assert "billing@acme.test" in contacts.photo_versions()   # no DMARC result: the logo can't show
    Correspondent.objects.filter(address="billing@acme.test").update(brand=True)
    assert "billing@acme.test" not in contacts.photo_versions()
    ContactPhoto.objects.filter(address=brand.key("acme.test")).delete()
    preferences.update({"photos_site_icons": False})
    assert "billing@acme.test" not in contacts.photo_versions()


def test_known_company_icons_dont_wait_for_the_pause(mailbox, engine, monkeypatch):
    for n in range(5, 9):
        mailbox.deliver("INBOX", company(n, f"team{n}@acme.test"))
    engine.sync_all()
    asked = fake_web(monkeypatch, {"acme.test/apple": ICON})
    assert contact_photos.refresh(limit=1) >= 5              # one website asked, then the rest of acme at once
    assert sum("acme.test/apple" in u for u in asked) == 1


def test_a_company_writing_from_another_address_is_not_an_impersonation(loaded, server, engine, monkeypatch):
    """Companies send from many addresses under one name. Having written to "Acme Support" at acme.test
    doesn't make "Acme Support" <noreply@eu.us.acme.test> an impersonation when that mail passed DMARC for
    its own domain; mail that failed it still is one. Only the first gets the company's icon."""
    from django.core.management import call_command

    def acme(n, sender, result):
        ar = f"{corpus.AUTHSERV}; spf={result} smtp.mailfrom={sender.rpartition('@')[2]}; dmarc={result} header.from={sender.rpartition('@')[2]}"
        return corpus.msg([("Authentication-Results", ar), ("From", f"Acme Support <{sender}>"), ("To", corpus.ME),
                           ("Subject", f"Ticket {n}"), ("Message-ID", f"<imp{n}@x.test>"),
                           ("Date", f"Mon, 16 Nov 2026 12:0{n}:00 +0000")], "Hello", auth=None)

    server.deliver("Sent", corpus.msg([("From", corpus.ME), ("To", "Acme Support <help@acme.test>"), ("Subject", "Help"),
                                       ("Message-ID", "<imp0@x.test>"), ("Date", "Mon, 16 Nov 2026 09:00:00 +0000")], "Hi"))
    server.deliver("INBOX", acme(1, "noreply@eu.us.acme.test", "pass"))
    server.deliver("INBOX", acme(2, "alerts@acme.test", "fail"))
    server.deliver("INBOX", acme(3, "help@acme-support.test", "pass"))  # another domain: still an impersonation
    engine.sync_all()
    call_command("reprocess", stage=["risk"], verbosity=0)
    rules = lambda a: [f.get("rule") for f in Message.objects.get(from_addr=a).risk_findings or []]  # noqa: E731
    assert "contact_impersonation" not in rules("noreply@eu.us.acme.test")
    assert "contact_impersonation" in rules("alerts@acme.test")
    assert "contact_impersonation" in rules("help@acme-support.test")
    fake_web(monkeypatch, {"acme.test/apple": ICON})
    contact_photos.site_icon("acme.test")
    shown = contacts.photo_versions()
    assert "noreply@eu.us.acme.test" in shown and "alerts@acme.test" not in shown


def test_upgrading_forgets_old_no_icon_marks_so_senders_are_looked_up_again():
    """Migration 0014: the old rules marked most senders "nothing found" for a month; those marks go,
    found pictures and BIMI logo checks stay."""
    import importlib

    from django.apps import apps as django_apps
    from django.db import connection

    now = timezone.now()
    ContactPhoto.objects.create(address="noreply@eu.us.acme.test", checked_at=now)
    ContactPhoto.objects.create(address="~acme.test", checked_at=now)
    ContactPhoto.objects.create(address="@acme.test", checked_at=now)
    ContactPhoto.objects.create(address="pat@acme.test", source="site", data=b"png", checked_at=now, version=1)
    mig = importlib.import_module("mail.migrations.0014_look_again_for_company_icons")

    class Editor:
        pass

    editor = Editor()
    editor.connection = connection
    mig.forget_misses(django_apps, editor)
    assert sorted(ContactPhoto.objects.values_list("address", flat=True)) == ["@acme.test", "pat@acme.test"]


def test_inbox_rows_mark_senders_that_may_show_their_logo(loaded, server, engine, api):
    """The list shows a company's logo (BIMI) next to a thread only when that sender's latest message there
    passed DMARC for its own domain, like the open message does; a spoof from the same company gets none."""
    server.deliver("INBOX", signed(1, "reply@rs.email.acme.test"))
    server.deliver("INBOX", signed(2, "spoof@acme.test", result="fail"))
    engine.sync_all()
    rows = [t for v in ("inbox", "junk") for t in api.get(f"/api/mail/threads?view={v}").json()["threads"]]
    marked = {p["addr"]: p.get("brand", False) for t in rows for p in t["participants"] if not p.get("to")}
    assert marked["reply@rs.email.acme.test"] is True
    assert marked["spoof@acme.test"] is False


def test_migration_looks_old_misses_up_again(loaded, server, engine):
    from importlib import import_module
    from types import SimpleNamespace

    from django.apps import apps
    from django.db import connections, router

    server.deliver("INBOX", signed(1, "news@e.acme.test", header_from="acme.test"))
    server.deliver("INBOX", signed(2, "spoof@e.acme.test", result="fail"))
    engine.sync_all()
    Correspondent.objects.update(brand=False)                 # as decided before
    now = timezone.now()
    for key, source, ctype in (("miss@acme.test", "", ""), ("@none.test", "", ""), ("~old.test", "site", "image/x-icon"),
                               ("~ok.test", "site", "image/png")):
        ContactPhoto.objects.create(address=key, source=source, content_type=ctype, data=b"x" if source else b"", checked_at=now)
    db = connections[router.db_for_write(ContactPhoto)]
    import_module("mail.migrations.0015_subdomain_logos_and_icons").forward(apps, SimpleNamespace(connection=db))
    left = dict(ContactPhoto.objects.values_list("address", "checked_at"))
    assert "miss@acme.test" not in left and left["@none.test"] and left["~ok.test"]
    assert left["~old.test"] is None                          # kept until it is fetched again
    assert row("news@e.acme.test").brand and not row("spoof@e.acme.test").brand
