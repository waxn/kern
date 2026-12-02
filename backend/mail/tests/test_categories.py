"""Inbox tabs (mail/categorize.py): the normal scan, the private model's answer, and the API filter."""
import pytest

from mail import categorize, private_ai
from mail.models import Folder, FolderRole, Message
from mail.testing import corpus

pytestmark = pytest.mark.django_db


def inbox():
    return Folder.objects.get(role=FolderRole.INBOX)


def scan(sender, subject="Hello", **headers):
    return (categorize.scan(sender, subject, headers) or ("", ""))[0]


def test_scan_rules():
    assert scan("friend@gmail.com") == ""
    assert scan("notification@facebookmail.com", "Ann commented") == "social"
    assert scan("noreply@github.com", "[repo] new issue") == "updates"
    assert scan("billing@shop.test", "Your receipt from Shop") == "updates"
    assert scan("orders@shop.test", "Your order has shipped") == "updates"
    assert scan("deals@shop.test", "Weekend sale: 30% off everything") == "promotions"
    assert scan("news@brand.test", "Our latest", **{"list-unsubscribe": "<mailto:u@brand.test>", "precedence": "bulk"}) == "promotions"
    assert scan("dev@lists.test", "[dev] patch v2", **{"list-id": "<dev.lists.test>"}) == "forums"
    # A shouting subject beats update words, a person beats everything
    assert scan("shop@brand.test", "Order now and save 20% off", **{"list-unsubscribe": "<x>"}) == "promotions"


def test_scan_gives_a_reason():
    got = categorize.scan("notification@linkedin.com", "New connection", {})
    assert got[0] == "social" and "linkedin.com" in got[1]


def mail(n, sender, subject, extra=()):
    return corpus.msg([("From", f"S <{sender}>"), ("To", corpus.ME), ("Subject", subject),
                       ("Message-ID", f"<cat{n}@x.test>"), ("Date", f"Mon, 16 Nov 2026 10:0{n}:00 +0000"), *extra], "Body text")


def deliver(server, engine):
    server.deliver("INBOX", mail(1, "friend@gmail.com", "Lunch?"))
    server.deliver("INBOX", mail(2, "deals@shop.test", "Flash sale: 40% off", [("List-Unsubscribe", "<mailto:u@shop.test>")]))
    server.deliver("INBOX", mail(3, "notification@facebookmail.com", "Ann tagged you"))
    server.deliver("INBOX", mail(4, "orders@shop.test", "Your order has shipped"))
    server.deliver("INBOX", mail(5, "dev@lists.test", "[dev] question", [("List-Id", "<dev.lists.test>")]))
    engine.sync_folder(inbox())


def tab_ids(api, tab):
    """This test's own mail in a tab (the `loaded` fixture has other mail in the Inbox too)."""
    got = api.get("/api/threads", view="inbox", category=tab).json()["threads"]
    ids = [m.message_id for m in Message.objects.filter(thread_id__in=[t["id"] for t in got])]
    return sorted(i for i in ids if i.startswith("cat"))


def test_pipeline_sorts_inbox_into_tabs_and_api_filters(loaded, engine, server, api):
    deliver(server, engine)
    assert tab_ids(api, "primary") == ["cat1@x.test"]
    assert tab_ids(api, "promotions") == ["cat2@x.test"]
    assert tab_ids(api, "social") == ["cat3@x.test"]
    assert tab_ids(api, "updates") == ["cat4@x.test"]
    assert tab_ids(api, "forums") == ["cat5@x.test"]
    everything = {t["id"] for t in api.get("/api/threads", view="inbox").json()["threads"]}
    in_tabs = set()
    for tab in ("primary", "promotions", "social", "updates", "forums"):
        in_tabs |= {t["id"] for t in api.get("/api/threads", view="inbox", category=tab).json()["threads"]}
    assert in_tabs == everything  # every conversation is in exactly one tab
    promos = api.get("/api/threads", view="inbox", category="promotions").json()
    assert promos["total"] == len(promos["threads"])
    tabs = api.get("/api/folders").json()["tabs"]
    assert tabs["promotions"]["total"] == promos["total"] and tabs["promotions"]["unread"] >= 1


def test_select_all_in_a_tab_only_touches_that_tab(loaded, engine, server, api):
    deliver(server, engine)
    r = api.post("/api/threads/actions", {"action": "read", "all": {"view": "inbox", "category": "promotions"}})
    assert r.json()["count"] >= 1
    assert Message.objects.get(message_id="cat2@x.test").seen
    assert not Message.objects.get(message_id="cat1@x.test").seen


def test_people_you_wrote_to_stay_primary(loaded, engine, server):
    from mail.models import Correspondent

    Correspondent.objects.create(address="deals@shop.test", sent_count=2)
    server.deliver("INBOX", mail(2, "deals@shop.test", "Flash sale: 40% off", [("List-Unsubscribe", "<mailto:u@shop.test>")]))
    engine.sync_folder(inbox())
    assert Message.objects.get(message_id="cat2@x.test").category == ""


def test_category_parsing():
    assert private_ai.category("VERDICT: inbox\nCATEGORY: Promotions\nREASON: x") == "promotions"
    assert private_ai.category("CATEGORY: social") == "social"
    assert private_ai.category("CATEGORY: primary") == ""
    assert private_ai.category("<think>category: forums</think>VERDICT: inbox") is None
    assert private_ai.category("VERDICT: inbox") is None


@pytest.fixture
def on(api, monkeypatch):
    def off(*a, **k):
        raise private_ai.PrivateAIError("off")

    monkeypatch.setattr(private_ai, "_request", off)
    assert api.post("/api/private-ai", {"baseUrl": "http://192.168.1.20:1234/v1/", "model": "qwen"}).status_code == 200
    private_ai._state.clear()


def test_private_model_chooses_the_tab(loaded, on, engine, server, api, monkeypatch):
    monkeypatch.setattr(private_ai, "complete", lambda s, p, **k: "VERDICT: inbox\nCATEGORY: updates\nREASON: A bill.")
    server.deliver("INBOX", mail(1, "friend@gmail.com", "Lunch?"))  # the scan says Primary; the model says Updates
    engine.sync_folder(inbox())
    private_ai.sort_pending()
    m = Message.objects.get(message_id="cat1@x.test")
    assert m.category == "updates"
    assert tab_ids(api, "updates") == ["cat1@x.test"] and tab_ids(api, "primary") == []
    assert categorize.note_for(m)["by"] == "private-model"


def test_rules_only_file_mail_when_90_percent_sure():
    sure = categorize.scan_scored("notification@facebookmail.com", "Ann commented", {})
    assert sure[0] == "social" and sure[2] >= categorize.CONFIDENT
    promo = categorize.scan_scored("deals@shop.test", "Weekend sale: 30% off", {"list-unsubscribe": "<mailto:u@shop.test>"})
    assert promo[0] == "promotions" and promo[2] >= categorize.CONFIDENT
    # A lone unsubscribe link, or a receipt-sounding subject, is only a guess: the private model decides those.
    guess = categorize.scan_scored("hi@somewhere.test", "Hello", {"list-unsubscribe": "<mailto:u@somewhere.test>"})
    assert guess[0] == "promotions" and guess[2] < categorize.CONFIDENT
    receipt = categorize.scan_scored("a@b.test", "Your receipt from Shop", {})
    assert receipt[0] == "updates" and receipt[2] < categorize.CONFIDENT


def test_model_reads_every_new_message_but_sure_rules_keep_their_tab(loaded, on, engine, server, monkeypatch):
    asked = []
    monkeypatch.setattr(private_ai, "complete", lambda s, p, **k: asked.append(p) or "VERDICT: inbox\nCATEGORY: primary\nREASON: Fine.")
    server.deliver("INBOX", mail(2, "deals@shop.test", "Flash sale: 40% off", [("List-Unsubscribe", "<mailto:u@shop.test>")]))
    server.deliver("INBOX", mail(6, "hi@somewhere.test", "Hello", [("List-Unsubscribe", "<mailto:u@somewhere.test>")]))
    engine.sync_folder(inbox())
    private_ai.sort_pending()
    assert len(asked) == 2  # both were read: the model's junk verdict still counts for mail the rules are sure of
    assert Message.objects.get(message_id="cat2@x.test").category == "promotions"  # 90% sure: the rules' tab stands
    assert Message.objects.get(message_id="cat6@x.test").category == ""  # a guess: the model's tab wins


def test_model_can_junk_mail_the_rules_were_sure_of(loaded, on, engine, server, monkeypatch):
    monkeypatch.setattr(private_ai, "complete", lambda s, p, **k: "VERDICT: junk\nREASON: Marketing you said to junk.")
    server.deliver("INBOX", mail(2, "deals@shop.test", "Flash sale: 40% off", [("List-Unsubscribe", "<mailto:u@shop.test>")]))
    engine.sync_folder(inbox())
    private_ai.sort_pending()
    assert Message.objects.get(message_id="cat2@x.test").folder.role == FolderRole.JUNK


def test_unsure_mail_keeps_the_rules_guess_when_the_model_names_no_tab(loaded, on, engine, server, monkeypatch):
    monkeypatch.setattr(private_ai, "complete", lambda s, p, **k: "VERDICT: inbox\nREASON: Fine.")
    server.deliver("INBOX", mail(6, "hi@somewhere.test", "Hello", [("List-Unsubscribe", "<mailto:u@somewhere.test>")]))
    engine.sync_folder(inbox())
    private_ai.sort_pending()
    assert Message.objects.get(message_id="cat6@x.test").category == "promotions"


def test_rules_explain_their_sorting_too(loaded, engine, server, api):
    deliver(server, engine)
    m = Message.objects.get(message_id="cat2@x.test")
    body = api.get(f"/api/mail/threads/{m.thread_id}").json()
    note = next(x for x in body["messages"] if x["id"] == m.pk)["privateSort"]
    assert note["by"] == "rules" and note["verdict"] == "inbox" and note["tab"] == "Promotions" and note["tabReason"]
    assert note["teach"] is False  # no private model: nothing to teach
    plain = Message.objects.get(message_id="cat1@x.test")
    body = api.get(f"/api/mail/threads/{plain.thread_id}").json()
    note = next(x for x in body["messages"] if x["id"] == plain.pk)["privateSort"]
    assert note["tab"] == "Primary" and note["tabReason"]
