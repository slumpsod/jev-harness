"""The Settings page's Models and search section in a real browser: what it shows, that it only sends what changed, that an engine's own fields appear, that
Test and Save and Reset work, and that the key never comes back to the page. Skipped when Playwright's Chromium isn't installed."""
import pytest
import yaml

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from test_dashboard_ui import REPLIES, browse, serve  # noqa: E402,F401
from test_settings import SEARX, conf, fakes  # noqa: E402,F401
from jevh.config import SETTINGS_FILE  # noqa: E402


@pytest.fixture
def dashboard(conf):
    yield from serve(conf, REPLIES)


@pytest.mark.slow
def test_the_settings_page_picks_models_tries_a_search_and_saves_only_what_changed(dashboard, conf, fakes, browse):
    srv = fakes(SEARX)
    browse(lambda page: _flow(page, dashboard, conf, srv))


def _flow(page, url, conf, srv):
    page.on("dialog", lambda d: d.accept())
    saved = conf.workspace / SETTINGS_FILE
    posts = []
    page.on("request", lambda r: posts.append(r.post_data) if r.method == "POST" and "/api/config" in r.url and "test" not in r.url else None)
    page.goto(url)
    page.wait_for_selector(".hello")
    page.click('.rail [data-page="settings"]')
    assert page.is_visible("#settitle") and page.is_visible("#sec-general") and not page.is_visible("#chat")
    page.wait_for_selector("#p-settings select[data-set=model]")
    # what is in force now: no main model (each assistant's own), the quick model from the config, DuckDuckGo
    assert page.input_value("select[data-set=model]") == "" and page.input_value("select[data-set=fast]") == "lmstudio:ornith"
    assert page.input_value("select[data-set=search]") == "duckduckgo"
    models = page.eval_on_selector_all("select[data-set=model] option", "els => els.map(e => e.value)")
    assert "llamacpp:qwen3.8-27b-q5" in models and "lmstudio:qwen3.8-27b" in models and "__other__" in models
    assert page.inner_text("select[data-set=model] option[value='lmstudio:qwen3.8-27b']") == "qwen3.8-27b · lmstudio · loaded"
    assert page.inner_text("select[data-set=model] option[value='llamacpp:qwen3.8-27b-q5']") == "qwen3.8-27b-q5 · llamacpp"   # the provider is in the name
    assert page.locator("[data-set=url]").count() == 0 and page.locator("[data-set=key]").count() == 0   # no fields DuckDuckGo needs

    page.click('[data-set-act="save"]')                                                        # nothing changed: nothing is sent
    page.wait_for_function("document.getElementById('set-msg').textContent === 'Nothing changed.'")
    assert posts == [] and not saved.exists()

    page.select_option("select[data-set=search]", "searxng")                                   # its own field appears
    page.fill("[data-set=url]", srv.url)
    page.click('[data-set-act="test"]')
    page.wait_for_selector("#set-test .badge.done")
    assert "2 results" in page.inner_text("#set-test") and "Llama.cpp" in page.inner_text("#set-test")
    assert not saved.exists()                                                                  # trying is not saving
    page.fill("[data-set=url]", "http://127.0.0.1:9")
    page.click('[data-set-act="test"]')
    page.wait_for_selector("#set-test .badge.failed")
    assert "not reachable" in page.inner_text("#set-test")

    page.fill("[data-set=url]", srv.url)
    page.select_option("select[data-set=model]", "llamacpp:qwen3.8-27b-q5")
    page.select_option("select[data-set=fast]", "")
    page.click('[data-set-act="save"]')
    page.wait_for_function("document.getElementById('set-msg').textContent.startsWith('Saved.')")
    assert len(posts) == 1 and '"model":"llamacpp:qwen3.8-27b-q5"' in posts[0] and '"fast":""' in posts[0]
    layer = yaml.safe_load(saved.read_text(encoding="utf-8"))
    assert layer["models"] == {"strong": {"provider": "llamacpp", "model": "qwen3.8-27b-q5"}, "fast": None}
    assert layer["search"] == {"provider": "searxng", "searxng_url": srv.url}
    assert conf.models["strong"]["model"] == "qwen3.8-27b-q5" and not conf.models.get("fast")   # in force already

    page.reload()                                                                              # it is what the page shows next time
    page.click('.rail [data-page="settings"]')
    page.wait_for_selector("select[data-set=model]")
    assert page.input_value("select[data-set=model]") == "llamacpp:qwen3.8-27b-q5" and page.input_value("select[data-set=fast]") == ""
    assert page.input_value("[data-set=url]") == srv.url

    page.select_option("select[data-set=search]", "brave")                                     # a key: typed, saved, never shown again
    page.fill("[data-set=key]", "BSA-secret-key")
    page.click('[data-set-act="save"]')
    page.wait_for_function("document.getElementById('set-msg').textContent.startsWith('Saved.')")
    assert "BSA-secret-key" not in page.content() and "BSA-secret-key" not in page.input_value("[data-set=key]")
    assert page.get_attribute("[data-set=key]", "placeholder") == "saved"
    assert "One is saved" in page.inner_text("#p-settings")

    page.select_option("select[data-set=model]", "__other__")                                  # any model, typed as provider:model
    page.fill("[data-set=modelOther]", "nowhere:x")
    page.click('[data-set-act="save"]')
    page.wait_for_selector("#set-msg.bad")
    assert "provider:model" in page.inner_text("#set-msg")                                     # refused in plain words, nothing lost
    assert conf.models["strong"]["model"] == "qwen3.8-27b-q5"

    page.click('[data-set-act="reset"]')                                                       # back to the config files
    page.wait_for_function("document.getElementById('set-msg').textContent.startsWith('Back to')")
    assert not saved.exists() and page.input_value("select[data-set=model]") == "" and page.input_value("select[data-set=fast]") == "lmstudio:ornith"
    assert page.input_value("select[data-set=search]") == "duckduckgo"
    assert page.errors == []


def test_the_chat_glass_slider_previews_as_it_moves_and_saves_when_let_go(dashboard, conf, browse):
    import os
    shots = os.environ.get("JEVH_UI_SHOTS")   # (a folder: screenshots of the card, to look at)

    def flow(page):
        page.goto(dashboard)
        page.wait_for_selector(".hello")
        page.click('.rail [data-page="settings"]')
        slider = page.locator("input[data-glass]")
        slider.wait_for()
        assert slider.input_value() == "10" and page.inner_text("#glass-val") == "10"
        solid = page.eval_on_selector("#glass-preview", "e => e.style.getPropertyValue('--tint')")
        if shots:
            page.locator("#p-settings .card", has=slider).screenshot(path=os.path.join(shots, "glass-10.png"))
        slider.fill("85")                                                                       # moving it: the preview follows
        assert page.inner_text("#glass-val") == "85"
        assert float(page.eval_on_selector("#glass-preview", "e => e.style.getPropertyValue('--tint')")) < float(solid)
        page.wait_for_function("document.getElementById('glass-msg').textContent === 'Saved.'")
        assert yaml.safe_load((conf.workspace / SETTINGS_FILE).read_text(encoding="utf-8"))["appearance"] == {"orb_glass": 85}
        if shots:
            page.locator("#p-settings .card", has=slider).screenshot(path=os.path.join(shots, "glass-85.png"))
        page.reload()
        page.click('.rail [data-page="settings"]')
        page.locator("input[data-glass]").wait_for()
        assert page.input_value("input[data-glass]") == "85"
    browse(flow)


def test_the_chat_hotkey_is_picked_by_pressing_it_and_says_whether_this_computer_could_take_it(dashboard, conf, browse):
    import os
    shots = os.environ.get("JEVH_UI_SHOTS")

    def saved():
        return yaml.safe_load((conf.workspace / SETTINGS_FILE).read_text(encoding="utf-8"))["appearance"]["orb_hotkey"]

    def flow(page):
        # as in the desktop app: its window answers whether the orb registered the key (here: taken by another app)
        page.add_init_script("""window.pywebview = {api: {orb_hotkey: async () => ({hotkey: window.__want || 'Alt+Win+J',
            ok: window.__ok !== false, error: window.__ok === false ? 'another app already uses it' : ''})}};""")
        page.goto(dashboard)
        page.wait_for_selector(".hello")
        page.click('.rail [data-page="settings"]')
        cap = page.locator("#hotkey-cap")
        cap.wait_for()
        assert cap.inner_text() == "Alt+Win+J"
        page.wait_for_function("document.getElementById('hotkey-msg').textContent.includes('Press Alt+Win+J anywhere')")
        cap.click()
        assert "Press the keys" in cap.inner_text()
        page.keyboard.press("Escape")                                       # Esc keeps what it was
        assert cap.inner_text() == "Alt+Win+J"
        page.evaluate("window.__want = 'Ctrl+Alt+K'; window.__ok = false")
        cap.click()
        page.keyboard.press("Control+Alt+KeyK")
        page.wait_for_function("document.getElementById('hotkey-cap').textContent.trim() === 'Ctrl+Alt+K'")
        assert saved() == "Ctrl+Alt+K"
        page.wait_for_function("document.getElementById('hotkey-msg').textContent.includes(\"can't be used here\")")
        if shots:
            page.locator("#p-settings .card", has=cap).screenshot(path=os.path.join(shots, "hotkey-taken.png"))
        cap.click()
        page.keyboard.press("Shift+KeyA")                                    # just typing: refused by the hub
        page.wait_for_function("document.getElementById('hotkey-msg').textContent.includes('Shift alone')")
        assert saved() == "Ctrl+Alt+K"
        page.click("[data-hotkey-act=off]")
        page.wait_for_function("document.getElementById('hotkey-cap').textContent.trim() === 'Off'")
        assert saved() == ""
        page.evaluate("window.__want = 'Alt+Win+J'; window.__ok = true")
        page.click("[data-hotkey-act=default]")
        page.wait_for_function("document.getElementById('hotkey-cap').textContent.trim() === 'Alt+Win+J'")
        assert saved() == "Alt+Win+J"
        if shots:
            page.locator("#p-settings .card", has=cap).screenshot(path=os.path.join(shots, "hotkey-ok.png"))
    browse(flow)


@pytest.mark.slow
def test_the_limits_card_saves_a_teams_time_and_steps_and_shows_them_after_a_reload(dashboard, conf, browse):
    def flow(page):
        saved = conf.workspace / SETTINGS_FILE
        posts = []
        page.on("request", lambda r: posts.append(r.post_data) if r.method == "POST" and r.url.endswith("/api/config") else None)
        page.goto(dashboard)
        page.wait_for_selector(".hello")
        page.click('.rail [data-page="settings"]')
        page.wait_for_selector("select[data-limit=team_minutes]")
        assert page.input_value("select[data-limit=team_minutes]") == "60"
        assert page.input_value("select[data-limit=team_steps]") == "own"
        assert "4 hours" in page.inner_text("select[data-limit=team_minutes]")
        page.select_option("select[data-limit=team_minutes]", "240")
        page.select_option("select[data-limit=team_steps]", "800")
        page.click('[data-set-act="save"]')
        page.wait_for_function("document.getElementById('set-msg').textContent.startsWith('Saved')")
        import json
        assert json.loads(posts[-1]) == {"limits": {"team_minutes": 240, "team_steps": 800}}  # only what changed is sent
        assert yaml.safe_load(saved.read_text(encoding="utf-8"))["blueprint"] == {"timeout_minutes": 240, "max_steps": 800}
        assert conf.raw["blueprint"]["timeout_minutes"] == 240                              # in force now
        page.reload()
        page.wait_for_selector(".hello")
        page.click('.rail [data-page="settings"]')
        page.wait_for_selector("select[data-limit=team_minutes]")
        assert page.input_value("select[data-limit=team_minutes]") == "240" and page.input_value("select[data-limit=team_steps]") == "800"
    browse(flow)
