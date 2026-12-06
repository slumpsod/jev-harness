"""The final gate's page server (jevh/page_server.py): what a URL path means on disk, and the served page check."""
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from jevh.page_server import PageServer, Resolver, bases_for


def tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_a_path_is_found_next_to_the_page_then_above_it_then_in_a_library_then_under_a_prefix(tmp_path):
    tree(tmp_path, {"proj/workspace/films/a/film.html": "x", "proj/workspace/films/a/assets/site.jpg": "j",
                    "proj/library/motion/core/motion.js": "m", "proj/library/schemes.json": "{}",
                    "proj/css/site.css": "c", "proj/workspace/films/a/app.js": "a"})
    page = tmp_path / "proj/workspace/films/a/film.html"
    r = Resolver(page, tmp_path / "proj")
    assert r.resolve("/app.js") == (page.parent / "app.js").resolve()
    assert r.resolve("/css/site.css") == (tmp_path / "proj/css/site.css").resolve()          # a root above the page
    assert r.resolve("/motion/core/motion.js") == (tmp_path / "proj/library/motion/core/motion.js").resolve()
    assert r.resolve("/schemes.json") == (tmp_path / "proj/library/schemes.json").resolve()   # where /motion/ was
    assert r.resolve("/film/assets/site.jpg?x=1") == (page.parent / "assets/site.jpg").resolve()
    assert r.assumed == {"/motion/": "library", "/film/": "the page's folder"}
    assert r.resolve("/nope.css") is None and r.missing == ["/nope.css"]


def test_nothing_outside_the_project_or_above_home_is_served(tmp_path):
    tree(tmp_path, {"proj/site/index.html": "x", "secret.txt": "s"})
    r = Resolver(tmp_path / "proj/site/index.html", tmp_path / "proj")
    assert tmp_path.resolve() not in r.bases
    assert r.resolve("/secret.txt") is None and r.resolve("/../../secret.txt") is None
    assert Path.home().resolve() not in bases_for(Path.home() / "a" / "page.html", None)


def test_without_a_project_two_folders_above_are_looked_in(tmp_path):
    page = tmp_path / "a/b/c/d/page.html"
    assert bases_for(page, None) == [(tmp_path / "a/b/c/d").resolve(), (tmp_path / "a/b/c").resolve(),
                                     (tmp_path / "a/b").resolve()]


def test_the_server_serves_modules_as_javascript_and_404s_the_rest(tmp_path):
    tree(tmp_path, {"index.html": "<h1>x</h1>", "app.js": "export const a = 1;"})
    with PageServer(tmp_path / "index.html", tmp_path) as s:
        base = s.url.rsplit("/", 1)[0]
        with urllib.request.urlopen(base + "/app.js") as r:
            assert r.headers["Content-Type"].startswith("text/javascript")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/missing.js")
        assert e.value.code == 404
        with urllib.request.urlopen(base + "/") as r:     # a folder means its index.html
            assert r.read() == b"<h1>x</h1>"
        assert s.resolver.missing == ["/missing.js"]


def test_a_page_that_works_only_when_served_passes_and_a_missing_module_is_named(tmp_path):
    pytest.importorskip("playwright.sync_api")
    from jevh.verify import Verifier

    class Cfg:
        raw: dict = {}
    tree(tmp_path, {"ok/index.html": "<main id=app></main><script type=module src='./app.js'></script>",
                    "ok/app.js": "import { m } from './lib.js'; app.innerHTML = '<h1>' + m + '</h1>';",
                    "ok/lib.js": "export const m = 'Flat white, filter of the day, cardamom bun';",
                    "bad/index.html": "<main id=app></main><script type=module src='./app.js'></script>",
                    "bad/app.js": "import { m } from './nope.js'; app.textContent = m;"})
    v = Verifier(None, Cfg())
    probs, note = v._render(tmp_path / "ok/index.html", str(tmp_path))
    if note.startswith("skipped"):
        pytest.skip("no chromium here")
    assert probs == [] and note == "pass"
    probs, _ = v._render(tmp_path / "bad/index.html", str(tmp_path))
    assert any("asks for files that aren't there: /nope.js" in p for p in probs)
    v.settings = {"serve_pages": False}          # the old way: from disk, the working page is "broken"
    probs, _ = v._render(tmp_path / "ok/index.html", str(tmp_path))
    assert any("throws errors" in p for p in probs)


def test_a_copy_in_the_artifact_store_is_looked_at_from_where_it_was_made(tmp_path):
    tree(tmp_path, {"proj/site/index.html": "<script src='app.js'></script>", "proj/site/app.js": "a",
                    "proj/library/kit/ui.js": "k", "store/index.html": "copy"})
    (tmp_path / "store/.origins").mkdir()
    (tmp_path / "store/.origins/index.html").write_text(str(tmp_path / "proj/site/index.html"), encoding="utf-8")
    r = Resolver(tmp_path / "store/index.html", tmp_path / "proj")
    assert r.resolve("/index.html") == (tmp_path / "store/index.html").resolve()     # the copy is the page
    assert r.resolve("/app.js") == (tmp_path / "proj/site/app.js").resolve()          # its neighbours are the original's
    assert r.resolve("/kit/ui.js") == (tmp_path / "proj/library/kit/ui.js").resolve()
