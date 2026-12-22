import http.server
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import audit  # noqa: E402

ORG = ('<script type="application/ld+json">{"@type":"Organization","name":"X","url":"/","logo":"l",'
       '"description":"d","address":"a","telephone":"1","founder":"f","sameAs":["s"]}</script><script type="application/ld+json">{"@type":"WebSite","inLanguage":["en"]}</script>')
TEXT = "word " * 80


def html(path, body, head="", lang="en", title=None):
    return (f'<html lang="{lang}"><head><title>{title or "Title " + path}</title>'
            f'<meta name="description" content="About {path}"><meta property="og:image" content="i">'
            f'<link rel="canonical" href="{{base}}{path}">{head}</head><body>{body}</body></html>')


GOOD = {
    "/": html("/", ORG + f"<h1>Shoes</h1><h2>What is it?</h2><p>{'w ' * 30}</p><p>{TEXT}</p>"),
    "/a/one": html("/a/one", f"<h1>One</h1><p>{TEXT}</p>"),
    "/robots.txt": "User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml",
    "/llms.txt": "# X",
    "/sitemap.xml": "<urlset><url><loc>{base}/</loc></url><url><loc>{base}/a/one</loc></url></urlset>",
}
BAD = {
    "/": html("/", '<svg><title>UZ</title></svg><h1>Slogan</h1><div>Load</div>'
                   f'<div hidden id="S:0"><p>{TEXT}</p></div><script type="application/ld+json">{{oops</script>'),
    "/a/one": html("/a/one", "<p>tiny</p>", '<meta name="robots" content="noindex">'),
    "/robots.txt": "User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /",
    "/sitemap.xml": "<urlset>" + "".join(
        f"<url><loc>{{base}}{p}</loc><lastmod>2026-01-02T03:04:05Z</lastmod></url>"
        for p in ("/", "/a/one", "/gone", "/gone2", "/gone3")) + "</urlset>",
}


def serve(routes, soft=False, refuse=None):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            base = f"http://127.0.0.1:{self.server.server_port}"
            body = routes.get(self.path)
            code = 200 if body else 404
            if soft and self.path.startswith("/a/"):
                code, body = 200, body or "<h1>none</h1>"
            if refuse and refuse in self.headers.get("User-Agent", ""):
                code = 403
            data = (body or "missing").replace("{base}", base).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html" if "<html" in (body or "") else "text/plain")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}"


def run(routes, **k):
    s, base = serve(routes, **k)
    try:
        d = audit.Audit(base, timeout=5).run().data()
    finally:
        s.shutdown()
        s.server_close()
    return d, {f["code"] for f in d["findings"]}


class TestAudit(unittest.TestCase):
    def test_good_site_is_clean(self):
        d, codes = run(GOOD)
        self.assertEqual(codes, set())
        self.assertEqual(d["facts"]["pages_checked"], 2)

    def test_bad_site(self):
        _, codes = run(BAD, soft=True, refuse="ClaudeBot")
        for c in ("content-hidden", "schema-invalid", "noindex", "content-thin", "h1-missing", "page-status",
                  "sitemap-lastmod", "robots-blocks-ai", "soft-404", "bot-refused",
                  "entity-missing", "llms-missing", "home-no-questions"):
            self.assertIn(c, codes)

    def test_duplicate_title(self):
        routes = dict(GOOD)
        routes["/a/one"] = GOOD["/a/one"].replace("Title /a/one", "Title /")
        self.assertEqual(run(routes)[1], {"title-duplicate"})

    def test_svg_title_is_not_page_title(self):
        p = audit.Page("<html><head></head><body><svg><title>UZ</title></svg><title>Real</title></body></html>")
        self.assertEqual(p.titles, [(False, "Real")])

    def test_unclosed_p_and_nested_markup(self):
        p = audit.Page("<body><h2>Why <b>us</b>?</h2><p>" + "a " * 20 + "</p></body>")
        self.assertEqual(p.questions(), (1, 1))

    def test_language_claimed_without_url(self):
        routes = dict(GOOD)
        routes["/"] = GOOD["/"].replace('["en"]', '["en","ru"]')
        self.assertEqual(run(routes)[1], {"language-no-url"})

    def test_organization_picks_the_described_entity(self):
        extra = ('<script type="application/ld+json">{"@type":"LocalBusiness","a":"1","b":"1","c":"1","d":"1",'
                 '"e":"1","f":"1","g":"1","h":"1","i":"1","name":"Other"}</script>')
        routes = dict(GOOD)
        routes["/"] = GOOD["/"].replace("<h1>", extra + "<h1>")
        self.assertEqual(run(routes)[1], set())

    def test_origin_judges_urls_as_public_site(self):
        public = {k: v.replace("{base}", "https://shop.test") for k, v in GOOD.items()}
        s, base = serve(public)
        d = audit.Audit("https://shop.test", timeout=5, origin=base).run().data()
        s.shutdown()
        s.server_close()
        self.assertEqual((d["findings"], d["facts"]["pages_checked"]), ([], 2))

    def test_unreachable_is_not_a_finding(self):
        d = audit.Audit("http://127.0.0.1:9", timeout=1).run().data()
        self.assertEqual(d["findings"], [])
        self.assertTrue(d["not_checked"])

    def test_sample_covers_sections(self):
        a = audit.Audit("http://x", max_pages=3)
        got = a.sample(["http://x/"] + [f"http://x/a/{i}" for i in range(9)] + ["http://x/b/1"])
        self.assertEqual(got, ["http://x/", "http://x/a/0", "http://x/b/1"])

    def test_report_escapes_site_text(self):
        self.assertEqual(audit.md("a|b\n<img>"), "a\\|b &lt;img>")

    def test_rejects_other_schemes(self):
        self.assertEqual(audit.fetch("file:///etc/passwd").status, 0)


if __name__ == "__main__":
    unittest.main()
