"""One-time codes: found in sign-in mail, never in order, invoice or newsletter mail."""

import pytest

from mail.codes import find_code


@pytest.mark.parametrize("subject,body,code", [
    ("Your verification code", "Your verification code is 482913. It expires in 10 minutes.", "482913"),
    ("482913 is your Instagram code", "Hi, someone tried to log in.", "482913"),
    ("G-731904 is your Google verification code", "", "731904"),
    ("Microsoft account security code", "Please use the following security code for the Microsoft account.\n\nSecurity code: 1834567\n\nIf you don't recognize the account, you can click here to remove your email from that account.", "1834567"),
    ("[GitHub] Please verify your device", "Verification code: 25478133\n\nIf you did not attempt to sign in to your account, your password may be compromised.", "25478133"),
    ("Your Apple ID Code", "Your Apple ID Code is: 604183. Don't share it with anyone.", "604183"),
    ("Sign in to Example", "Enter this code to sign in:\n\n\n  715 204  \n\nThis code expires in 15 minutes.", "715204"),
    ("Your login code", "Use the code below to log in\n\nX7K2PQ\n\nNever share this code.", "X7K2PQ"),
    ("Confirm your email", "Your confirmation code is 9921. Don't share it.", "9921"),
    ("Ihr Bestätigungscode", "Ihr Bestätigungscode lautet: 837261", "837261"),
    ("Tu código de verificación", "Tu código de verificación es 554120.", "554120"),
    ("Bank", "Your one-time passcode is 1234-5678. Never share it.", "12345678"),
    ("Verifiering", "Din verifieringskod är 482913", "482913"),
    ("Logga in", "Ange koden nedan för att logga in:\n\n482913", "482913"),
    ("Engångskod", "Din engångskod: 482913. Dela den inte med någon.", "482913"),
    ("Bekræft", "Din bekræftelseskode er 482913", "482913"),
    ("Code", "Your code\n\n​6​0​1​2​3​4​\n\nexpires in 5 minutes", "601234"),
    # Sign-in mail from shops and meeting services is still sign-in mail.
    ("Your Zoom verification code", "Your verification code is 482913. It expires in 10 minutes.", "482913"),
    ("Sign in to Shop", "Your verification code is 482913.\n\nThis week's sale: 20% off everything.", "482913"),
    ("Verify your email", "Use code 482913 to verify your email address.", "482913"),
])
def test_finds_codes(subject, body, code):
    assert find_code(subject, body) == code


FOOT = "\n\nLog in to your account to manage notifications."


@pytest.mark.parametrize("subject,body", [
    ("Your order #482913 has shipped", "Order number 482913. Track your parcel: 1Z999AA10123456784"),
    ("Invoice 2026-1142", "Invoice number: 104422\nTotal: $1234.00\nDue: Dec 12"),
    ("Welcome!", "Thanks for signing up. Call us at 555-1234 or +1 800 555 1234."),
    ("Black Friday", "Use promo code SAVE2026 at checkout for 20% off. Discount code: BF1234"),
    ("Your flight", "Confirmation code: QX7R2L\nFlight 1234 departs at 0930"),
    ("Newsletter", "© 2026 Example Inc. 1234 Main Street, Springfield 49007"),
    ("Meeting notes", "We meet in room 4021 on Dec 2026. The code review is tomorrow."),
    ("Your card", "Your verification is complete for the card ending in 4821."),
    ("Hi", "The PIN for the gate is 1234 (from Bob)"),  # no sign-in words at all... but PIN beside it
    ("Re: verify this", "> Your code is 662301\nThanks, I got it."),
    ("Price alert", "Verify the new price: 1299 kr, down from 1499 kr."),
    ("Two codes", "Your code is 111222. Or use code 333444."),
    ("Weekly digest", "1234 people read your post. 5678 new followers."),
    ("Your parcel is ready", "Your pickup code is 482913. Collect it at the locker." + FOOT),
    ("Ditt paket har kommit", "Din uthämtningskod: 482913" + FOOT),
    ("Paketbox", "Koden till paketboxen är 4821" + FOOT),
    ("Welcome home", "The door code is 4821, the gate code 1234." + FOOT),
    ("Välkommen", "Portkod: 4821" + FOOT),
    ("Guest Wi-Fi", "Wi-Fi code: 48213377" + FOOT),
    ("Parking", "Your parking code is 482913" + FOOT),
    ("Your account", "Log in to your account to see order 482913." + FOOT),
    ("Security alert", "We noticed a new sign-in to your account on Dec 4, 2026 at 10:42 from 192.168.1.20"),
    # Promotions: the code is a promo code.
    ("Our biggest sale is here!", "Use code SAVE2026 at checkout.\nOffer valid for 48 hours."),
    ("Spring promo", "Valid for 7 days. Code: SPRING24"),
    ("Just for you", "Your coupon code is 482913. Valid for 7 days."),
    ("20% off", "Your code is WINTER25. Don't share it, it's 20% off everything."),
    ("Welcome", "Confirm your subscription to get 10% off: use code 482913 at checkout."),
    # Customer numbers and entry codes.
    ("Invoice", "Please verify the invoice.\nCustomer code 55821"),
    ("Your account", "Confirm your details. Customer number: 4821933"),
    ("Visit", "Confirm your visit. The entry code is 4821."),
    # Meeting passcodes.
    ("Zoom meeting invitation", "Join Zoom Meeting\nhttps://zoom.us/j/84567219034\n\nMeeting ID: 845 6721 9034\nPasscode: 482913"),
    ("Project sync", "Microsoft Teams meeting\nJoin on your computer\nMeeting ID: 123 456 789 012\nPasscode: 482913"),
    ("Invitation: Standup", "Join with Google Meet: meet.google.com/abc-defg-hij\nJoin by phone: +1 555 0100 PIN: 482913"),
])
def test_leaves_other_numbers_alone(subject, body):
    assert find_code(subject, body) is None


# --- the pipeline and the API ---------------------------------------------------------

def _deliver(server, engine, i, subject, body, frm="Example <no-reply@example.test>", auth="pass"):
    from django.utils import timezone

    from mail.testing import corpus

    now = timezone.now()
    server.deliver("INBOX", corpus.simple(i, frm, subject, body, auth=auth, date=now), [], now)
    engine.sync_all()


def test_codes_reach_the_list_and_the_message(api, server, engine):
    from datetime import timedelta

    from mail.models import Message

    _deliver(server, engine, 901, "Your sign-in code", "Your verification code is 482913.")
    _deliver(server, engine, 902, "Lunch?", "Shall we meet at 1230 at the usual place?")
    m = Message.objects.get(message_id="m901@sender.test")
    assert m.otp_code == "482913"
    assert Message.objects.get(message_id="m902@sender.test").otp_code == ""

    threads = {t["id"]: t for t in api.get("/api/mail/threads", view="inbox").json()["threads"]}
    assert threads[m.thread_id]["code"] == "482913"
    assert [t["code"] for t in threads.values() if t["id"] != m.thread_id] == [None]
    detail = api.get(f"/api/mail/threads/{m.thread_id}").json()
    assert detail["messages"][-1]["code"] == "482913"

    # Old codes leave the list (they have expired); the email itself keeps showing it.
    Message.objects.filter(pk=m.pk).update(sort_date=m.sort_date - timedelta(hours=2))
    threads = {t["id"]: t for t in api.get("/api/mail/threads", view="inbox").json()["threads"]}
    assert threads[m.thread_id]["code"] is None


def test_no_code_on_phishing(server, engine):
    from mail.models import Message

    _deliver(server, engine, 903, "PayPal: verify your account",
             "Your PayPal verification code is 551204. Reply with it to keep your account open: https://paypa1-secure.example/login",
             frm="PayPal <service@paypa1-secure.example>", auth="fail")
    m = Message.objects.get(message_id="m903@sender.test")
    assert m.risk_level == "high", m.risk_findings
    assert m.otp_code == ""
