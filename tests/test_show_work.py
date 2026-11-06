"""An answer to "how's it going?" that shows the work: the files so far (jevh/show_work.py), and the worker's own say() after it
hears the question. These prove the plumbing with scripted models; whether a real model sends something worth seeing is
evals/bench/show_work.py."""
import os
import threading
import time
from pathlib import Path

from jevh import show_work
from jevh.jev import Jev
from jevh.orchestrator import Harness
from jevh.worker import UPDATE_NOTE, UPDATE_SENT

from conftest import FakeSystemOne, py
from test_interject import Model, SLEEPY, Smart, interject_rules, make_worker, run_in_thread, wait_for


def touch(p: Path, text="x", age=0.0) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    if age:
        t = time.time() - age
        os.utime(p, (t, t))
    return p


# -- what is worth showing ------------------------------------------------------------------------------------------

def test_only_what_changed_since_the_task_began_and_pictures_first(tmp_path):
    since = time.time() - 60
    touch(tmp_path / "old.png", age=3600)
    report, chart = touch(tmp_path / "report.md"), touch(tmp_path / "chart.png")
    got = show_work.gather([tmp_path], [], since, {})
    assert got[0] == chart and report in got and tmp_path / "old.png" not in got


def test_two_of_a_kind_while_other_kinds_wait(tmp_path):
    since = time.time() - 60
    frames = [touch(tmp_path / f"frame{i}.png", str(i)) for i in range(20)]
    report = touch(tmp_path / "report.md")
    got = show_work.gather([tmp_path], [], since, {}, limit=4)
    assert len(got) == 4 and report in got and sum(p in frames for p in got) == 3


def test_the_harness_files_secrets_and_empty_files_are_never_shown(tmp_path):
    since = time.time() - 60
    for name in ("checkpoint.json", "GOAL.md", "baseline_hashes.json", ".env", "api_key.txt", "client_secret.json", "token.json"):
        touch(tmp_path / name)
    touch(tmp_path / "thinking" / "step-1.txt")
    touch(tmp_path / "empty.png", "")
    assert show_work.gather([tmp_path], [], since, {}) == []


def test_a_workers_notes_to_itself_are_left_out_but_a_few_text_files_are_shown(tmp_path):
    # (a real ComfyUI session's folder: d1-d7.txt, diag1-9.txt, gen11-16.txt)
    since = time.time() - 60
    notes = tmp_path / "notes"
    for i in range(9):
        touch(notes / f"diag{i}.txt", str(i))
    assert show_work.gather([notes], [], since, {}) == []
    few = tmp_path / "few"
    parts = [touch(few / f"part{i}.txt", str(i)) for i in range(3)]
    assert set(show_work.gather([few], [], since, {})) == set(parts)
    assert show_work.gather([notes, few], [], since, {}) == []   # (over the limit taken together: all are the worker's folder)


def test_files_saved_to_the_store_on_purpose_always_count(tmp_path):
    since = time.time() - 60
    store, folder = tmp_path / "artifacts", tmp_path / "w"
    report = touch(store / "report.txt", "the report")
    for i in range(9):
        touch(folder / f"d{i}.txt", str(i))
    assert show_work.gather([store, folder], [], since, {}, store=store) == [report]


def test_what_was_shown_is_not_shown_again_until_it_changes(tmp_path):
    since = time.time() - 60
    p = touch(tmp_path / "chart.png", "one")
    st = p.stat()
    shown = {str(p.resolve()): (st.st_mtime, st.st_size)}
    assert show_work.gather([tmp_path], [], since, shown) == []
    time.sleep(0.02)
    touch(p, "changed")
    assert show_work.gather([tmp_path], [], since, shown) == [p]


def test_files_outside_the_workers_folder_are_found_by_the_paths_in_its_code(tmp_path):
    out = touch(tmp_path / "renders" / "frame.png")
    code = f'img.save("{out.as_posix()}")\nprint("saved")'
    win = str(out).replace("\\", "\\\\")
    assert show_work.named_in([code], tmp_path / "w") == [out.resolve()]
    assert show_work.named_in([f'{{"code": "open(\\"{win}\\")"}}'], tmp_path / "w") == [out.resolve()]   # (a tool call's JSON)
    assert show_work.named_in(["print('no such file.png')", "x = 'a.b'"], tmp_path / "w") == []


def test_a_path_built_from_a_folder_and_a_name_is_found_but_not_the_folders_other_files(tmp_path):
    # live: OUT = "C:/.../files", then os.path.join(OUT, "chart1.png"), and the output said "chart2.png True"
    folder = tmp_path / "files"
    one, two = touch(folder / "chart1.png"), touch(folder / "chart2.png")
    touch(folder / "my private photo.png")
    touch(folder / "taxes.pdf")
    code = f'OUT = "{folder.as_posix()}"\nplt.savefig(os.path.join(OUT, "chart1.png"))'
    assert set(show_work.named_in([code, "chart2.png True 37575"], tmp_path / "w")) == {one.resolve(), two.resolve()}
    assert show_work.named_in(['OUT = "not/a/folder"', "chart1.png"], tmp_path / "w") == []


def test_a_copy_is_a_snapshot_and_the_store_and_a_page_with_neighbours_stay_where_they_are(tmp_path):
    session = tmp_path / "s"
    store, folder, updates = session / "artifacts", session / "u1t1-x", session / "updates" / "u1-1"
    kept = touch(store / "saved.png")
    draft = touch(folder / "draft.md", "first")
    page = touch(folder / "index.html", '<script src="app.js"></script>')
    got = show_work.take([kept, draft, page], updates, session, store)
    assert got[0] == kept.resolve() and got[2] == page.resolve()
    assert got[1].parent == updates and got[1].name == "draft.md"
    touch(draft, "second")
    assert got[1].read_text(encoding="utf-8") == "first"


# -- the worker hears it --------------------------------------------------------------------------------------------

def test_the_worker_hears_an_update_without_losing_its_reply_or_changing_its_request(tmp_path):
    llm = Model([py("import time\ntime.sleep(1)\nprint('working')"), py("say('so far')\nprint('more')"), py("final('done')")])
    w, events = make_worker(tmp_path, llm, steps=3)
    t, out = run_in_thread(w)
    assert wait_for(lambda: any(k == "code" for k, _ in events))
    assert w.ask_update("how's it going?")
    assert not w.interrupt.is_set()   # (it cuts nothing)
    t.join(30)
    note = UPDATE_NOTE.format(text="how's it going?")
    assert any(m.get("content") == note for m in llm.seen[1])
    assert out["r"].answer == "done"
    assert not w.corrections and "how's it going" not in w._task_text   # the request is what it was: the gate judges that
    assert w.limit == 4                                                 # the step it took isn't charged
    assert sum(k == "update_asked" for k, _ in events) == 1


def test_a_reply_in_flight_when_asked_is_still_acted_on(tmp_path):
    w_box = {}

    def asked_mid_reply():
        w_box["w"].ask_update("any update?")
        return py("print('the step the model was writing ran')")
    llm = Model([asked_mid_reply, py("final('done')")])
    w, events = make_worker(tmp_path, llm)
    w_box["w"] = w
    t, out = run_in_thread(w)
    t.join(30)
    assert any(k == "output" and "the step the model was writing ran" in d["output"] for k, d in events)
    assert not any(k == "redirect" for k, _ in events)
    assert out["r"].answer == "done"


def test_an_update_answered_with_no_code_does_not_end_the_task(tmp_path):
    # a reply with no code is a task's answer: "still working on the second part" must not be what the user is handed
    llm = Model([py("import time\ntime.sleep(1)\nprint('working')"), "Still on the second part.", py("final('the real answer')")])
    w, events = make_worker(tmp_path, llm)
    t, out = run_in_thread(w)
    assert wait_for(lambda: any(k == "code" for k, _ in events))
    w.ask_update("how far along?")
    t.join(30)
    assert out["r"].answer == "the real answer"
    told = [d for k, d in events if k == "narrate"]
    assert told and told[0]["text"] == "Still on the second part." and told[0]["update"]
    assert any(m.get("content") == UPDATE_SENT for m in llm.seen[-1])


def test_a_plain_reply_with_no_update_asked_still_ends_the_task(tmp_path):
    llm = Model(["Just the answer."])
    w, _ = make_worker(tmp_path, llm)
    t, out = run_in_thread(w)
    t.join(30)
    assert out["r"].answer == "Just the answer." and out["r"].stopped == "plain"


def test_a_persona_with_no_code_cannot_be_asked(tmp_path):
    w, _ = make_worker(tmp_path, Model(["hi"]), code=False)
    assert w.ask_update("how's it going?") is False


def test_the_note_says_what_the_chat_already_shows(tmp_path):
    llm = Model([py("import time\ntime.sleep(1)\nprint('x')"), py("final('done')")])
    w, events = make_worker(tmp_path, llm)
    t, _ = run_in_thread(w)
    assert wait_for(lambda: any(k == "code" for k, _ in events))
    w.ask_update("any update?")
    w.just_shown = ["chart1.png", "notes.md"]
    t.join(30)
    note = next(m["content"] for m in llm.seen[1] if "asked for an update" in str(m.get("content")))
    assert "Already in their chat, as they are now: chart1.png, notes.md." in note
    assert w.just_shown == []


def test_two_questions_before_it_can_hear_make_one_note(tmp_path):
    llm = Model([py("import time\ntime.sleep(1)\nprint('x')"), py("final('done')")])
    w, events = make_worker(tmp_path, llm)
    t, _ = run_in_thread(w)
    assert wait_for(lambda: any(k == "code" for k, _ in events))
    w.ask_update("any update?")
    w.ask_update("hello?")
    t.join(30)
    notes = [m for m in llm.seen[1] if "asked for an update" in str(m.get("content"))]
    assert len(notes) == 1 and "hello?" in notes[0]["content"]


# -- the whole answer -----------------------------------------------------------------------------------------------

def harness(cfg, replies, kinds, events, model=Model, **raw):
    cfg.raw = {**cfg.raw, "interject": raw}
    llm = model(replies)
    h = Harness(cfg, jev=Jev(cfg, FakeSystemOne(interject_rules(kinds))), llm_factory=lambda p: llm,
                on_event=lambda k, d: events.append((k, d)))
    h.learning = False
    return h, llm


def run_turn(h, msg="make me a chart"):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", h.turn(msg)))
    t.start()
    return t, out


DRAW = py("open('chart.png', 'w').write('picture one')\nimport time\ntime.sleep(2)\nprint('drawn')")


def test_an_update_shows_the_files_so_far_at_once_and_the_worker_answers_with_its_next_step(cfg):
    events = []
    h, llm = harness(cfg, [DRAW, py("say('First draft.', files=['chart.png'])"), py("final('done')")],
                     {"how is it going?": "status"}, events, model=Smart)
    t, out = run_turn(h)
    assert wait_for(lambda: any(k == "code" for k, _ in events))
    assert wait_for(lambda: list(h.session_dir.glob("u1t1-*/chart.png")))
    res = h.interject("how is it going?")
    assert res["outcome"] == "status" and "step 1" in res["answer"] and res["aside"] is True
    assert wait_for(lambda: any(k == "work" for k, _ in events))
    work = next(d for k, d in events if k == "work")
    assert [Path(f).name for f in work["files"]] == ["chart.png"] and "updates" in Path(work["files"][0]).parts
    assert Path(work["files"][0]).read_text(encoding="utf-8") == "picture one"
    t.join(30)
    said = next(d for k, d in events if k == "say")
    assert said["text"] == "First draft." and [Path(f).name for f in said["files"]] == ["chart.png"]
    assert wait_for(lambda: any(k == "aside" for k, _ in events))
    aside = next(d for k, d in events if k == "aside")
    assert aside["source"] == "worker" and aside["answer"] == ""
    assert not any("side message" in str(c[-1].get("content")) for c in llm.seen)   # no side call: Strata keeps its cache
    assert out["r"].answer == "done"


def test_the_quick_reply_answers_when_the_worker_cannot_in_time(cfg):
    events = []
    h, llm = harness(cfg, [SLEEPY, py("final('done')")], {"how is it going?": "status"}, events, model=Smart, worker_wait=0.2)
    t, out = run_turn(h)
    assert wait_for(lambda: any(k == "code" for k, _ in events))
    h.interject("how is it going?")
    assert wait_for(lambda: any(k == "aside" for k, _ in events))
    aside = next(d for k, d in events if k == "aside")
    assert aside["source"] == "model" and aside["answer"] == "It is checking your email."
    t.join(30)
    assert out["r"].answer == "done"


def test_a_draft_never_stands_in_for_the_finished_file(cfg):
    # final(artifacts=["chart.png"]) looks in the store first: a copy of the draft there would be handed over instead
    events = []
    h, _ = harness(cfg, [DRAW, py("open('chart.png', 'w').write('finished')\nfinal('done', ['chart.png'])")],
                   {"how is it going?": "status"}, events, worker_wait=0.1, aside_model=False)
    t, out = run_turn(h)
    assert wait_for(lambda: list(h.session_dir.glob("u1t1-*/chart.png")))
    h.interject("how is it going?")
    assert wait_for(lambda: any(k == "work" for k, _ in events))
    t.join(30)
    assert Path(out["r"].artifacts[0]).read_text(encoding="utf-8") == "finished"
    assert next(Path(f) for k, d in events if k == "work" for f in d["files"]).read_text(encoding="utf-8") == "picture one"


def test_what_the_worker_sent_is_not_sent_again_by_a_later_update(cfg):
    events = []
    h, _ = harness(cfg, [py("open('chart.png', 'w').write('p')\nsay('here', files=['chart.png'])\nimport time\ntime.sleep(2)"),
                         py("final('done')")], {"how is it going?": "status"}, events, ask_worker=False, aside_model=False)
    t, _ = run_turn(h)
    assert wait_for(lambda: any(k == "say" for k, _ in events))
    h.interject("how is it going?")
    t.join(30)
    assert not any(k == "work" for k, _ in events)


def test_show_work_off_is_the_old_behaviour(cfg):
    events = []
    h, llm = harness(cfg, [DRAW, py("final('done')")], {"how is it going?": "status"}, events, model=Smart, show_work=False,
                     ask_worker=False)
    t, _ = run_turn(h)
    assert wait_for(lambda: list(h.session_dir.glob("u1t1-*/chart.png")))
    h.interject("how is it going?")
    assert wait_for(lambda: any(k == "aside" for k, _ in events))
    t.join(30)
    assert not any(k == "work" for k, _ in events)
    assert not any("asked for an update" in str(m.get("content")) for c in llm.seen for m in c)


def test_a_correction_shows_no_work(cfg):
    events = []
    h, _ = harness(cfg, [DRAW, py("final('done')")], {}, events)
    t, _ = run_turn(h)
    assert wait_for(lambda: list(h.session_dir.glob("u1t1-*/chart.png")))
    assert h.interject("make it blue")["outcome"] == "corrected"
    t.join(30)
    assert not any(k in ("work", "aside") for k, _ in events)


class FakeWorker:
    def __init__(self, tid, parent):
        self.task_id, self.parent_id, self.asked = tid, parent, []

    def ask_update(self, text):
        self.asked.append(text)
        return True


def test_a_worker_waiting_on_a_hand_off_is_not_asked_the_one_doing_the_work_is(cfg):
    h, _ = harness(cfg, [], {}, [])
    lead, helper, other = FakeWorker(1, None), FakeWorker(2, 1), FakeWorker(3, 1)
    h._workers = {lead, helper, other}
    assert h._ask_workers("any update?") is not None
    assert helper.asked == ["any update?"] == other.asked and lead.asked == []


def test_a_browser_picture_only_for_a_worker_that_used_the_browser(cfg, tmp_path):
    h, _ = harness(cfg, [], {}, [])
    h.live_picture = lambda: {"jpeg": b"jpg", "url": "https://example.com"}

    class W:
        def __init__(self, code):
            self.code = code

        def named_files(self):
            return [self.code]
    assert h._browser_picture([W("print(1)")], tmp_path / "a") is None
    got = h._browser_picture([W("browser.goto('https://example.com')")], tmp_path / "a")
    assert Path(got).read_bytes() == b"jpg"
    h.live_picture = lambda: {"jpeg": b"jpg", "url": "about:blank"}
    assert h._browser_picture([W("browser.goto('x')")], tmp_path / "b") is None
    def broken():
        raise TimeoutError
    h.live_picture = broken
    assert h._browser_picture([W("browser.goto('x')")], tmp_path / "c") is None
