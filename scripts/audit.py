#!/usr/bin/env python3
"""rank-and-cite: SEO / GEO / AEO audit of raw server HTML. Python 3.9+, stdlib only.

  python3 audit.py https://example.com                     one site, Markdown
  python3 audit.py https://a.com https://b.com             side-by-side comparison
  python3 audit.py https://example.com --json out.json     also save machine-readable data
  python3 audit.py https://example.com --fail-on high      exit 1 on findings (for CI)
  python3 audit.py https://example.com --origin http://localhost:3000
                                                           test a local build as if it were live

It reads what a crawler gets BEFORE JavaScript runs. A page that could not be
fetched is reported as "not checked", never as a defect.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

UA = "Mozilla/5.0 (compatible; rank-and-cite/1.0)"
AI_BOTS = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot",
           "PerplexityBot", "Google-Extended", "Bingbot", "YandexBot"]
VOID = set("area base br col embed hr img input link meta source track wbr".split())
CHROME = {"nav", "footer"}
ORG_TYPES = {"Organization", "EducationalOrganization", "LocalBusiness", "ProfessionalService",
             "Corporation", "OnlineBusiness", "Store", "NGO"}
MAX_BYTES = 8_000_000
QUESTION = re.compile(r"[?？؟]\s*$")
SEVERITY = {"high": 0, "medium": 1, "low": 2}


class Response:
    def __init__(self, url, status=0, headers=None, text="", error=""):
        self.url, self.status, self.text, self.error = url, status, text, error
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    @property
    def ok(self):
        return self.status == 200


def fetch(url, ua=UA, timeout=20, retries=2):
    """Return a Response. status 0 means the network failed, which is not a site defect."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        return Response(url, error="unsupported scheme")
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip"})
    error = ""
    for attempt in range(retries + 1):
        try:
            try:
                raw = urllib.request.urlopen(req, timeout=timeout)
            except urllib.error.HTTPError as e:
                raw = e
            with raw:
                body = raw.read(MAX_BYTES)
                if raw.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                charset = raw.headers.get_content_charset() or "utf-8"
                try:
                    text = body.decode(charset, "replace")
                except LookupError:
                    text = body.decode("utf-8", "replace")
                return Response(raw.geturl() or url, raw.status, dict(raw.headers), text)
        except Exception as e:  # DNS, TLS, timeout, reset, truncated gzip
            error = f"{type(e).__name__}: {e}"
            if attempt < retries:
                time.sleep(1 + attempt)
    return Response(url, error=error)


class Page(HTMLParser):
    """Collects the signals a non-rendering crawler can see."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.stack = []            # (tag, is_hidden)
        self.lang = ""
        self.titles = []           # (in_head, text)
        self.meta = {}
        self.meta_in_head = {}
        self.canonical = ""
        self.hreflang = {}
        self.links = []
        self.images = self.images_no_alt = 0
        self.ld_raw = []
        self.blocks = []           # (tag, text) for headings, summary, p, li
        self.words = self.hidden_words = 0
        self._cap = None           # (tag, depth, buffer)
        self._ld = False
        self.feed(html)
        self.close()
        self.ld, self.ld_errors = [], []
        for raw in self.ld_raw:
            try:
                self.ld.append(json.loads(raw))
            except ValueError as e:
                self.ld_errors.append(str(e))

    def inside(self, *tags):
        return any(t in tags for t, _ in self.stack)

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key and key not in self.meta:
                self.meta[key] = a.get("content", "")
                self.meta_in_head[key] = not self.inside("body")
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            if "canonical" in rel and not self.canonical:
                self.canonical = a.get("href", "")
            if "alternate" in rel and a.get("hreflang"):
                self.hreflang[a["hreflang"].lower()] = a.get("href", "")
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "img":
            self.images += 1
            self.images_no_alt += "alt" not in a
        if tag in VOID:
            return
        self._ld = tag == "script" and a.get("type", "").lower() == "application/ld+json"
        if self._ld:
            self.ld_raw.append("")
        self.stack.append((tag, "hidden" in a and a["hidden"] != "until-found"))
        if self._cap is None and (tag in ("h1", "h2", "h3", "h4", "summary", "p", "li")
                                  or (tag == "title" and not self.inside("svg"))):
            self._cap = (tag, len(self.stack), [])

    def handle_endtag(self, tag):
        if tag in VOID or not self.inside(tag):
            return
        while self.stack:
            if self._cap and len(self.stack) == self._cap[1]:
                name, _, buf = self._cap
                text = " ".join("".join(buf).split())
                if name == "title":
                    self.titles.append((not self.inside("body"), text))
                elif text and not self.inside(*CHROME):
                    self.blocks.append((name, text))
                self._cap = None
            if self.stack.pop()[0] == tag:
                break
        self._ld = False

    def handle_data(self, data):
        if self._ld:
            self.ld_raw[-1] += data
            return
        if self.inside("script", "style", "template", "noscript", "svg"):
            return
        if self._cap:
            self._cap[2].append(data)
        if self.inside("body") and not self.inside(*CHROME):
            n = len(data.split())
            if any(h for _, h in self.stack):
                self.hidden_words += n
            else:
                self.words += n

    def headings(self, tag):
        return [t for n, t in self.blocks if n == tag]

    def schema_nodes(self):
        out, todo = [], list(self.ld)
        while todo:
            x = todo.pop()
            if isinstance(x, dict):
                out.append(x)
                todo.extend(x.values())
            elif isinstance(x, list):
                todo.extend(x)
        return out

    def schema_types(self):
        return {t for n in self.schema_nodes() for t in types_of(n)}

    def questions(self):
        """(questions, how many are followed directly by a 15-90 word paragraph)."""
        total = answered = 0
        for i, (tag, text) in enumerate(self.blocks):
            if tag in ("h2", "h3", "h4", "summary") and QUESTION.search(text):
                total += 1
                nxt = self.blocks[i + 1] if i + 1 < len(self.blocks) else ("", "")
                answered += nxt[0] == "p" and 15 <= len(nxt[1].split()) <= 90
        return total, answered


def types_of(node):
    t = node.get("@type")
    return [x for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]


def norm(url):
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc.lower()}{p.path.rstrip('/')}" + (f"?{p.query}" if p.query else "")


def parse_sitemap(text):
    """Return (kind, [(loc, lastmod)]). Declarations with entities are refused."""
    if "<!ENTITY" in text:
        return "invalid", []
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        return "invalid", []
    items = []
    for node in root:
        row = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in node}
        if row.get("loc"):
            items.append((row["loc"], row.get("lastmod", "")))
    return root.tag.rsplit("}", 1)[-1], items


class Audit:
    def __init__(self, url, max_pages=60, workers=4, timeout=20, origin=None):
        self.origin = origin.rstrip("/") if origin else None
        if "://" not in url:
            url = "https://" + url
        self.max_pages, self.workers, self.timeout = max_pages, workers, timeout
        self.start = url
        self.findings, self.not_checked, self.facts = [], [], {}
        self.pages = {}

    def get(self, url, **k):
        if not self.origin:
            return fetch(url, timeout=self.timeout, **k)
        p, start = urllib.parse.urlsplit(url), urllib.parse.urlsplit(self.start)
        if p.netloc.lower() != start.netloc.lower():
            return Response(url, error="outside --origin")
        r = fetch(self.origin + (p.path or "/") + (f"?{p.query}" if p.query else ""), timeout=self.timeout, **k)
        if r.url.startswith(self.origin):
            r.url = f"{start.scheme}://{start.netloc}" + r.url[len(self.origin):]
        else:
            r.url = url
        return r

    def add(self, sev, area, code, message, urls=()):
        self.findings.append({"severity": sev, "area": area, "code": code,
                              "message": message, "urls": list(urls)})

    def same_site(self, url):
        return urllib.parse.urlsplit(url).netloc.lower() == self.host

    def run(self):
        home = self.get(self.start)
        if not home.status:
            self.not_checked.append(f"{self.start}: {home.error}")
            return self
        parts = urllib.parse.urlsplit(home.url)
        self.base, self.host = f"{parts.scheme}://{parts.netloc}", parts.netloc.lower()
        if not home.ok:
            self.add("high", "SEO", "home-status", f"Homepage returns HTTP {home.status}", [home.url])
            return self
        self.home = home
        self.site_files()
        self.crawl()
        self.check_pages()
        self.check_entity()
        self.check_missing_pages()
        self.check_bots()
        self.findings.sort(key=lambda f: (SEVERITY[f["severity"]], f["area"], f["code"]))
        return self

    def site_files(self):
        robots = self.get(self.base + "/robots.txt")
        maps = []
        if robots.ok and "<html" not in robots.text[:500].lower():
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(robots.text.splitlines())
            blocked = [b for b in AI_BOTS if not rp.can_fetch(b, self.base + "/")]
            self.facts["ai_bots_blocked"] = blocked
            if not rp.can_fetch("Googlebot", self.base + "/"):
                self.add("high", "SEO", "robots-blocks-google", "robots.txt blocks Googlebot from the homepage")
            if blocked:
                self.add("medium", "GEO", "robots-blocks-ai",
                         "robots.txt blocks: " + ", ".join(blocked) + ". Confirm this is intended")
            maps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots.text)
        elif robots.status:
            self.add("low", "SEO", "robots-missing", "No valid robots.txt")
        else:
            self.not_checked.append("robots.txt: " + robots.error)

        entries, queue, seen, unreachable = [], maps or [self.base + "/sitemap.xml"], set(), False
        while queue and len(seen) < 20:
            u = queue.pop(0)
            if u in seen:
                continue
            seen.add(u)
            r = self.get(u)
            if not r.status:
                unreachable = True
                self.not_checked.append(f"{u}: {r.error}")
                continue
            kind, items = parse_sitemap(r.text) if r.ok else ("invalid", [])
            if kind == "sitemapindex":
                queue += [loc for loc, _ in items]
            else:
                entries += items
        self.sitemap = entries
        self.facts["sitemap_urls"] = len(entries)
        if not entries and not unreachable:
            self.add("high", "SEO", "sitemap-missing", "No readable sitemap with URLs")
        foreign = [u for u, _ in entries if not self.same_site(u)]
        if foreign:
            self.add("medium", "SEO", "sitemap-host",
                     f"{len(foreign)} sitemap URLs use a different host than {self.host}", foreign)
        # Many URLs sharing one timestamp to the second is a build time, not an edit date.
        stamps = collections.Counter(m for _, m in entries if "T" in m and "T00:00:00" not in m)
        if stamps:
            stamp, n = stamps.most_common(1)[0]
            if n >= 5:  # home, catalogue and the newest item may honestly match
                self.add("low", "SEO", "sitemap-lastmod",
                         f"{n} URLs share lastmod {stamp}: looks like build time, not an edit date")
        for name in ("llms.txt", "llms-full.txt"):
            r = self.get(f"{self.base}/{name}")
            present = r.ok and "<html" not in r.text[:500].lower()
            self.facts[name] = present if r.status else None
        if self.facts["llms.txt"] is False:
            self.add("low", "GEO", "llms-missing", "No llms.txt (optional: no major engine requires it)")

    def crawl(self):
        """Homepage plus the sitemap; follows internal links only when the sitemap is short."""
        todo = {norm(self.home.url): self.home.url}
        for u, _ in self.sitemap:
            if self.same_site(u):
                todo.setdefault(norm(u), u)
        if len(todo) < 5:
            for href in Page(self.home.text).links:
                u = urllib.parse.urljoin(self.home.url, href).split("#")[0]
                if (u.startswith(("http://", "https://")) and self.same_site(u)
                        and not re.search(r"\.(?!html?$)\w{2,5}$", urllib.parse.urlsplit(u).path)):
                    todo.setdefault(norm(u), u)
        urls = self.sample(list(todo.values()))
        self.facts["urls_found"] = len(todo)
        with ThreadPoolExecutor(self.workers) as ex:
            responses = list(ex.map(self.get, urls[1:]))
        for url, r in [(urls[0], self.home)] + list(zip(urls[1:], responses)):
            if not r.status:
                self.not_checked.append(f"{url}: {r.error}")
            elif not r.ok:
                self.add("high", "SEO", "page-status", f"Listed page returns HTTP {r.status}", [url])
            elif "html" in r.headers.get("content-type", "html"):
                if norm(r.url) != norm(url):
                    self.add("medium", "SEO", "sitemap-redirect", "Listed URL redirects", [url])
                self.pages[url] = (r, Page(r.text))
        self.facts["pages_checked"] = len(self.pages)

    def sample(self, urls):
        """Above the limit take pages from every section, not only the first one."""
        if len(urls) <= self.max_pages:
            return urls
        groups = collections.OrderedDict()
        for u in urls[1:]:
            groups.setdefault(urllib.parse.urlsplit(u).path.strip("/").split("/")[0], []).append(u)
        out = urls[:1]
        while len(out) < self.max_pages:
            for g in groups.values():
                if g and len(out) < self.max_pages:
                    out.append(g.pop(0))
        return out

    def check_pages(self):
        hit = collections.defaultdict(list)
        titles, descs = collections.defaultdict(list), collections.defaultdict(list)
        types, langs = collections.Counter(), collections.Counter()
        q_total = q_answered = words = 0
        noindexed = set()
        for url, (r, p) in self.pages.items():
            robots = (p.meta.get("robots", "") + "," + r.headers.get("x-robots-tag", "")).lower()
            if "noindex" in robots or "none" in [x.strip() for x in robots.split(",")]:
                hit["noindex"].append(url)
                noindexed.add(url)
            in_head = [t for head, t in p.titles if head and t]
            late = [t for head, t in p.titles if not head and t]
            title = (in_head or late or [""])[0]
            if not title:
                hit["title-missing"].append(url)
            elif not in_head:
                hit["title-late"].append(url)
            if len(title) > 70:
                hit["title-long"].append(url)
            desc = p.meta.get("description", "").strip()
            if not desc:
                hit["description-missing"].append(url)
            elif len(desc) > 170:
                hit["description-long"].append(url)
            if title:
                titles[title].append(url)
            if desc:
                descs[desc].append(url)
            h1 = p.headings("h1")
            if not h1:
                hit["h1-missing"].append(url)
            elif len(h1) > 1:
                hit["h1-many"].append(url)
            if not p.canonical:
                hit["canonical-missing"].append(url)
            elif norm(urllib.parse.urljoin(r.url, p.canonical)) != norm(r.url):
                hit["canonical-other"].append(url)
            if not p.lang:
                hit["lang-missing"].append(url)
            if p.images_no_alt:
                hit["alt-missing"].append(url)
            if p.ld_errors:
                hit["schema-invalid"].append(url)
            if not p.meta.get("og:image"):
                hit["og-image-missing"].append(url)
            total = p.words + p.hidden_words
            if p.hidden_words >= 50 and p.hidden_words > total * 0.4:
                hit["content-hidden"].append(url)
            elif total < 60:
                hit["content-thin"].append(url)
            types.update(p.schema_types())
            langs[(p.lang or "?").split("-")[0].lower()] += 1
            q, a = p.questions()
            q_total, q_answered, words = q_total + q, q_answered + a, words + total

        rules = [
            ("noindex", "high", "SEO", "Page listed for indexing has noindex"),
            ("title-missing", "high", "SEO", "No <title>"),
            ("content-hidden", "high", "GEO", "Main text arrives inside a hidden element (streamed SSR): "
                                              "crawlers without JavaScript see a skeleton"),
            ("title-late", "medium", "GEO", "<title> is streamed into <body>, not <head>"),
            ("content-thin", "medium", "GEO", "Under 60 words in the HTML: client-only rendering or thin page"),
            ("schema-invalid", "high", "SEO", "JSON-LD does not parse"),
            ("h1-missing", "medium", "SEO", "No H1 in the HTML"),
            ("canonical-missing", "medium", "SEO", "No canonical"),
            ("canonical-other", "medium", "SEO", "Canonical points to another URL"),
            ("description-missing", "medium", "SEO", "No meta description"),
            ("lang-missing", "medium", "SEO", "No lang on <html>"),
            ("h1-many", "low", "SEO", "More than one H1"),
            ("title-long", "low", "SEO", "Title over 70 characters, likely cut in results"),
            ("description-long", "low", "SEO", "Description over 170 characters"),
            ("alt-missing", "low", "SEO", "Images without an alt attribute"),
            ("og-image-missing", "low", "SEO", "No og:image"),
        ]
        for code, sev, area, msg in rules:
            if hit[code]:
                self.add(sev, area, code, f"{msg} ({len(hit[code])} of {len(self.pages)} pages)", hit[code])
        for name, table in (("title", titles), ("description", descs)):
            dup = [u for us in table.values() if len(us) > 1 for u in us if u not in noindexed]
            if len(dup) > 1:
                self.add("medium", "SEO", f"{name}-duplicate", f"{len(dup)} pages share a {name}", dup)
        self.check_hreflang()
        self.facts.update(languages=dict(langs), schema_types=sorted(types), words_total=words,
                          questions=q_total, questions_answered=q_answered,
                          faq_pages=sum("FAQPage" in p.schema_types() for _, p in self.pages.values()),
                          title_home=next((t for h, t in Page(self.home.text).titles if t), ""),
                          h1_home=(Page(self.home.text).headings("h1") or [""])[0])
        if not q_total:
            self.add("medium", "AEO", "questions-none", "No question headings on any checked page")
        elif q_answered < q_total / 2:
            self.add("low", "AEO", "answers-weak",
                     f"Only {q_answered} of {q_total} questions are followed directly by a 15-90 word answer")
        if not Page(self.home.text).questions()[0]:
            self.add("medium", "AEO", "home-no-questions", "Homepage answers no explicit question", [self.home.url])

    def check_hreflang(self):
        by_url = {norm(r.url): p for r, p in self.pages.values()}
        codes, broken = set(), []
        for r, p in self.pages.values():
            for code, href in p.hreflang.items():
                if code != "x-default":
                    codes.add(code)
                other = by_url.get(norm(urllib.parse.urljoin(r.url, href)))
                if other and other.hreflang and norm(r.url) not in {
                        norm(urllib.parse.urljoin(r.url, h)) for h in other.hreflang.values()}:
                    broken.append(r.url)
        self.facts["hreflang"] = sorted(codes)
        if broken:
            self.add("medium", "SEO", "hreflang-return", "hreflang target does not link back", sorted(set(broken)))
        claimed = set()
        for n in Page(self.home.text).schema_nodes():
            if "WebSite" in types_of(n):  # knowsLanguage on a company is about people, not pages
                v = n.get("inLanguage") or []
                claimed |= {str(x).split("-")[0].lower() for x in (v if isinstance(v, list) else [v])}
        served = {c.split("-")[0] for c in codes} | {
            (p.lang or "").split("-")[0].lower() for _, p in self.pages.values()}
        missing = sorted(claimed - served - {""})
        if missing:
            self.add("medium", "SEO", "language-no-url",
                     "Schema claims languages with no crawlable URL: " + ", ".join(missing))

    def check_entity(self):
        fields = ["name", "url", "logo", "description", "address", "telephone", "founder", "sameAs"]
        orgs = {}  # nodes with the same @id describe one entity, so merge them
        for i, n in enumerate(Page(self.home.text).schema_nodes()):
            if set(types_of(n)) & ORG_TYPES:
                orgs.setdefault(n.get("@id") or i, {}).update({k: v for k, v in n.items() if v})
        full = max(orgs.values(), key=lambda n: sum(f in n for f in fields), default=None)
        have = [f for f in fields if full and full.get(f)]
        self.facts["organization_fields"] = have
        if not full:
            self.add("medium", "GEO", "entity-missing", "Homepage has no Organization schema")
            return
        lack = [f for f in fields if f not in have]
        same = full.get("sameAs") or []
        self.facts["organization_sameAs"] = len(same) if isinstance(same, list) else 1
        if lack:
            self.add("low", "GEO", "entity-incomplete", "Organization schema lacks: " + ", ".join(lack))

    def check_missing_pages(self):
        """A made-up URL must return 404/410, in the root and inside every section."""
        roots = {""}
        for u in self.pages:
            path = urllib.parse.urlsplit(u).path.strip("/")
            if "/" in path:
                roots.add(path.rsplit("/", 1)[0])
        soft = []
        for root in sorted(roots)[:12]:
            u = f"{self.base}/{root + '/' if root else ''}rank-and-cite-missing-page"
            r = self.get(u)
            if r.ok:
                soft.append(u)
            elif not r.status:
                self.not_checked.append(f"{u}: {r.error}")
        self.facts["soft_404"] = len(soft)
        if soft:
            self.add("medium", "SEO", "soft-404", "Made-up URLs return HTTP 200 instead of 404", soft)

    def check_bots(self):
        """Do firewalls answer AI crawlers differently? User-agent only: IP rules are not covered."""
        refused = []
        for bot in ("GPTBot/1.2", "ClaudeBot/1.0", "PerplexityBot/1.0"):
            r = self.get(self.home.url, ua=f"Mozilla/5.0 (compatible; {bot})")
            if r.status and not r.ok:
                refused.append(f"{bot.split('/')[0]} HTTP {r.status}")
        if refused:
            self.add("high", "GEO", "bot-refused", "Server refuses AI crawlers: " + ", ".join(refused))

    def data(self):
        return {"site": getattr(self, "base", self.start), "facts": self.facts,
                "findings": self.findings, "not_checked": self.not_checked}


def md(text):
    """Site text is untrusted: keep it on one line and out of table/HTML syntax."""
    return " ".join(str(text).split()).replace("|", "\\|").replace("<", "&lt;").replace("`", "'")


def report(d, show=5):
    f = d["facts"]
    out = [f"# {d['site']}", "",
           f"Checked {f.get('pages_checked', 0)} of {f.get('urls_found', 0)} known URLs.", ""]
    if not d["findings"]:
        out += ["No findings." if f.get("pages_checked") else "Nothing could be checked.", ""]
    for sev in SEVERITY:
        rows = [x for x in d["findings"] if x["severity"] == sev]
        if rows:
            out += [f"## {sev.capitalize()} ({len(rows)})", ""]
            for x in rows:
                out.append(f"- **{x['area']} · {x['code']}**: {md(x['message'])}")
                out += [f"  - {md(u)}" for u in x["urls"][:show]]
                if len(x["urls"]) > show:
                    out.append(f"  - and {len(x['urls']) - show} more")
            out.append("")
    if d["not_checked"]:
        out += ["## Not checked (network)", ""] + [f"- {md(x)}" for x in d["not_checked"]] + [""]
    return "\n".join(out)


def compare(datas):
    def show(v):
        if v is None:
            return "not checked"
        if isinstance(v, bool):
            return "yes" if v else "no"
        if isinstance(v, dict):
            return ", ".join(f"{k}: {n}" for k, n in v.items())
        if isinstance(v, list):
            return ", ".join(map(str, v)) or "none"
        return str(v)
    rows = [("Pages checked", "pages_checked"), ("Sitemap URLs", "sitemap_urls"),
            ("Page languages", "languages"), ("hreflang", "hreflang"), ("Homepage H1", "h1_home"),
            ("Words in HTML", "words_total"), ("Question headings", "questions"),
            ("Answered directly", "questions_answered"), ("Pages with FAQPage", "faq_pages"),
            ("Organization fields", "organization_fields"), ("sameAs links", "organization_sameAs"),
            ("AI bots blocked", "ai_bots_blocked"), ("llms.txt", "llms.txt"),
            ("llms-full.txt", "llms-full.txt"), ("Sections with soft 404", "soft_404")]
    out = ["# Comparison", "", "| Signal | " + " | ".join(md(d["site"]) for d in datas) + " |",
           "|---|" + "---|" * len(datas)]
    for label, key in rows:
        out.append(f"| {label} | " + " | ".join(md(show(d["facts"].get(key))) for d in datas) + " |")
    codes = sorted({(SEVERITY[x["severity"]], x["severity"], x["code"]) for d in datas for x in d["findings"]})
    out += ["", "| Finding | " + " | ".join(md(d["site"]) for d in datas) + " |", "|---|" + "---|" * len(datas)]
    for _, sev, code in codes:
        cells = []
        for d in datas:
            m = [x for x in d["findings"] if x["code"] == code and x["severity"] == sev]
            cells.append(f"found ({sum(len(x['urls']) for x in m)} URLs)" if m and m[0]["urls"]
                         else "found" if m else "-")
        out.append(f"| {sev}: {code} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="SEO / GEO / AEO audit of raw server HTML")
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--max-pages", type=int, default=60)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=20)
    ap.add_argument("--origin", help="fetch from this server but judge URLs as the public site")
    ap.add_argument("--json", metavar="FILE")
    ap.add_argument("--fail-on", choices=list(SEVERITY))
    a = ap.parse_args(argv)
    if a.max_pages < 1 or a.workers < 1:
        ap.error("--max-pages and --workers must be at least 1")
    if a.origin and len(a.urls) > 1:
        ap.error("--origin works with one site")
    with ThreadPoolExecutor(len(a.urls)) as ex:
        datas = list(ex.map(lambda u: Audit(u, a.max_pages, a.workers, a.timeout, a.origin).run().data(), a.urls))
    if len(datas) > 1:
        print(compare(datas))
    print("\n".join(report(d) for d in datas))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(datas, fh, ensure_ascii=False, indent=2)
    if any(not d["facts"].get("pages_checked") and not d["findings"] for d in datas):
        return 2
    if a.fail_on and any(SEVERITY[x["severity"]] <= SEVERITY[a.fail_on] for d in datas for x in d["findings"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
