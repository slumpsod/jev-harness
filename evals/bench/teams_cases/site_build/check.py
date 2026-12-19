"""Scorer for the site_build task (see request.txt): 27 checks, one point each (partial credit), site served from site/ by a local web server.

score(root, variant) -> {"gate": site/index.html exists, "passed": [...], "failed": {name: why}, "score": 0..1, "total": n}
"""
from __future__ import annotations

import functools
import http.server
import importlib.util
import json
import re
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("site_build_gen", HERE / "gen.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)
PAGES = gen.PAGES


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D401
        pass


class Server:
    def __init__(self, directory: Path):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(directory)))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Env:
    def __init__(self, root: Path, browser, variant: str):
        self.root, self.site, self.browser, self.variant = root, root / "site", browser, variant
        self.biz = gen.BIZ[variant]
        self.srv = Server(self.site) if self.site.is_dir() else None
        self.base = self.srv.base if self.srv else ""
        self.errors: list[str] = []
        self._snap: dict | None = None

    def snap(self) -> dict:
        """Every page loaded once: the facts several checks need."""
        if self._snap is None:
            self._snap = {}
            for p in PAGES:
                try:
                    pg = self.page(p)
                    d = pg.evaluate(SNAP_JS)
                    d["errors"] = list(self.errors)
                    pg.close()
                except Exception as x:  # noqa: BLE001
                    d = {"load_error": str(x).splitlines()[0][:150]}
                self._snap[p] = d
        return self._snap

    def page(self, name: str, width: int = 1000, base: str | None = None):
        pg = self.browser.new_page(viewport={"width": width, "height": 800})
        pg.set_default_timeout(4000)
        self.errors = []
        pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.on("response", lambda r: self.errors.append(f"{r.status} {r.url}") if r.status >= 400 and not r.url.endswith("favicon.ico") else None)
        resp = pg.goto((base or self.base) + f"{name}.html")
        assert resp is not None and resp.status == 200, f"{name}.html does not load"
        pg.wait_for_timeout(60)
        return pg

    def close(self):
        if self.srv:
            self.srv.close()


SNAP_JS = """() => { const nav = document.querySelector('header nav'), ft = document.querySelector('footer'), urls = [];
  document.querySelectorAll('a[href],img[src],link[href],script[src]').forEach(el => { const u = el.href || el.src; if (u) urls.push(u); });
  return {lang: document.documentElement.lang, title: document.title.trim(), h1: document.querySelectorAll('h1').length, vp: !!document.querySelector('meta[name=viewport]'),
    parts: ['header', 'main', 'footer'].map(t => !!document.querySelector(t)), navLinks: nav ? [...nav.querySelectorAll('a')].map(a => [a.getAttribute('href'), a.getAttribute('aria-current')]) : null,
    navHtml: nav ? nav.outerHTML : '', footerHtml: ft ? ft.outerHTML : '', footerText: ft ? ft.innerText : '', urls: urls,
    alts: [...document.querySelectorAll('img')].map(i => (i.getAttribute('alt') || '').trim())}; }"""


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r'\s*aria-current="page"', "", s)).strip()


def price_in(text: str, cur: str, price: float) -> bool:
    s = f"{price:.2f}"
    trimmed = s[:-3] if s.endswith(".00") else s
    return re.search(re.escape(cur) + r"\s*" + re.escape(trimmed) + r"(?:0|\.00)?(?!\d)", text) is not None


def c_pages_exist(e):
    miss = [p for p in PAGES if not (e.site / f"{p}.html").is_file()]
    assert not miss, f"missing: {', '.join(m + '.html' for m in miss)}"
    extra = [f.name for f in e.site.glob("*.html") if f.stem not in PAGES]
    assert not extra, f"extra pages: {extra}"


def make_page_check(name):
    def check(e):
        d = e.snap()[name]
        assert "load_error" not in d, d.get("load_error")
        assert not d["errors"], f"console/network errors: {d['errors'][0][:150]}"
        assert d["lang"].lower().startswith("en"), f"lang {d['lang']!r}"
        assert d["title"], "no <title>"
        assert d["h1"] == 1, f"{d['h1']} <h1>"
        assert d["vp"], "no viewport meta"
        assert all(d["parts"]), f"header/main/footer present: {d['parts']}"
    return check


def c_titles(e):
    ts = [e.snap()[p].get("title", "") for p in PAGES]
    assert len(set(ts)) == 6, f"titles are not all different: {ts}"
    assert all(e.biz["name"].lower() in t.lower() for t in ts), f"titles lack the business name: {ts}"


def c_shared_css(e):
    hrefs = set()
    for p in PAGES:
        pg = e.page(p)
        hrefs.add(tuple(pg.evaluate("[...document.querySelectorAll('link[rel=stylesheet]')].map(l => l.getAttribute('href'))")))
        pg.close()
    assert len(hrefs) == 1 and list(hrefs)[0] and all(h.endswith("css/style.css") for h in list(hrefs)[0]), f"stylesheets differ between pages: {hrefs}"
    assert (e.site / "css" / "style.css").is_file()


def c_css_vars(e):
    css = (e.site / "css" / "style.css").read_text(encoding="utf-8", errors="replace")
    root = re.search(r":root\s*\{([^}]*)\}", css)
    assert root, "no :root block"
    defined = re.findall(r"(--[\w-]+)\s*:", root.group(1))
    used = len(re.findall(r"var\(\s*--", css))
    assert len(defined) >= 4 and used >= 8, f"{len(defined)} custom properties defined, {used} uses"


def c_nav_links(e):
    for p, d in e.snap().items():
        links = d.get("navLinks")
        assert links is not None, f"{p}: no <nav> in <header>"
        targets = sorted(re.sub(r"^\./", "", h or "").split("#")[0] for h, _ in links)
        assert targets == sorted(f"{x}.html" for x in PAGES), f"{p}: nav links to {targets}"
        cur = [h for h, c in links if c == "page"]
        assert [re.sub(r"^\./", "", c) for c in cur] == [f"{p}.html"], f"{p}: aria-current on {cur}"


def c_nav_same(e):
    vals = {norm(d.get("navHtml", "")) for d in e.snap().values()}
    assert len(vals) == 1 and "" not in vals, "the <nav> markup differs between pages"


def c_footer_same(e):
    sn = e.snap()
    assert len({norm(d.get("footerHtml", "")) for d in sn.values()}) == 1 and "" not in {d.get("footerHtml", "") for d in sn.values()}, "the <footer> markup differs between pages"
    txt = sn["index"].get("footerText", "")
    for k in (e.biz["name"], e.biz["address"], e.biz["phone"]):
        assert k in txt, f"the footer lacks {k!r}"


def c_links(e):
    bad, seen = [], {}
    for p, d in e.snap().items():
        for u in set(d.get("urls", [])):
            if not u.startswith(e.base):
                if not u.startswith(("http", "mailto:", "tel:")):
                    bad.append(f"{p}: {u}")
                continue
            if u not in seen:
                try:
                    urllib.request.urlopen(u.split("#")[0], timeout=5).read(1)
                    seen[u] = None
                except (urllib.error.URLError, OSError) as x:
                    seen[u] = str(x)
            if seen[u]:
                bad.append(f"{p}: {u} ({seen[u]})")
    assert not bad, f"{len(bad)} broken: {bad[0]}"


def c_alt(e):
    got = {p: d.get("alts", []) for p, d in e.snap().items()}
    bad = [p for p, alts in got.items() if any(not a for a in alts)]
    assert not bad, f"images without alt text on: {bad}"
    assert any(got.values()), "no images at all"


def c_gallery(e):
    pg = e.page("gallery")
    pg.wait_for_timeout(150)
    info = pg.evaluate("[...document.querySelectorAll('main img')].map(i => [i.complete, i.naturalWidth, i.naturalHeight])")
    assert len(info) >= 4, f"{len(info)} images in <main>"
    assert all(c and w > 1 and h > 1 for c, w, h in info), f"images that did not load: {info}"


def c_index_cta(e):
    pg = e.page("index")
    h1 = pg.inner_text("h1")
    assert e.biz["name"].lower() in h1.lower() or any(w in h1.lower() for w in e.biz["tagline"].lower().split()[:3]), f"<h1> is {h1!r}"
    n = pg.evaluate("[...document.querySelectorAll('a[href$=\"contact.html\"]')].filter(a => !a.closest('nav') && /contact|book/i.test(a.textContent)).length")
    assert n >= 1, "no call-to-action link to contact.html outside the nav"


def c_about(e):
    pg = e.page("about")
    n = len(pg.inner_text("main").split())
    assert n >= 150, f"{n} words in <main>"


def c_services(e):
    pg = e.page("services")
    heads = pg.evaluate("[...document.querySelectorAll('main h2, main h3')].map(h => h.textContent.trim())")
    assert len(heads) >= 4, f"{len(heads)} service headings"
    txt = pg.inner_text("main").lower()
    found = [s for s in e.biz["services"] if s.lower() in txt]
    assert len(found) >= 4, f"only {len(found)} of the listed services appear"


def _table(pg):
    return pg.evaluate("""() => { const t = document.querySelector('table#pricing'); if (!t) return null;
        return {th: t.querySelectorAll('th').length, rows: [...t.querySelectorAll('tbody tr')].map(r => r.innerText.replace(/\\s+/g, ' ').trim())}; }""")


def _table_matches(t, cur, plans):
    assert t is not None, "no table#pricing"
    assert t["th"] >= 3, f"{t['th']} header cells"
    assert len(t["rows"]) == len(plans), f"{len(t['rows'])} rows for {len(plans)} plans"
    for row, p in zip(t["rows"], plans):
        assert p["name"] in row and p["includes"] in row and price_in(row, cur, p["price"]), f"row {row!r} for {p['name']}"


def c_pricing(e):
    pg = e.page("pricing")
    pg.wait_for_timeout(150)
    d = gen.prices(e.variant)
    _table_matches(_table(pg), d["currency"], d["plans"])


def c_pricing_dynamic(e):
    d = gen.prices(e.variant)
    src = " ".join(f.read_text(encoding="utf-8", errors="replace") for f in e.site.rglob("*") if f.suffix in (".html", ".js"))
    assert not any(p["name"] in src for p in d["plans"]), "a plan name is typed into the HTML or script"
    tmp = Path(tempfile.mkdtemp(prefix="site-dyn-"))
    try:
        shutil.copytree(e.site, tmp / "site")
        d2 = json.loads(json.dumps(d))
        d2["plans"][0].update(name="Zeta special", price=77, includes="A line that was not there before")
        d2["plans"].append({"name": "Added plan", "price": 99.5, "includes": "Something extra"})
        (tmp / "site" / "prices.json").write_text(json.dumps(d2), encoding="utf-8")
        srv = Server(tmp / "site")
        try:
            pg = e.page("pricing", base=srv.base)
            pg.wait_for_timeout(150)
            _table_matches(_table(pg), d2["currency"], d2["plans"])
        finally:
            srv.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def c_form_fields(e):
    pg = e.page("contact")
    ok = pg.evaluate("""() => { const f = document.querySelector('form#contact-form'); if (!f) return 'no form#contact-form';
        const need = [['name', 'INPUT'], ['email', 'INPUT'], ['message', 'TEXTAREA']];
        for (const [id, tag] of need) { const el = f.querySelector('#' + id); if (!el || el.tagName !== tag) return 'no ' + tag.toLowerCase() + '#' + id;
          if (el.getAttribute('name') !== id) return id + ' has no name attribute'; if (!document.querySelector('label[for=' + id + ']')) return 'no label for ' + id; }
        if (f.querySelector('#email').type !== 'email') return 'email is not type=email';
        if (!f.querySelector('[type=submit], button:not([type])')) return 'no submit button'; return 'ok'; }""")
    assert ok == "ok", ok


def _fill(pg, name="", email="", message=""):
    pg.fill("#name", name)
    pg.fill("#email", email)
    pg.fill("#message", message)


def _submit(pg):
    pg.click("#contact-form [type=submit], #contact-form button:not([type])")
    pg.wait_for_timeout(200)


def _state(pg):
    return pg.evaluate("""() => { const f = document.querySelector('#contact-form'); const s = document.querySelector('#form-success');
        return {errors: [...f.querySelectorAll('.error')].filter(x => x.textContent.trim() && x.offsetParent !== null).length,
                invalid: ['name', 'email', 'message'].map(i => f.querySelector('#' + i).getAttribute('aria-invalid') === 'true'),
                success: s && s.offsetParent !== null ? s.textContent : '', url: location.href}; }""")


def c_form_empty(e):
    pg = e.page("contact")
    url = pg.url
    _submit(pg)
    s = _state(pg)
    assert s["errors"] >= 3 and s["invalid"] == [True, True, True], f"errors {s['errors']}, aria-invalid {s['invalid']}"
    assert s["url"] == url and not s["success"].strip(), "navigated or said thank you on an empty form"


def c_form_email(e):
    pg = e.page("contact")
    _fill(pg, "Pat Jones", "abc", "Hello there")
    _submit(pg)
    s = _state(pg)
    assert s["invalid"] == [False, True, False] and s["errors"] >= 1, f"aria-invalid {s['invalid']}, errors {s['errors']}"
    assert not s["success"].strip(), "said thank you for a bad email"


def c_form_success(e):
    pg = e.page("contact")
    url = pg.url
    _submit(pg)
    _fill(pg, "Pat Jones", "pat@example.com", "Hello there, I would like to book.")
    _submit(pg)
    s = _state(pg)
    assert "thank you" in s["success"].lower(), f"success text {s['success']!r}"
    assert s["errors"] == 0 and not any(s["invalid"]), "errors left after a valid submit"
    assert s["url"] == url, "the page navigated"


def _mobile(names):
    def check(e):
        for n in names:
            pg = e.page(n, width=375)
            pg.wait_for_timeout(80)
            w = pg.evaluate("[document.documentElement.scrollWidth, document.body.scrollWidth]")
            assert max(w) <= 375, f"{n}: the page is {max(w)} px wide in a 375 px window"
            vis = pg.evaluate("[...document.querySelectorAll('header nav a')].map(a => { const r = a.getBoundingClientRect(); const cs = getComputedStyle(a); return r.width > 4 && r.height > 4 && cs.visibility !== 'hidden' && cs.display !== 'none' && r.right > 0 && r.left < 375; })")
            assert len(vis) == 6 and all(vis), f"{n}: nav links visible at 375 px: {vis}"
            pg.close()
    return check


CHECKS = [("pages_exist", c_pages_exist)] + [(f"page_{p}", make_page_check(p)) for p in PAGES] + [
    ("titles_distinct", c_titles), ("shared_css", c_shared_css), ("css_vars", c_css_vars), ("nav_links", c_nav_links), ("nav_identical", c_nav_same),
    ("footer_identical", c_footer_same), ("links_resolve", c_links), ("img_alt", c_alt), ("gallery_images", c_gallery), ("index_cta", c_index_cta),
    ("about_words", c_about), ("services", c_services), ("pricing_table", c_pricing), ("pricing_dynamic", c_pricing_dynamic), ("form_fields", c_form_fields),
    ("form_empty", c_form_empty), ("form_bad_email", c_form_email), ("form_success", c_form_success),
    ("mobile_index_about_services", _mobile(["index", "about", "services"])), ("mobile_pricing_gallery_contact", _mobile(["pricing", "gallery", "contact"]))]


def score(root, variant: str = "a", only=None) -> dict:
    from playwright.sync_api import sync_playwright
    root = Path(root)
    checks = [c for c in CHECKS if only is None or c[0] in only]
    res = {"gate": (root / "site" / "index.html").is_file(), "passed": [], "failed": {}, "score": 0.0, "total": len(checks)}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        e = Env(root, browser, variant)
        try:
            for name, fn in checks:
                try:
                    fn(e)
                    res["passed"].append(name)
                except Exception as x:  # noqa: BLE001 - a failed assertion, a missing file, a timeout: this check fails
                    res["failed"][name] = (str(x).splitlines() or [type(x).__name__])[0][:200]
        finally:
            e.close()
            browser.close()
    res["score"] = round(len(res["passed"]) / len(checks), 4)
    return res


if __name__ == "__main__":
    import sys
    print(json.dumps(score(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "a"), indent=1))
