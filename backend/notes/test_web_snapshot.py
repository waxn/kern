"""Regression tests for web snapshots and crawls: local fixtures only, no network."""
from django.test import TestCase


class SnapshotFidelityTests(TestCase):
    """Regression tests for snapshot bugs, on local fixtures: what a saved page shows without scripts."""

    def serve(self, files, base_url, page, **kw):
        """Snapshot page (at base_url) with `files` as the only web: {url: (content type, bytes)}."""
        import os
        import tempfile
        from unittest import mock
        from django.test import override_settings
        from notes import snapshot
        self.fetched = []

        def fetch(url, accept, limit, budget=None):
            self.fetched.append(url)
            if url not in files:
                raise ValueError("404")
            ctype, data = files[url]
            if len(data) > limit:
                raise ValueError("too large")
            return url, ctype, data, ctype
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        with override_settings(MEDIA_ROOT=media.name), mock.patch.object(snapshot, "fetch", fetch):
            out = snapshot.Snapshot(9, base_url, **kw).build(page)
        self.media_dir = os.path.join(media.name, "web-pages", "9")
        self.saved = os.listdir(self.media_dir) if os.path.isdir(self.media_dir) else []
        return out

    def test_base_href_applies_once(self):
        # A relative <base href> was applied again in the second pass, so the stylesheet and image
        # resolved to .../assets/assets/... and were dropped.
        files = {"https://x.test/shop/assets/site.css": ("text/css", b"body{color:red}"),
                 "https://x.test/shop/assets/logo.png": ("image/png", b"\x89PNG-logo")}
        page = ('<html><head><base href="assets/"><link rel="stylesheet" href="site.css"></head>'
                '<body><img src="logo.png"></body></html>')
        out = self.serve(files, "https://x.test/shop/", page)
        self.assertNotIn("assets/assets", " ".join(self.fetched))
        self.assertIn("color:red", out)
        self.assertRegex(out, r'<img[^>]*src="/media/web-pages/9/[0-9a-f]{20}\.png"')

    def test_srcset_falls_back_to_next_candidate(self):
        # The best candidate (1600w) is missing: the next one (800w) must be used, not no image at all.
        files = {"https://x.test/a-800.png": ("image/png", b"\x89PNG-800")}
        out = self.serve(files, "https://x.test/", '<img srcset="/a-800.png 800w, /a-1600.png 1600w" alt="x">')
        self.assertRegex(out, r'<img[^>]*src="/media/web-pages/9/[0-9a-f]{20}\.png"')

    def test_lazy_css_background_attribute_is_saved(self):
        # Lazy-loaders keep a background image in a data attribute on any element, not only on <img>.
        files = {"https://x.test/img/hero.jpg": ("image/jpeg", b"\xff\xd8hero")}
        out = self.serve(files, "https://x.test/", '<div class="lazy" data-bg="/img/hero.jpg">Hi</div>')
        self.assertIn("https://x.test/img/hero.jpg", self.fetched)
        self.assertRegex(out, r"background-image:url\(&quot;/media/web-pages/9/[0-9a-f]{20}\.jpg&quot;\)")

    def test_svg_image_href_is_saved(self):
        # An <image> inside an inline SVG loads its picture from href/xlink:href; it was never fetched.
        files = {"https://x.test/pic.png": ("image/png", b"\x89PNG-pic")}
        out = self.serve(files, "https://x.test/", '<svg width="10" height="10"><image href="/pic.png" width="10" height="10"/></svg>')
        self.assertRegex(out, r'<image[^>]*href="/media/web-pages/9/[0-9a-f]{20}\.png"')

    def test_picture_and_noscript_images_are_saved(self):
        import re
        files = {"https://x.test/p.webp": ("image/webp", b"RIFFp"), "https://x.test/p.jpg": ("image/jpeg", b"\xff\xd8p"),
                 "https://x.test/n.png": ("image/png", b"\x89PNGn")}
        page = ('<picture><source type="image/webp" data-srcset="/p.webp">'
                '<img data-src="/p.jpg" src="data:image/gif;base64,R0lGOD" alt="p"></picture>'
                '<noscript><img src="/n.png" alt="n"></noscript>')
        out = self.serve(files, "https://x.test/", page)
        self.assertEqual(len(re.findall(r"/media/web-pages/9/[0-9a-f]{20}\.(?:webp|jpg|png)", out)), 3)
        self.assertNotIn("R0lGOD", out)

    def test_protocol_relative_image_resolves_to_page_scheme(self):
        files = {"https://cdn.test/x.png": ("image/png", b"\x89PNGx")}
        out = self.serve(files, "https://x.test/", '<img src="//cdn.test/x.png">')
        self.assertIn("https://cdn.test/x.png", self.fetched)
        self.assertIn("/media/web-pages/9/", out)

    def test_empty_js_shell_keeps_its_markup_and_noscript_text(self):
        page = ('<html><head><script>window.x=1</script><script src="/app.js"></script></head>'
                '<body><div id="root"></div><noscript><p>Please enable JavaScript</p></noscript></body></html>')
        out = self.serve({}, "https://x.test/", page)
        self.assertIn('<div id="root"></div>', out)
        self.assertIn("<p>Please enable JavaScript</p>", out)
        self.assertNotIn("<script", out)

    def test_identical_assets_under_two_urls_are_stored_once(self):
        # A logo served as /a.png and /b.png?v=3 (same bytes) is one file on disk, not two.
        import re
        files = {"https://x.test/a.png": ("image/png", b"\x89PNG-same"),
                 "https://x.test/b.png?v=3": ("image/png", b"\x89PNG-same")}
        out = self.serve(files, "https://x.test/", '<img src="/a.png"><img src="/b.png?v=3">')
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(len(set(re.findall(r"/media/web-pages/9/[0-9a-f]{20}\.png", out))), 1)

    def test_srcset_fetches_only_the_best_candidate_when_it_exists(self):
        # Both candidates exist: only the best one (1600w) is downloaded and kept; the other is not fetched.
        import re
        files = {"https://x.test/a-800.png": ("image/png", b"\x89PNG-800"),
                 "https://x.test/a-1600.png": ("image/png", b"\x89PNG-1600")}
        out = self.serve(files, "https://x.test/", '<img srcset="/a-800.png 800w, /a-1600.png 1600w" alt="x">')
        self.assertEqual(self.fetched, ["https://x.test/a-1600.png"])
        self.assertEqual(len(self.saved), 1)
        self.assertRegex(out, r'<img[^>]*src="/media/web-pages/9/[0-9a-f]{20}\.png"')
        self.assertEqual(len(re.findall(r"/media/web-pages/9/", out)), 1)


class CrawlBudgetTests(TestCase):
    """A crawl shares what its pages have in common, keeps its pages small, and stops at its budget."""

    CSS = b"p{margin:0}" * 3000 + b".marker-zz{color:red}" + b"@font-face{src:url(/fonts/f.woff2)}"
    FILES = {
        "https://blog.test/css/site.css": ("text/css", None),  # filled in setUp
        "https://blog.test/fonts/f.woff2": ("font/woff2", b"wOF2" * 40000),
        "https://blog.test/img/huge.jpg": ("image/jpeg", b"\xff\xd8" * 1_600_000),  # 3.2 MB
        "https://blog.test/img/small.png": ("image/png", b"\x89PNG" * 500),
        "https://ext.test/deep.css": ("text/css", b"@font-face{src:url(/f2.woff2)} h1{color:blue}"),
        "https://ext.test/f2.woff2": ("font/woff2", b"wOF2" * 100),
        "https://ext.test/big.jpg": ("image/jpeg", b"\xff\xd8" * 200_000),  # 400 KB
        "https://ext.test/small.png": ("image/png", b"\x89PNG" * 100),
    }

    def page(self, title, body):
        return f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode()

    def setUp(self):
        import tempfile
        from unittest import mock
        from django.test import override_settings
        from notes import crawl, snapshot
        from notes.models_web import WebArchive
        self.crawl, self.snapshot = crawl, snapshot
        self.CSS_FILE = (b"p{margin:0}" * 3000 + b".marker-zz{color:red}"
                         + b"@font-face{src:url(/fonts/f.woff2)}")
        files = dict(self.FILES)
        files["https://blog.test/css/site.css"] = ("text/css", self.CSS_FILE)
        self.files = files
        self.site = {
            "https://blog.test/": self.page("Blog", '<article><a href="/p/1">1</a><a href="/p/2">2</a>'
                                            '<a href="/p/3">3</a></article>'),
            "https://blog.test/p/1": self.page("One", '<link rel="stylesheet" href="/css/site.css">'
                                               '<img src="/img/small.png"><a href="https://ext.test/deep">d</a>'),
            "https://blog.test/p/2": self.page("Two", '<link rel="stylesheet" href="/css/site.css">'
                                               '<img src="/img/huge.jpg"><a href="https://ext.test/deep">d</a>'),
            "https://blog.test/p/3": self.page("Three", '<link rel="stylesheet" href="/css/site.css">'
                                               '<img src="/img/small.png">'),
            "https://ext.test/deep": self.page("Deep", '<link rel="stylesheet" href="https://ext.test/deep.css">'
                                               '<img src="https://ext.test/big.jpg"><img src="https://ext.test/small.png">'),
        }
        self.fetched = []
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media = media.name
        for target, kw in (("notes.snapshot.fetch", {"side_effect": self.fake_fetch}),
                           ("notes.views_web.check_url", {"return_value": None}),
                           ("notes.crawl.HOST_DELAY", {"new": 0}),
                           ("notes.crawl.MAX_CRAWL_ASSET", {"new": 2_000_000})):  # the fixtures' sizes are set by it
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)
        o = override_settings(MEDIA_ROOT=self.media)
        o.enable()
        self.addCleanup(o.disable)
        self.a = WebArchive.objects.create(url="https://blog.test/", kind="web",
                                           html_content=snapshot.Snapshot(1, "https://blog.test/").build(
                                               self.site["https://blog.test/"].decode()))
        self.fetched.clear()

    def fake_fetch(self, url, accept, limit, budget=None):
        from notes.crawl import normalize
        page = self.site.get(normalize(url))
        if page is not None:
            self.fetched.append(url)
            return url, "text/html", page, "text/html; charset=utf-8"
        if url not in self.files:
            raise ValueError("404")
        self.fetched.append(url)
        ctype, data = self.files[url]
        if len(data) > limit:
            raise ValueError("too large")
        return url, ctype, data, ctype

    def test_stylesheet_is_fetched_once_per_crawl(self):
        self.crawl.crawl(self.a, 1)
        self.assertEqual(self.fetched.count("https://blog.test/css/site.css"), 1)

    def test_pages_keep_their_stylesheet_in_one_shared_file(self):
        from notes.snapshot import self_contained
        self.crawl.crawl(self.a, 1)
        pages = list(self.a.pages.filter(status="done", depth=1))
        self.assertTrue(pages)
        self.assertFalse(any("marker-zz" in self.crawl.page_html(p) for p in pages))  # the CSS text is not repeated in each page
        self.assertFalse(any(p.html for p in pages))  # kept compressed (html_z)
        html = self.crawl.page_html(pages[0])
        self.assertIn("<link", html)
        served = self_contained(f"c{self.a.id}", html)
        self.assertIn("marker-zz", served)  # ...and it is still shown: inlined when the page is served
        self.assertNotIn("<link", served)

    def test_layer_two_skips_fonts_and_large_images(self):
        self.crawl.crawl(self.a, 2)
        deep = self.a.pages.get(url="https://ext.test/deep")
        self.assertEqual(deep.depth, 2)
        self.assertIn("https://ext.test/deep.css", self.fetched)       # stylesheets kept
        self.assertIn("https://ext.test/small.png", self.fetched)      # small images kept
        self.assertNotIn("https://ext.test/f2.woff2", self.fetched)    # fonts skipped on the last layer
        # The large image is requested, but refused on its size (headers only): nothing of it is kept.
        import os
        d = os.path.join(self.media, "web-pages", f"c{self.a.id}")
        self.assertTrue(all(os.path.getsize(os.path.join(d, n)) <= 300_000 for n in os.listdir(d)))
        self.assertIn("https://ext.test/small.png", self.fetched)
        self.assertIn("https://blog.test/fonts/f.woff2", self.fetched)  # layer 1 keeps its fonts

    def test_layer_one_images_over_the_crawl_asset_cap_are_not_saved(self):
        self.crawl.crawl(self.a, 1)
        self.assertIn("https://blog.test/img/huge.jpg", self.fetched)  # 3.2 MB: over MAX_CRAWL_ASSET, refused
        self.assertFalse(any(n.endswith(".jpg") for n in self.saved_names()))

    def test_crawl_stops_cleanly_at_the_byte_budget(self):
        from unittest import mock
        with mock.patch.object(self.crawl, "MAX_CRAWL_BYTES", 40_000):
            self.crawl.crawl(self.a, 2)
        self.assertLess(self.a.pages.filter(status="done").count(), 4)
        self.assertEqual(self.a.crawl_progress.get("stopped"), "bytes")

    def test_identical_text_pages_are_saved_once_but_empty_shells_are_kept(self):
        article = "<p>" + ("Words about the same thing. " * 20) + "</p>"
        self.a.html_content = self.page("Blog", '<article><a href="/dup/a">a</a><a href="/dup/b">b</a>'
                                        '<a href="/shell/a">s</a><a href="/shell/b">t</a></article>').decode()
        self.site["https://blog.test/dup/a"] = self.page("Same", article)
        self.site["https://blog.test/dup/b"] = self.page("Same", article)
        self.site["https://blog.test/shell/a"] = self.page("", '<div id="root"></div>')
        self.site["https://blog.test/shell/b"] = self.page("", '<div id="root"></div>')
        self.crawl.crawl(self.a, 1)
        titles = sorted(self.a.pages.filter(status="done").values_list("url", flat=True))
        self.assertEqual(sum("/dup/" in u for u in titles), 1)           # the same article: one copy
        self.assertEqual(sum("/shell/" in u for u in titles), 2)         # empty shells: each kept
        self.assertEqual(self.a.crawl_progress["duplicates"], 1)

    def test_a_crawl_can_be_stopped_and_keeps_what_it_saved(self):
        self.a.crawl_status = "running"
        self.a.save(update_fields=["crawl_status"])
        self.crawl.stop(self.a)
        self.crawl.crawl(self.a, 2)
        self.assertEqual(self.a.crawl_progress["stopped"], "asked")
        self.assertGreater(self.a.crawl_progress["skipped"], 0)  # what was left, said as such

    def test_links_over_a_pages_limit_count_as_skipped(self):
        from unittest import mock
        with mock.patch.object(self.crawl, "LINKS_PER_PAGE", {1: 1, 2: 1, 3: 1}):
            self.crawl.crawl(self.a, 1)
        self.assertEqual(self.a.pages.filter(status="done").count(), 1)
        self.assertGreater(self.a.crawl_progress["skipped"], 0)

    def test_crawled_pages_take_reading_sized_images_from_a_srcset(self):
        cands = "https://x.test/a-400.jpg 400w, https://x.test/a-800.jpg 800w, https://x.test/a-1600.jpg 1600w"
        self.assertEqual(self.snapshot.srcset_candidates(cands, "https://x.test/")[0], "https://x.test/a-1600.jpg")
        self.assertEqual(self.snapshot.srcset_candidates(cands, "https://x.test/", self.crawl.CRAWL_IMAGE_WIDTH)[0],
                         "https://x.test/a-800.jpg")

    def test_a_timeout_does_not_drop_a_file_for_the_rest_of_the_crawl(self):
        from unittest import mock
        store = self.snapshot.Store()
        snap = self.snapshot.Snapshot("c1", "https://blog.test/", keep=True, store=store)
        with mock.patch.object(snap, "fetch", side_effect=TimeoutError("slow")):
            self.assertIsNone(snap._get_asset("https://blog.test/img/a.png"))
        self.assertFalse(store.failed)                      # asked again by the next page
        with mock.patch.object(snap, "fetch", side_effect=ValueError("too large")):
            self.assertIsNone(snap._get_asset("https://blog.test/img/b.png"))
        self.assertEqual(len(store.failed), 1)              # refused for what it is: not asked again

    def saved_names(self):
        import os
        d = os.path.join(self.media, "web-pages", f"c{self.a.id}")
        return os.listdir(d) if os.path.isdir(d) else []
