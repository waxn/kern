"""Contacts (mail/contacts.py) and contact pictures (mail/contact_photos.py)."""
import base64

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from mail import contact_photos, contacts, imgproxy, lifecycle, preferences, spamfilter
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
    assert addrs("contacts") == ["friend@acme.test"]
    assert addrs("frequent") == ["friend@acme.test"]
    assert addrs("other") == ["stranger@other.test"]          # the newsletter is left out
    assert addrs("other", "shop") == ["news@shop.test"]       # but a search finds it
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


def test_picture_from_a_face_header(loaded, server, engine, api):
    server.deliver("INBOX", mail(6, "faced@acme.test", extra=[("Face", base64.b64encode(PNG).decode())]))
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
    assert contact_photos.refresh() == 0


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
    assert contact_photos.refresh() == 2                      # people, not the newsletter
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
