"""Email HTML sanitizer.

SECURITY (review carefully): this is layer 1 of 3 against hostile email.

  1. Here: an allowlist sanitizer (nh3 / ammonia, a real HTML5 parser) drops
     scripts, event handlers, forms, frames, SVG/MathML, <base>, <meta>, and
     any URL that isn't http(s)/mailto. Remote images and CSS url()s are
     removed, or rewritten to go through the signed image proxy when you
     click "load images".
  2. The frontend renders the result in an <iframe sandbox> WITHOUT
     allow-scripts (see frontend/src/lib/emailFrame.js).
  3. A strict CSP: the app's own policy (inherited by the iframe) plus a
     <meta> CSP inside the frame with script-src 'none'.

Any one layer is meant to be enough on its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

import nh3

from . import imgproxy

ALLOWED_TAGS = {
    "a", "abbr", "acronym", "address", "article", "aside", "b", "bdi", "bdo", "big",
    "blockquote", "br", "caption", "center", "cite", "code", "col", "colgroup", "dd",
    "del", "details", "dfn", "div", "dl", "dt", "em", "figcaption", "figure", "font",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "i", "img",
    "ins", "kbd", "li", "main", "mark", "nav", "ol", "p", "pre", "q", "rp", "rt", "ruby",
    "s", "samp", "section", "small", "span", "strike", "strong", "style", "sub",
    "summary", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "time", "tr",
    "tt", "u", "ul", "var", "wbr",
}
# Removed together with everything inside them.
DROP_WITH_CONTENT = {
    "script", "title", "noscript", "template", "iframe", "frame", "frameset", "object",
    "embed", "applet", "svg", "math", "xmp", "plaintext", "noembed", "noframes",
    "select", "textarea", "button", "audio", "video", "canvas", "head", "meta", "link",
}
GENERIC_ATTRS = {
    "style", "class", "id", "dir", "lang", "title", "align", "valign", "bgcolor",
    "width", "height", "border", "color", "face", "size", "role", "aria-label",
    "aria-hidden",
}
TAG_ATTRS = {
    "a": {"href", "name"},
    "img": {"src", "alt"},
    "table": {"cellpadding", "cellspacing", "summary", "frame", "rules"},
    "td": {"colspan", "rowspan", "nowrap", "headers", "scope", "abbr", "axis"},
    "th": {"colspan", "rowspan", "nowrap", "headers", "scope", "abbr", "axis"},
    "col": {"span"},
    "colgroup": {"span"},
    "ol": {"start", "type", "reversed"},
    "ul": {"type"},
    "li": {"value", "type"},
    "time": {"datetime"},
    "font": {"color", "face", "size"},
    "details": {"open"},
    "hr": {"noshade"},
}
URL_SCHEMES = {"http", "https", "mailto", "cid"}

# Sizes a hostile email could use to make the regexes and loops below slow (one email must never
# hold up the web server): a stylesheet or style attribute longer than this is dropped whole, and one
# message gets at most this many CSS tokens (strings, parentheses, url( heads) across all of its CSS.
MAX_CSS_CHARS = 256 * 1024
MAX_CSS_TOKENS = 200_000

# A CSS escape: up to six hex digits and one optional whitespace, an escaped newline, any other
# escaped character, or a lone backslash at the very end.
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|(\r\n|[\r\n\f])|(.)|\Z)", re.DOTALL)
# What _canonical_css leaves of an escape: hex digits and exactly one space.
_CANON_ESCAPE = re.compile(r"\\([0-9a-f]{1,6}) ")
_CSS_DANGER = re.compile(
    r"@import[^;{}]*;?|expression\s*\(|behaviou?r\s*:|-moz-binding|(?:java|vb)script\s*:",
    re.IGNORECASE,
)
_REMOTE_REF = re.compile(r"https?:|//", re.IGNORECASE)
# CSS tokens that matter for remote loads: strings (a newline or the end closes them, as in CSS), the
# functions that take a picture (url() and src() take one argument; image-set(), image() and
# cross-fade() take strings as pictures too), and parentheses, to know which function a string is in.
_CSS_TOKEN = re.compile(
    r"""(?P<str>"[^"\n]*"?|'[^'\n]*'?)"""
    r"|(?P<head>(?:url|src|image-set|cross-fade|image)\()"
    r"|(?P<open>\()|(?P<close>\))",
    re.IGNORECASE,
)
_CSS_WS = re.compile(r"[ \t\r\n\f]*")
_URL_UNQUOTED = re.compile(r"""(?:[^\s"'()\\]|\\[0-9a-f]{1,6} )*""")
_DATA_IMAGE = re.compile(r"data:image/(?![a-z0-9.+-]*svg)[a-z0-9.+-]{1,40};base64,[a-z0-9+/=]*", re.IGNORECASE)
_STYLE_BLOCK = re.compile(r"(<style[^>]*>)(.*?)(</style>)", re.IGNORECASE | re.DOTALL)


def _canonical_css(css: str) -> str:
    """CSS with every escape decoded where that changes nothing about how it parses: escaped letters,
    digits, "-" and "_" (and non-ASCII) become the characters themselves, so "\\75rl(" reads as the
    url( it is and "@\\69mport" as @import; every other escaped character becomes the canonical
    "\\<hex> " form, which can't open or close anything. Idempotent."""

    def repl(m: re.Match) -> str:
        if m.group(1):
            cp = int(m.group(1), 16)
            ch = "\ufffd" if cp == 0 or cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF else chr(cp)
        elif m.group(3) is not None:
            ch = m.group(3)
        else:
            return ""  # an escaped newline, or a backslash at the end: nothing
        if not ch.isascii() or ch.isalnum() or ch in "-_":
            return ch
        return f"\\{ord(ch):x} "

    return _CSS_ESCAPE.sub(repl, css)


def _decode_canonical(value: str) -> str:
    """The text a canonical CSS string or url() stands for (every escape decoded)."""
    return _CANON_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), value)


def _strip_css_comments(css: str) -> str:
    """Comments out (each becomes a space, so its two sides can't join into a new word); one left
    open runs to the end, as in CSS."""
    out, i = [], 0
    while True:
        j = css.find("/*", i)
        if j < 0:
            out.append(css[i:])
            break
        out.append(css[i:j])
        out.append(" ")
        k = css.find("*/", j + 2)
        if k < 0:
            break
        i = k + 2
    return "".join(out)


@dataclass
class SanitizeResult:
    html: str
    remote_images: int  # how many remote resources were blocked (or proxied)
    colors: str = "none"  # how colors were fitted to Kern's theme (mail/colors.py)


class _Ctx:
    def __init__(self, message_pk: int, load_images: bool, cid_map: dict[str, int]):
        self.message_pk = message_pk
        self.load_images = load_images
        self.cid_map = {k.lower(): v for k, v in cid_map.items()}
        self.remote = 0
        self.tokens_left = MAX_CSS_TOKENS

    def remote_url(self, url: str) -> str | None:
        self.remote += 1
        if self.load_images:
            return imgproxy.signed_path(url)
        return None

    def cid_url(self, cid: str) -> str | None:
        att = self.cid_map.get(cid.strip("<>").lower())
        if att is None:
            return None
        return f"/api/mail/messages/{self.message_pk}/attachments/{att}?inline=1"

    def css(self, css: str) -> str:
        """Safe CSS: no script, no binding, no @import, and every picture it names is a remote one
        (counted; proxied with "load images", else none), an attachment of this email, or an inline
        raster data: image. Anything too large or too deeply disguised to be sure of: dropped."""
        if len(css) > MAX_CSS_CHARS or self.tokens_left <= 0:
            return ""
        css = _strip_css_comments(_canonical_css(css))

        def danger(m: re.Match) -> str:
            if m.group(0)[:1] == "@" and _REMOTE_REF.search(m.group(0)):
                self.remote += 1  # a remote stylesheet: never loaded, but it was there
            return " "  # a space, not nothing: the two sides can't join into something new

        for _ in range(5):
            new = _CSS_DANGER.sub(danger, css)
            if new == css:
                break
            css = new
        else:
            return ""  # still finding more after five passes: built to dodge the filter
        return self._pictures(css)

    def _picture(self, value: str) -> str:
        """What one picture reference (a url() or a string in image-set()) becomes."""
        url = _decode_canonical(value).strip()
        low = url.lower()
        if low.startswith(("http://", "https://", "//")):
            new = self.remote_url("https:" + url if low.startswith("//") else url)
            return f"url('{new}')" if new else "none"
        if low.startswith("cid:"):
            new = self.cid_url(url[4:])
            return f"url('{new}')" if new else "none"
        data = re.sub(r"\s+", "", url)
        if _DATA_IMAGE.fullmatch(data):
            return f"url({data})"
        return "none"

    def _url_end(self, css: str, i: int) -> tuple[int, str | None]:
        """Read a url( argument starting at i: (end, value) where end is just past its ")" (or the
        end of the CSS, which also closes it), and value is None for a malformed one."""
        n = len(css)
        j = _CSS_WS.match(css, i).end()
        if j < n and css[j] in "\"'":
            q = css[j]
            k = j + 1
            while k < n and css[k] != q and css[k] != "\n":
                k += 1
            value = css[j + 1:k]
            if k < n and css[k] == "\n":
                value = None  # a string broken by a newline: a bad url, the browser loads nothing
            elif k < n:
                k += 1
        else:
            k = _URL_UNQUOTED.match(css, j).end()
            value = css[j:k]
        k = _CSS_WS.match(css, k).end()
        if k >= n:
            return n, value
        if css[k] == ")" and value is not None:
            return k + 1, value
        close = css.find(")", k)  # a bad url: the browser skips to the next ")"
        return (n if close < 0 else close + 1), None

    def _pictures(self, css: str) -> str:
        out: list[str] = []
        stack: list[bool] = []  # open parentheses: True for a function whose strings are pictures
        pos = 0
        while True:
            m = _CSS_TOKEN.search(css, pos)
            if m is None:
                out.append(css[pos:])
                break
            self.tokens_left -= 1
            if self.tokens_left <= 0:
                return ""
            out.append(css[pos:m.start()])
            pos = m.end()
            if m.group("head"):
                name = m.group("head")[:-1].lower()
                if name in ("url", "src"):
                    pos, value = self._url_end(css, pos)
                    out.append("none" if value is None else self._picture(value))
                else:
                    stack.append(True)
                    out.append(m.group("head"))
            elif m.group("str"):
                s = m.group("str")
                if stack and stack[-1]:
                    closed = len(s) > 1 and s[-1] == s[0]
                    out.append(self._picture(s[1:-1] if closed else s[1:]))
                else:
                    out.append(s)
            elif m.group("open"):
                stack.append(False)
                out.append("(")
            else:
                if stack:
                    stack.pop()
                out.append(")")
        return "".join(out)

    def attribute_filter(self, tag: str, attr: str, value: str):
        if attr == "style":
            return self.css(value)
        if tag == "img" and attr == "src":
            v = value.strip()
            low = v.lower()
            if low.startswith("cid:"):
                return self.cid_url(v[4:])
            if low.startswith(("http://", "https://")):
                return self.remote_url(v)
            if v.startswith("//"):  # "whatever the page uses": https, as in CSS (_picture)
                return self.remote_url("https:" + v)
            return None
        if tag == "a" and attr == "href":
            v = value.strip()
            if v.lower().startswith(("http://", "https://", "mailto:")):
                return v
            return None
        if attr == "id":
            return re.sub(r"[^\w-]", "", value)[:64] or None
        return value


def sanitize_html(markup: str, *, message_pk: int = 0, load_images: bool = False,
                  cid_map: dict[str, int] | None = None, theme: str = "") -> SanitizeResult:
    """theme "dark" or "light" fits the email's colors to Kern's page (mail/colors.py);
    empty keeps them as sent."""
    from . import colors as colors_mod

    ctx = _Ctx(message_pk, load_images, cid_map or {})
    attributes = {"*": set(GENERIC_ATTRS)}
    for tag, attrs in TAG_ATTRS.items():
        attributes[tag] = set(attrs)
    cleaned = nh3.clean(
        markup,
        tags=ALLOWED_TAGS,
        clean_content_tags=DROP_WITH_CONTENT,
        attributes=attributes,
        attribute_filter=ctx.attribute_filter,
        strip_comments=True,
        link_rel="noopener noreferrer nofollow",
        url_schemes=URL_SCHEMES,
        # Relative URLs from the email are already dropped by attribute_filter;
        # only our own rewritten proxy/attachment URLs may be relative.
        url_relative=lambda u: u if u.startswith(("/api/mail/img?", "/api/mail/messages/")) else None,
        set_tag_attribute_values={"a": {"target": "_blank"}},
        id_prefix="m-",
    )

    def style_repl(m):
        body = ctx.css(m.group(2))  # (ctx.css drops a stylesheet larger than MAX_CSS_CHARS)
        # Never let a style block close itself early or open markup.
        body = body.replace("<", "\\3c ")
        return m.group(1) + body + m.group(3)

    cleaned = _STYLE_BLOCK.sub(style_repl, cleaned)
    # <body> is dropped above; keep the colors it set (parsed, re-serialized: never raw text).
    bg, fg = colors_mod.body_colors(markup)
    if bg or fg:
        css = (f"background-color:{bg};" if bg else "") + (f"color:{fg};" if fg else "")
        cleaned = f'<div style="{css}">{cleaned}</div>'
    how = "none"
    if theme:
        cleaned, how = colors_mod.adapt(cleaned, theme)
    return SanitizeResult(html=cleaned, remote_images=ctx.remote, colors=how)


_URL_IN_TEXT = re.compile(r"(https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]])", re.IGNORECASE)


def linkify_text(text: str) -> str:
    """Escape plain text and turn bare URLs into safe links."""
    import html as _html

    out, last = [], 0
    for m in _URL_IN_TEXT.finditer(text):
        out.append(_html.escape(text[last:m.start()]))
        url = m.group(1)
        out.append(
            f'<a href="{_html.escape(url, quote=True)}" target="_blank" '
            f'rel="noopener noreferrer nofollow">{_html.escape(url)}</a>'
        )
        last = m.end()
    out.append(_html.escape(text[last:]))
    return "".join(out)


def mailto_safe(addr: str) -> str:
    return "mailto:" + quote(addr, safe="@.+-_")
