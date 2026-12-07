"""One-time codes in sign-in and verification emails ("Your code is 482913"), so the apps can show the
code above the email with a Copy button, as Gmail does. Rules only, and careful: a wrong "code" on an
order or invoice email is worse than none, so a candidate needs a code word right beside it, the email
as a whole has to read like a verification email, and anything that looks like an order, phone or card
number, a price, a date or a promo code is left alone.
"""

from __future__ import annotations

import re

# How much of the body is read: the code is near the top of every email that has one.
MAX_CHARS = 6000

# The email as a whole is about signing in or verifying something.
_OTP_MAIL = re.compile(
    r"verif|one[- ]?time|\botp\b|passcode|pass code|\b2fa\b|two[- ](?:factor|step)|multi[- ]factor|"
    r"security code|login code|log[- ]?in code|sign[- ]?in code|access code|authenticat|"
    r"confirm (?:your|that|it'?s)|expires? in|valid for|(?:do not|don'?t|never) share|"
    r"enter (?:this|the) code|use (?:this|the) code|(?:your|the) code(?: is|:)|\bis your\b[^.\n]{0,30}\bcode\b|"
    # Other languages: Spanish/Portuguese, German, Dutch, French, Italian, Swedish/Danish/Norwegian, Finnish, Polish.
    r"c[oó]digo|bestätigung|sicherheitscode|anmeldecode|einmal|verificatie|inlogcode|"
    r"code de (?:v[ée]rification|s[ée]curit[ée]|connexion|confirmation)|codice|"
    r"engångskod|verifieringskod|säkerhetskod|inloggningskod|bekræftelseskode|engangskode|kode|koodi|\bkod\b|\bkoden\b",
    re.I,
)

# Words only a sign-in or verification email uses (unlike "valid for", "confirm your" or a bare "code",
# which marketing uses too). Promotions and meeting invitations need one of these to be read at all.
_STRONG = re.compile(
    r"verif|one[- ]?time|\botp\b|\b2fa\b|two[- ](?:factor|step)|multi[- ]factor|security code|"
    r"(?:log|sign)[- ]?in code|authenticat|to (?:log|sign)[- ]?in\b|"
    r"bestätigung|sicherheitscode|anmeldecode|einmal|verificatie|inlogcode|"
    r"code de (?:v[ée]rification|s[ée]curit[ée]|connexion|confirmation)|"
    r"engångskod|verifieringskod|säkerhetskod|inloggningskod|bekræftelseskode|engangskode",
    re.I,
)
# A sale or offer: its "code" is a promo code.
_PROMO_MAIL = re.compile(
    r"promo|coupon|discount|voucher|checkout|% ?off\b|\bsale\b|\buse code\b|"
    r"rabatt|gutschein|rabais|descuento|sconto|kampanj",
    re.I,
)
# A meeting invitation: its "passcode" is for joining the call, not for signing in.
_MEETING_MAIL = re.compile(
    r"meeting (?:id|passcode|password|link)|zoom meeting|zoom\.us/|microsoft teams|teams meeting|"
    r"google meet|meet\.google\.com|webex|gotomeeting|join (?:the |our |this )?(?:meeting|call|webinar)|"
    r"dial[- ]in|conference (?:id|call)|webinar",
    re.I,
)

# A word for the code itself, which has to stand right before it (or in a line just above it).
_CODE_WORD = re.compile(
    r"\bcodes?\b|passcode|\botp\b|\bpin\b|token|c[oó]digo|codice|\w*code\b|\w*kod(?:en)?\b|\w*kode(?:n)?\b|\w*koodi\b",
    re.I,
)

# Codes that are not for signing in: these words near a candidate rule it out.
_NOT_OTP = re.compile(
    r"promo|discount|coupon|voucher|gift|referral|redeem|zip|postal|post code|postcode|area code|error|"
    r"order|invoice|receipt|account (?:no|number|#)|acct|\bref\b|reference|ticket|\bcase\b|booking|"
    r"reservation|record locator|itinerary|flight|confirmation (?:number|#|no)|tracking|shipment|parcel|"
    r"phone|\btel\b|\bcall\b|fax|member(?:ship)? (?:no|number|id|#)|customer (?:no|number|id|#)|serial|"
    r"ending in|last (?:4|four)|card|amount|total|price|balance|\bdue\b|\bapt\b|suite|street|\bst\b|"
    r"©|copyright|unsubscribe|bestell|rechnung|kunden|"
    # Codes for things rather than accounts: parcel lockers, doors and gates, Wi-Fi, parking.
    r"pick[- ]?up|uthämt|hämt|locker|\bbox\b|paketbox|door|\bportkod\w*|\bport code|\bgate\b|wi-?fi|parking|parkering|"
    r"ordernummer|order(?:n|nr)|faktura|kvitto|bokning|referens|"
    # Shops, customer numbers, entry codes and meetings.
    r"checkout|% ?off\b|\bsale\b|customer code|entry (?:code|pin)|entrance|meeting|webinar",
    re.I,
)

# Candidates. Digits: 4 to 8, or 6 to 8 in two groups ("123 456", "1234-5678"). Google's "G-123456"
# copies as its digits. Letters and digits: 6 to 8, upper case, at least one of each.
_CANDIDATE = re.compile(
    r"(?<![\w.,/:=?&#$€£¥+@%-])(?<!\d\s)"
    r"(?:"
    r"(?P<g1>\d{3,4})[ -](?P<g2>\d{3,4})"
    r"|(?:G-)?(?P<digits>\d{4,8})"
    r"|(?P<alnum>(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z\d]{6,8})"
    r")"
    r"(?![\w,/:@%-]|\.\d|\s\d|\s?(?:%|usd|eur|sek|kr|€|\$|am\b|pm\b))",
)

_MONTH = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*$", re.I)


def find_code(subject: str, text: str) -> str | None:
    """The one-time code in an email, or None. The subject is read first ("123456 is your code")."""
    subject = _clean(subject or "")
    body = _clean((text or "")[:MAX_CHARS])
    if not _OTP_MAIL.search(subject) and not _OTP_MAIL.search(body):
        return None
    strong = _STRONG.search(subject) or _STRONG.search(body)
    if not strong and any(p.search(subject) or p.search(body) for p in (_PROMO_MAIL, _MEETING_MAIL)):
        return None  # a sale's promo code or a meeting's passcode
    got = _from_lines([subject]) if subject else None
    if got:
        return got
    lines = [ln.strip() for ln in body.splitlines()]
    lines = [ln for ln in lines if not ln.startswith(">")]  # quoted replies are someone else's code
    return _from_lines(lines)


def _clean(s: str) -> str:
    return re.sub(r"[​-‏⁠﻿]", "", s).replace("\xa0", " ")


def _from_lines(lines: list[str]) -> str | None:
    """The best candidate: right after a code word on its own line first, then on a line of its
    own just under one, in reading order. Two different codes equally good: none (we can't tell)."""
    best: tuple[int, int] | None = None
    found: dict[tuple[int, int], set[str]] = {}
    for i, line in enumerate(lines):
        if not line or len(line) > 400:
            continue
        for m in _CANDIDATE.finditer(line):
            code = _value(m)
            if code is None:
                continue
            rank = _rank(lines, i, m)
            if rank is None:
                continue
            key = (rank, i)
            found.setdefault(key, set()).add(code)
            if best is None or key < best:
                best = key
    if best is None:
        return None
    codes = {c for (rank, _), cs in found.items() if rank == best[0] for c in cs}
    return next(iter(codes)) if len(codes) == 1 else None


def _value(m: re.Match) -> str | None:
    if m.group("digits"):
        d = m.group("digits")
        return None if len(set(d)) == 1 and len(d) >= 6 and d[0] == "0" else d  # "000000": a placeholder
    if m.group("g1"):
        a, b = m.group("g1"), m.group("g2")
        return a + b if len(a) == len(b) else None  # "555-1234" is a phone number
    return m.group("alnum")


def _rank(lines: list[str], i: int, m: re.Match) -> int | None:
    """0: a code word just before it on the same line ("Your code is 123456", "123456 is your code").
    1: the candidate is (nearly) the whole line and a code word is on one of the two lines above.
    None: not a code."""
    line = lines[i]
    before, after = line[: m.start()], line[m.end():]
    if _bad_context(before[-40:]) or _bad_context(after[:25]):
        return None
    code = m.group(0)
    if m.group("digits") and len(m.group("digits")) == 4 and re.fullmatch(r"(?:19|20)\d\d", m.group("digits")):
        if not re.search(r"(?:code|pin)\W{0,4}(?:is\W{0,3})?$", before, re.I):
            return None  # a year, unless it is plainly "code: 2047"
    if _MONTH.search(before):
        return None  # "Dec 2026", "March 1234"
    near_before = before[-30:]
    if _CODE_WORD.search(near_before) and not _NOT_OTP.search(near_before):
        return 0
    if re.match(r"\W{0,3}(?:is|est|es|ist|är|er|on)\s+(?:your|the|tu|votre|ihr|din|deine|dein)\b", after, re.I) and \
            _CODE_WORD.search(after[:60]) and not _NOT_OTP.search(after[:60]):
        return 0  # "482913 is your Instagram code"
    alone = len(line) - len(code) <= 4
    if alone:
        for j in range(i - 1, max(-1, i - 4), -1):
            above = lines[j]
            if not above:
                continue
            if _NOT_OTP.search(above):
                return None
            if _CODE_WORD.search(above):
                return 1
            break  # the closest line with text decides
    return None


def _bad_context(s: str) -> bool:
    return bool(_NOT_OTP.search(s))
