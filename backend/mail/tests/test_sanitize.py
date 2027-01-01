import re

from mail.parsing import parse_message
from mail.sanitize import linkify_text, sanitize_html
from mail.testing import corpus

HOSTILE = corpus.HOSTILE_HTML


def clean(html, **kw):
    return sanitize_html(html, message_pk=1, **kw)


def assert_inert(out: str):
    # Inside <style> the content is CSS, not markup; it must not contain "<"
    # (which could close the element), then it's ignored for the checks below.
    for css in re.findall(r"<style[^>]*>(.*?)</style>", out, re.S | re.I):
        assert "<" not in css, out
        for bad in ("expression(", "@import", "javascript:", "-moz-binding", "evil.example", "tracker.example"):
            assert bad not in css.lower(), out
    out = re.sub(r"(<style[^>]*>).*?(</style>)", r"\1\2", out, flags=re.S | re.I)
    low = out.lower()
    for bad in ("<script", "javascript:", "vbscript:", "<iframe", "<object", "<embed", "<form", "<input",
                "<svg", "<math", "<base", "<meta", "<link", "<template", "<noscript", "expression(",
                "@import", "-moz-binding", "behavior:", "data:text/html", "srcset", "<button"):
        assert bad not in low, f"{bad!r} survived:\n{out}"
    # No event handler attributes anywhere.
    assert not re.search(r"\son[a-z]+\s*=", low), out
    # No remote fetches unless explicitly proxied.
    assert "tracker.example" not in low
    assert "evil.example" not in low


def test_hostile_corpus_is_neutralised():
    res = clean(HOSTILE)
    assert_inert(res.html)
    assert "Hostile HTML test" in res.html
    assert "should vanish" not in res.html  # <title> content dropped
    assert res.remote_images >= 3


def test_links_open_safely():
    out = clean('<a href="https://safe.example/x" target="_self" rel="opener">x</a>').html
    assert 'target="_blank"' in out
    assert "noopener" in out and "noreferrer" in out
    assert "opener\"" not in out.replace("noopener", "")


def test_relative_and_odd_scheme_links_dropped():
    out = clean('<a href="/rel">r</a><a href="file:///etc/passwd">f</a><a href="mailto:a@b.test">m</a>').html
    assert "/rel" not in out and "file:" not in out
    assert "mailto:a@b.test" in out


def test_images_blocked_then_proxied():
    html = '<img src="https://img.example/a.png"><div style="background:url(https://img.example/b.png)">x</div>'
    blocked = clean(html)
    assert "img.example" not in blocked.html
    assert blocked.remote_images == 2
    loaded = clean(html, load_images=True)
    assert loaded.html.count("/api/mail/img?u=https%3A%2F%2Fimg.example") == 2
    assert "&s=" in loaded.html or "&amp;s=" in loaded.html


def test_cid_images_point_at_attachment_endpoint():
    out = clean('<img src="cid:logo@x">', cid_map={"logo@x": 42}).html
    assert "/api/mail/messages/1/attachments/42?inline=1" in out
    unknown = clean('<img src="cid:nope@x">').html
    assert "cid:" not in unknown


def test_style_block_cannot_break_out():
    out = clean("<style>p{color:red}</style><p>x</p>").html
    assert "<style>" in out and "color:red" in out
    out2 = clean("<style>a{} </style><script>alert(1)</script>").html
    assert "<script" not in out2


def test_mxss_classics():
    payloads = [
        '<noscript><p title="</noscript><img src=x onerror=alert(1)>">',
        "<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>",
        "<svg><p><style><img src=x onerror=alert(1)></style></p></svg>",
        '<form><math><mtext></form><form><mglyph><style></math><img src onerror=alert(1)>',
        "<img src=x:alert(1) onerror=eval(src)>",
        '<a href="&#106;avascript:alert(1)">x</a>',
        '<a href="jav&#x09;ascript:alert(1)">x</a>',
        "<div style=\"background:url('javascript:alert(1)')\">x</div>",
        "<<script>script>alert(1)<</script>/script>",
        '<img """><script>alert(1)</script>">',
    ]
    for pl in payloads:
        out = clean(pl).html
        assert_inert(out)


def test_every_corpus_html_is_inert():
    for item in corpus.build():
        pm = parse_message(item.raw)
        if pm.html:
            assert_inert(clean(pm.html).html)


def test_linkify_text_escapes():
    out = linkify_text('<b>hi</b> see https://x.example/a?b=1&c=2. "quote"')
    assert "<b>" not in out
    assert 'href="https://x.example/a?b=1&amp;c=2"' in out
    assert "&quot;quote&quot;" in out or "\"quote\"" not in out.split(">")[-1]


def test_email_cannot_smuggle_our_own_relative_urls():
    out = clean('<img src="/api/mail/messages/9/attachments/1?inline=1"><a href="/api/mail/img?u=x&s=y">a</a>'
                '<img src="//api/mail/img?u=x"><img src="/api/messages/9/attachments/1">').html
    assert "/api/" not in out


# --- hostile CSS: slow inputs and disguised remote loads ---------------------------------

import time

import pytest

SLOW_INPUTS = [
    "<style>" + "a" * 200_000 + "</style>",                    # no braces: quadratic rule regex
    "<style>" + "url(" * 50_000 + "</style>",                  # unterminated url( after url(
    "<style>" + "url()" * 40_000 + "</style>",
    "<style>" + "@import" * 28_000 + "</style>",
    "<style>" + "/*" * 100_000 + "</style>",
    "<style>" + "\\" * 200_000 + "</style>",
    "<style>.a{x:image-set(" + "(" * 200_000 + "</style>",
    "<style>" + "java" * 20_000 + "javascript:" + "script:" * 20_000 + "</style>",
    "<body" * 40_000,
    '<p style="' + "url(" * 50_000 + '">x</p>',
]


@pytest.mark.parametrize("markup", SLOW_INPUTS, ids=range(len(SLOW_INPUTS)))
@pytest.mark.parametrize("theme", ["", "dark", "light"])
def test_hostile_css_sanitizes_in_linear_time(markup, theme):
    start = time.perf_counter()
    clean(markup, theme=theme)
    assert time.perf_counter() - start < 1.0


def test_huge_stylesheet_is_dropped():
    out = clean("<style>p{color:red}" + "x" * 300_000 + "</style><p>x</p>").html
    assert "color:red" not in out and "<p>x</p>" in out


@pytest.mark.parametrize("markup", [
    '<div style="background:url(https://evil.example/x.png">x</div>',          # EOF closes a url(
    '<div style="background:\\75rl(https://evil.example/t.png)">x</div>',     # CSS escape in the name
    '<div style="background:url(\\68ttps://evil.example/t.png)">x</div>',     # ... and in the URL
    '<div style="background-image:image-set(&quot;https://evil.example/t.png&quot; 1x)">x</div>',
    "<style>.a{background:-webkit-image-set('https://evil.example/t.png' 1x)}</style>",
    "<style>.a{background:cross-fade('https://evil.example/t.png', red)}</style>",
    "<style>.a{background:image-set(/*\"*/\"https://evil.example/c.png\" 1x)}</style>",  # comment hides a quote
    '<style>@\\69mport "https://evil.example/x.css";</style>',              # escaped at-rule
    '<style>@import url(https://evil.example/x.css);</style>',
])
def test_disguised_remote_loads_are_blocked_and_counted(markup):
    res = clean(markup)
    assert "evil.example" not in res.html, res.html
    assert res.remote_images == 1, res.html
    loaded = clean(markup, load_images=True)
    assert "evil.example" not in loaded.html.replace("evil.example%2F", ""), loaded.html  # only proxied


@pytest.mark.parametrize("markup", [
    '<div style="background:url(javajavascript:script:alert(1))">x</div>',
    "<style>.a{b:javajavascript:script:alert(1)}</style>",
    "<style>.a{width:expressexpression(ion(alert(1))}</style>",
    '<div style="-moz--moz-bindingbinding:url(x.xml)">x</div>',
])
def test_dangerous_css_removal_reaches_a_fixpoint(markup):
    css = " ".join(re.findall(r'style="([^"]*)"|<style>(.*?)</style>', clean(markup).html, re.S)[0])
    low = css.lower()
    assert "javascript:" not in low and "expression(" not in low and "-moz-binding" not in low, css


def test_ordinary_css_survives_canonicalisation():
    out = clean('<style>p{font-family:"\\5FAE\\8F6F\\96C5\\9ED1";color:#123456}'
                '.q:after{content:"\\201C"}</style><p>x</p>').html
    assert "微软雅黑" in out and "color:#123456" in out and "“" in out
    data = clean('<div style="background:url(data:image/png;base64,iVBOR)">x</div>').html
    assert "data:image/png;base64,iVBOR" in data
    assert "svg" not in clean('<div style="background:url(data:image/svg+xml;base64,PHN2Zz4=)">x</div>').html


def test_attachment_head_styles_are_lifted_in_linear_time():
    from mail.api.views import _lift_head_styles

    page = "<html><head><title>t</title><style>p{color:red}</style></head><body><p>x</p></body></html>"
    out = _lift_head_styles(page)
    assert out.startswith("<style>p{color:red}</style>") and "<title>" not in out and "<p>x</p>" in out
    for hostile in ("<head>" + "<style>" * 100_000 + "</head>", "<head" * 100_000, "<head>" * 100_000):
        start = time.perf_counter()
        _lift_head_styles(hostile)
        assert time.perf_counter() - start < 1.0


def test_protocol_relative_picture_is_counted_and_proxied():
    markup = '<img src="//img.example/a.png">'
    blocked = sanitize_html(markup)
    assert blocked.remote_images == 1 and "img.example" not in blocked.html
    loaded = sanitize_html(markup, load_images=True)
    assert "/api/mail/img?u=https%3A%2F%2Fimg.example%2Fa.png&amp;s=" in loaded.html
