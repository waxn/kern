"""Inbox tabs: Primary, Promotions, Social, Updates and Forums.

The normal scan is `scan()`: plain rules over the sender, the list headers and the subject, with no model
and nothing leaving the server. When the private model (mail/private_ai.py) is on, its answer replaces the
scan's. Primary is "" in the database. Mail from anyone you have written to is always Primary.

Only the Inbox is sorted into tabs; other folders keep whatever the message was given.
"""

from __future__ import annotations

import re

CATEGORIES = ("promotions", "social", "updates", "forums")
LABELS = {"": "Primary", "promotions": "Promotions", "social": "Social", "updates": "Updates", "forums": "Forums"}

# Sender domains (and their subdomains) of social networks and their notification mail.
SOCIAL = frozenset("""
facebookmail.com facebook.com instagram.com linkedin.com twitter.com x.com pinterest.com reddit.com redditmail.com
tiktok.com snapchat.com discord.com discordapp.com nextdoor.com meetup.com tumblr.com mastodon.social threads.net
bsky.app bsky.social quora.com strava.com goodreads.com flickr.com whatsapp.com telegram.org slack.com
""".split())

# Senders that are about your accounts and orders, not about selling.
UPDATE_SENDERS = frozenset("""
github.com gitlab.com bitbucket.org atlassian.net atlassian.com paypal.com stripe.com apple.com id.apple.com
amazon.com ups.com fedex.com usps.com dhl.com
""".split())

UPDATES_SUBJECT = re.compile(
    r"\b(receipt|invoice|your order|order (confirmation|#?\d|shipped|has shipped|update)|has shipped|shipped|out for delivery|"
    r"delivered|tracking|payment (received|confirmation|failed|due)|statement|bill is|renewal|subscription (confirmation|renewal|receipt)|"
    r"password reset|reset your password|verification code|verify your|security (alert|code|notice)|sign[- ]in|"
    r"login (alert|attempt)|your account|confirm your|booking|reservation|itinerary|boarding pass|appointment|"
    r"verification|one-time|otp|2fa|two-factor)\b", re.I)

PROMO_SUBJECT = re.compile(
    r"(\b\d{1,2}\s?%\s?off\b|\b(sale|deals?|discount|coupon|promo(tion)?|clearance|bogo|free shipping|limited[- ]time|"
    r"last chance|ends (today|tonight|soon)|don'?t miss|exclusive offer|special offer|shop now|new arrivals?|"
    r"black friday|cyber monday|flash sale|save up to|\$\d+ off|newsletter|just for you|you'?re invited)\b)", re.I)


def _domain(addr: str) -> str:
    return (addr or "").rsplit("@", 1)[-1].lower().strip()


def _on(dom: str, names) -> bool:
    return any(dom == n or dom.endswith("." + n) for n in names)


# The rules only file mail by themselves when they are at least this sure. Below it the private model
# (mail/private_ai.py) decides, and without one the rules' best guess still stands.
CONFIDENT = 0.90


def scan_scored(from_addr: str, subject: str, headers: dict) -> tuple[str, str, float] | None:
    """(category, why, confidence 0..1) for a message, or None when it looks like ordinary Primary mail.

    `headers` are the lower-cased ones Kern keeps (list-id, list-unsubscribe, precedence, ...). A known social
    network or a bulk sender with an unsubscribe link is near certain; a subject that merely sounds like a
    receipt, or a lone unsubscribe link, is a guess."""
    h = {k.lower(): (v or "") for k, v in (headers or {}).items()}
    dom = _domain(from_addr)
    local = (from_addr or "").split("@", 1)[0].lower()
    subject = subject or ""
    bulk = h.get("precedence", "").strip().lower() in ("bulk", "list", "junk")
    unsub = bool(h.get("list-unsubscribe"))
    automated = h.get("auto-submitted", "").strip().lower() not in ("", "no")

    if _on(dom, SOCIAL):
        return "social", f"It comes from {dom}, a social network.", 0.97
    if _on(dom, UPDATE_SENDERS) and not (unsub and PROMO_SUBJECT.search(subject)):
        return "updates", f"It is an automatic notice from {dom}.", 0.93
    # A promotional subject wins over update words ("order now and save 20%"), since receipts rarely shout.
    promo_subject = bool(PROMO_SUBJECT.search(subject))
    if UPDATES_SUBJECT.search(subject) and not promo_subject:
        return "updates", "The subject reads like a receipt, a delivery, a bill or an account notice.", 0.80 if not (automated or unsub) else 0.88
    if h.get("list-id") and not promo_subject:
        return "forums", f"It was sent through the mailing list {h['list-id'].strip()[:80]}.", 0.92
    if promo_subject and unsub:
        return "promotions", "It looks like marketing: a promotional subject and an unsubscribe link.", 0.96
    if promo_subject or (unsub and (bulk or local in ("news", "newsletter", "deals", "offers", "promo", "promotions",
                                                      "marketing", "hello", "info", "shop", "store", "updates"))):
        conf = 0.93 if (unsub and bulk) else 0.78
        return "promotions", "It looks like marketing: a promotional subject or a bulk-mail sender with an unsubscribe link.", conf
    if unsub and bulk:
        return "promotions", "It was sent in bulk with an unsubscribe link.", 0.93
    if automated or local in ("noreply", "no-reply", "donotreply", "do-not-reply", "notifications", "notification",
                              "alerts", "alert", "mailer-daemon", "billing", "receipts", "orders", "support"):
        return "updates", "It is an automatic message from a service.", 0.75
    if unsub:
        return "promotions", "It has an unsubscribe link, like a newsletter.", 0.70
    return None


def scan(from_addr: str, subject: str, headers: dict) -> tuple[str, str] | None:
    """(category, why) for a message, or None when it looks like ordinary Primary mail (best guess, any confidence)."""
    got = scan_scored(from_addr, subject, headers)
    return (got[0], got[1]) if got else None


def apply(message, category: str, why: str, by: str) -> bool:
    """Put a message in a tab and remember who decided and why (a weight-0 finding: never changes the
    risk score). Returns True when the category changed, so the caller can refresh the thread."""
    category = category if category in CATEGORIES else ""
    keep = [f for f in (message.risk_findings or []) if f.get("rule") != "category"]
    if category or by == "private-model":
        keep.append({"rule": "category", "title": "Inbox tab", "reason": why, "weight": 0, "category": category, "by": by})
    changed = message.category != category
    message.category = category
    message.risk_findings = keep
    message.save(update_fields=["category", "risk_findings"])
    return changed


def note_for(message) -> dict | None:
    """Which tab a message was put in and why, for the message view."""
    for f in message.risk_findings or []:
        if f.get("rule") == "category":
            return {"category": f.get("category", ""), "label": LABELS.get(f.get("category", ""), "Primary"),
                    "reason": f.get("reason", ""), "by": f.get("by", "")}
    return None
