"""The Artifacts panel's previews (jevh/web/preview.py): each kind of file, and above all the preview link, which must work with
no cookie from a phone and must not open anything else. evals/bench/artifact_preview.py checks them in a real browser."""
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jevh.repl import server as repl
from jevh.web import preview
from jevh.web.server import create_app

from test_web import BASE, TOKEN, make_client

PHONE = "phone.tailnet.test"


def write_file(folder: Path, name: str, data: bytes = b"data") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    return folder / name


@pytest.mark.parametrize("name,data,kind", [
    ("a.PNG", b"x", "image"), ("a.mov", b"x", "video"), ("a.m4a", b"x", "audio"), ("a.pdf", b"x", "document"),
    ("a.docx", b"x", "document"), ("a.tiff", b"x", "document"), ("a.html", b"x", "html"), ("a.md", b"x", "markdown"),
    ("a.csv", b"x", "table"), ("a.bat", b"@echo off\n", "text"), ("NOTES", "plain words é\n".encode(), "text"),
    ("a.bin", bytes(range(256)), "other"), ("fake.zip", b"not really a zip", "text"),
])
def test_each_file_gets_the_kind_a_person_would_expect(tmp_path, name, data, kind):
    assert preview.kind_of(write_file(tmp_path, name, data)) == kind


def test_a_zip_is_listed_without_unpacking_it(tmp_path):
    p = tmp_path / "b.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("public/index.html", "yy")
        z.writestr("server.js", "x")
    assert preview.kind_of(p) == "archive"
    assert preview.listing(p) == {"total": 2, "entries": [{"name": "public/index.html", "bytes": 2}, {"name": "server.js", "bytes": 1}]}


def test_bytes_are_never_sent_as_text(tmp_path):
    assert preview.media_type(write_file(tmp_path, "m.bin", bytes(range(256)))) == "application/octet-stream"
    assert preview.media_type(write_file(tmp_path, "NOTES", b"words\n")).startswith("text/plain")


def test_a_pdf_is_counted_and_drawn_page_by_page(tmp_path):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    for _ in range(3):
        doc.new_page()
    doc.save(tmp_path / "r.pdf")
    assert preview.pages(tmp_path / "r.pdf") == 3
    assert preview.page_png(tmp_path / "r.pdf", 2, 600).startswith(b"\x89PNG")
    assert preview.page_png(tmp_path / "r.pdf", 99, 10 ** 6).startswith(b"\x89PNG")    # (asked too far or too big: clamped)


def test_a_stored_page_remembers_where_it_was_made(tmp_path, monkeypatch):
    monkeypatch.setattr(repl, "ARTIFACTS", (tmp_path / "artifacts").resolve())
    page = write_file(tmp_path / "site", "game.html", b'<script src="main.js"></script>')
    assert Path(repl._resolve_artifact(str(page))) == page
    assert preview.origin_of(tmp_path / "artifacts" / "game.html") == page.resolve()
    # the note is not listed, and a plain file gets none
    plain = write_file(tmp_path / "site", "report.txt", b"x")
    repl._resolve_artifact(str(plain))
    assert preview.origin_of(tmp_path / "artifacts" / "report.txt") is None


# ---------------------------------------------------------------- the preview link
@pytest.fixture
def phone(cfg):
    """The dashboard as a phone reaches it: an allowed remote host, an access key required, and no cookie."""
    made = {}

    def factory(on_event, session=None):
        from jevh.jev import Jev
        from jevh.orchestrator import Harness
        from test_web import FakeSystemOne, ScriptedLLM, rules
        h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: ScriptedLLM(["ok"]), on_event=on_event, session=session)
        made["h"] = h
        return h
    app = create_app(cfg, port=8740, harness_factory=factory, token=TOKEN, allow_hosts=[f"{PHONE}:10000"], access_key="k3y")
    client = TestClient(app, base_url=BASE)
    client.__enter__()
    yield client, made
    client.__exit__(None, None, None)


def fixture_files(cfg) -> dict[str, str]:
    sessions = cfg.workspace / "sessions"
    root = sessions / "s-prev"
    good = write_file(root / "artifacts", "photo.png", b"pixels")
    write_file(root / "u1t1-p", "checkpoint.json", b'{"secret": "the conversation"}')
    write_file(root / "u1t1-p" / "thinking", "step-01.txt", b"thoughts")
    write_file(sessions / "s-other" / "artifacts", "theirs.png", b"other session")
    cap = preview.capability(TOKEN, "s-prev")
    return {"view": f"/view/{cap}/s-prev/artifacts/photo.png", "cap": cap, "good": str(good)}


def test_a_preview_link_works_from_a_phone_with_no_cookie(cfg, phone):
    client, _ = phone
    f = fixture_files(cfg)
    r = client.get(f["view"], headers={"host": f"{PHONE}:10000"})
    assert r.status_code == 200 and r.content == b"pixels"
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["x-content-type-options"] == "nosniff"


def test_everything_else_still_needs_the_way_in(cfg, phone):
    client, _ = phone
    f = fixture_files(cfg)
    remote = {"host": f"{PHONE}:10000"}
    assert client.get(f"/api/file?path={f['good']}&token={TOKEN}", headers=remote).status_code == 403
    assert client.get("/", headers=remote).status_code == 403
    assert client.get(f["view"].replace(f["cap"], "0" * 32), headers=remote).status_code == 403
    assert client.post(f["view"], headers=remote).status_code == 403
    # (the capability is not a way into the API)
    assert client.get(f"/api/state?token={f['cap']}", headers={"x-jevh-token": f["cap"]}).status_code == 403


def test_a_link_opens_only_its_own_sessions_files_and_not_the_harnesss(cfg, phone):
    client, _ = phone
    f = fixture_files(cfg)
    cap = f["cap"]
    for path in (f"/view/{cap}/s-other/artifacts/theirs.png",             # another session, with this one's capability
                 f"/view/{cap}/s-prev/u1t1-p/checkpoint.json",            # the conversation
                 f"/view/{cap}/s-prev/u1t1-p/thinking/step-01.txt",       # the worker's thinking
                 f"/view/{cap}/s-prev/artifacts/..%2F..%2Fs-other%2Fartifacts%2Ftheirs.png",
                 f"/view/{cap}/s-prev/..%2F..%2Fmemory.db",
                 f"/view/{cap}/s-prev/artifacts/nothing.png"):
        assert client.get(path).status_code == 404, path


def test_a_generated_page_runs_sandboxed_and_can_read_its_own_files(cfg, phone):
    client, _ = phone
    root = cfg.workspace / "sessions" / "s-prev"
    write_file(root / "site", "index.html", b"<h1>x</h1>")
    write_file(root / "site", "data.json", b"{}")
    cap = preview.capability(TOKEN, "s-prev")
    page = client.get(f"/view/{cap}/s-prev/site/index.html")
    assert "sandbox" in page.headers["content-security-policy"] and "allow-same-origin" not in page.headers["content-security-policy"]
    # a sandboxed page's origin is "null": its modules and data load, and only for that origin
    assert client.get(f"/view/{cap}/s-prev/site/data.json", headers={"origin": "null"}).headers["access-control-allow-origin"] == "null"
    assert "access-control-allow-origin" not in client.get(f"/view/{cap}/s-prev/site/data.json", headers={"origin": "https://evil.example"}).headers


def test_video_can_be_read_in_ranges_as_iphones_require(cfg, phone):
    client, _ = phone
    root = cfg.workspace / "sessions" / "s-prev"
    write_file(root / "artifacts", "clip.mp4", bytes(range(200)))
    cap = preview.capability(TOKEN, "s-prev")
    r = client.get(f"/view/{cap}/s-prev/artifacts/clip.mp4", headers={"range": "bytes=0-1"})
    assert r.status_code == 206 and r.content == bytes([0, 1]) and r.headers["content-type"].startswith("video/mp4")


def test_a_download_asks_to_be_saved(cfg, phone):
    client, _ = phone
    f = fixture_files(cfg)
    r = client.get(f["view"] + "?as=download")
    assert "attachment" in r.headers["content-disposition"] and "photo.png" in r.headers["content-disposition"]


def test_a_file_that_cannot_be_read_says_so_and_the_panel_offers_the_download(cfg, phone):
    client, _ = phone
    root = cfg.workspace / "sessions" / "s-prev"
    write_file(root / "artifacts", "broken.pdf", b"not a pdf")
    cap = preview.capability(TOKEN, "s-prev")
    assert client.get(f"/view/{cap}/s-prev/artifacts/broken.pdf?as=pages").status_code == 415


def test_the_panel_lists_each_file_with_how_to_show_it_and_hides_the_notes(cfg):
    client, app = make_client(cfg)
    with client:
        state = client.get("/api/state", headers={"x-jevh-token": TOKEN}).json()
        store = cfg.workspace / "sessions" / state["session"] / "artifacts"
        write_file(store, "report.pdf", b"x")
        write_file(store / ".origins", "report.pdf", b"x")
        rows = client.get("/api/artifacts", headers={"x-jevh-token": TOKEN}).json()
    assert [r["name"] for r in rows] == ["report.pdf"]
    assert rows[0]["kind"] == "document" and rows[0]["view"].startswith("/view/") and rows[0]["download"].endswith("?as=download")
    assert TOKEN not in json.dumps(rows)      # (the link a page can read is not the API token)
