"""Tiers (jevh/tiers.py): each persona reads its own skills first, a skill or persona left unused moves back a tier and
forward again when used, the second tier is only read when nothing in the first fits, and nothing is ever out of reach."""
import time

from jevh.jev import ROUTE_Q, SKILL_CHOICE_Q, SKILL_FIT_Q, Jev
from jevh.orchestrator import Harness
from jevh.personas import Persona, load_personas
from jevh.skills import Skill, load_roster
from jevh.tiers import DAY, Tiers, fresh, seats, shortlist, words

from conftest import FakeSystemOne, ScriptedLLM, choice_ans, noul_ans, py
from test_forge import Rules, learned_skill, make_forge, spec_reply


def persona(name, allowed=("*",), desc="does things"):
    return Persona(name=name, description=desc, system_prompt="x", model={"provider": "x"}, skills_allowed=list(allowed))


def skill(name, desc="a guide", owner=""):
    return Skill(name=name, description=desc, body="body", path=f"/{name}", owner=owner)


def roster_of(*names):
    return {n: skill(n) for n in names}


def tiers(tmp_path, **settings):
    return Tiers(tmp_path / "tiers.db", settings)


# -- the word shortlist ------------------------------------------------------------------

def test_words_match_plurals_and_endings_and_drop_filler():
    assert words("Sending emails") == words("send email")
    assert not words("what is it that you can do for me")


def test_shortlist_keeps_only_what_shares_a_word_rarest_first():
    options = {"gmail-search": "Search email messages", "email-send": "Send email", "roku": "Change the TV input",
               "maps": "Driving routes between addresses"}
    assert shortlist("find the invoice in my email", options, 5)[0] in ("gmail-search", "email-send")
    assert "roku" not in shortlist("find the invoice in my email", options, 5)
    assert shortlist("hello there", options, 5) == []                        # no shared word: Jev is not asked
    assert shortlist("search my email for it", options, 1) == ["gmail-search"]   # "search" is the rare word here


def test_shortlist_reads_the_name_too():
    assert shortlist("change the roku", {"roku": "Television remote"}, 3) == ["roku"]


# -- what moves back ---------------------------------------------------------------------

def test_fresh_moves_back_the_idle_but_keeps_the_most_recent():
    now = 1000 * DAY
    last = {"new": now - DAY, "old": now - 90 * DAY, "older": now - 200 * DAY}
    assert fresh(last, last, 30, 0, now) == {"new"}
    assert fresh(last, last, 30, 2, now) == {"new", "old"}                    # however long ago, the two latest stay
    assert fresh(["never-recorded"], {}, 30, 0, now) == {"never-recorded"}    # no record: it has had no time yet


def test_nothing_is_tiered_before_the_first_assignment(tmp_path):
    t = tiers(tmp_path)
    assert t.skill_shelves(persona("a"), roster_of("x", "y")) is None


def test_off_means_off(tmp_path):
    t = tiers(tmp_path, enabled=False)
    t.set_home("x", ["a"])
    ps = {"a": persona("a")}
    assert t.skill_shelves(ps["a"], roster_of("x")) is None
    assert t.persona_shelves(ps) == (ps, {})


def test_a_persona_reads_its_own_skills_first_and_the_rest_behind(tmp_path):
    t = tiers(tmp_path)
    t.set_home("mine", ["a"])
    t.set_home("theirs", ["b"])
    t.set_home("shared", ["a", "b"])
    t.set_home("homeless", [])
    first, second = t.skill_shelves(persona("a"), roster_of("mine", "theirs", "shared", "homeless"))
    assert set(first) == {"mine", "shared"} and set(second) == {"theirs", "homeless"}


def test_the_tiers_together_are_exactly_what_the_persona_may_be_offered(tmp_path):
    """Tiers change what Jev reads first, never what a persona may be shown."""
    t = tiers(tmp_path)
    roster = {**roster_of("mine", "theirs", "learned-a", "unseen"), "hidden": skill("hidden", owner="b")}
    t.set_home("mine", ["a"])
    t.set_home("theirs", ["b"])
    t.set_home("learned-a", ["b"])
    p = persona("a", allowed=("mine", "learned-*", "unseen"))
    first, second = t.skill_shelves(p, roster)
    assert sorted(first + second) == sorted(n for n, s in roster.items() if p.offered_skill(s))
    assert "theirs" not in first + second and "hidden" not in first + second   # the fences still hold


def test_a_skill_jev_has_not_looked_at_stays_in_the_first_tier(tmp_path):
    t = tiers(tmp_path)
    t.set_home("mine", ["a"])
    first, _ = t.skill_shelves(persona("a"), roster_of("mine", "added-by-hand"))
    assert "added-by-hand" in first


def test_an_unused_skill_moves_back_and_returns_when_used(tmp_path):
    t = tiers(tmp_path, skill_idle_days=30, skill_keep=0)
    now = time.time()
    t.set_home("stale", ["a"], now=now - 90 * DAY)
    t.set_home("live", ["a"], now=now)
    roster, p = roster_of("stale", "live"), persona("a")
    assert t.skill_shelves(p, roster) == (["live"], ["stale"])
    t.touch("skill", "stale")
    assert set(t.skill_shelves(p, roster)[0]) == {"stale", "live"}


def test_a_persona_keeps_its_latest_skills_however_old(tmp_path):
    t = tiers(tmp_path, skill_idle_days=30, skill_keep=1)
    now = time.time()
    t.set_home("old", ["a"], now=now - 90 * DAY)
    t.set_home("older", ["a"], now=now - 200 * DAY)
    assert t.skill_shelves(persona("a"), roster_of("old", "older")) == (["old"], ["older"])


def test_an_unused_persona_moves_back_but_the_default_and_current_never_do(tmp_path):
    t = tiers(tmp_path, persona_idle_days=60, persona_keep=0)
    ps = {n: persona(n) for n in ("default", "current", "stale", "live")}
    now = time.time()
    t.seed("persona", {n: now - 90 * DAY for n in ("default", "current", "stale")})
    t.seed("persona", {"live": now})
    first, back = t.persona_shelves(ps, ("default", "current"))
    assert set(first) == {"default", "current", "live"} and set(back) == {"stale"}
    t.touch("persona", "stale")
    assert "stale" in t.persona_shelves(ps, ("default", "current"))[0]


def test_seeded_dates_never_overwrite_real_use(tmp_path):
    t = tiers(tmp_path)
    t.touch("persona", "a", at=500.0)
    t.seed("persona", {"a": 100.0})
    assert t.last_used("persona")["a"] == 500.0


def test_removing_a_persona_sends_its_skills_back_to_be_looked_at(tmp_path):
    t = tiers(tmp_path)
    t.set_home("only-here", ["gone"])
    t.set_home("also-there", ["gone", "kept"])
    assert t.drop_persona("gone") == ["only-here"]
    assert t.homes() == {"also-there": ["kept"]}


# -- picking -----------------------------------------------------------------------------

class Picks:
    """Jev picks `pick` when it is among the options, else "none of these"."""

    def __init__(self, pick="", fits=0.9, conf=0.8):
        self.pick, self.fits, self.conf = pick, fits, conf

    def __call__(self, k, q, s):
        if k == "pick" and q.get("instructions") == SKILL_CHOICE_Q:
            opts = q["criteria"]
            return choice_ans(self.pick, self.conf, opts) if self.pick in opts else choice_ans("none_of_these", 0.95, opts)
        if k.startswith("f"):
            return noul_ans(self.fits)


def named(*pairs):
    return {n: skill(n, d) for n, d in pairs}


def test_seats_read_the_first_tier_and_the_second_tiers_word_matches():
    first = {"mine": "lights", "other": "the television"}
    second = {"near": "send an email", "far": "bake bread"}
    assert seats("send an email", first, second, 15) == ["mine", "other", "near"]


def test_seats_keep_room_for_the_second_tier_when_the_first_is_full():
    first = {f"own{i}": "something unrelated" for i in range(30)}
    second = {f"far{i}": "send an email" for i in range(30)}
    got = seats("send an email", first, second, 15)
    assert len(got) == 15 and sum(n.startswith("far") for n in got) == 5


def test_seats_put_a_first_tier_word_match_ahead_of_the_rest():
    first = {f"own{i}": "something unrelated" for i in range(30)}
    first["own-email"] = "send an email"
    assert "own-email" in seats("send an email", first, {}, 15)


def test_a_first_tier_pick_is_tier_one(cfg):
    jev = Jev(cfg, FakeSystemOne(Picks("mine")))
    d = jev.pick_skills("send an email", persona("a"), named(("mine", "email things"), ("theirs", "email other things")), (["mine"], ["theirs"]))
    assert d.skills == ["mine"] and d.tier == 1 and d.searched == ["theirs"]


def test_a_second_tier_skill_competes_in_the_same_choice(cfg):
    fake = FakeSystemOne(Picks("theirs"))
    jev = Jev(cfg, fake)
    d = jev.pick_skills("send an email", persona("a"), named(("mine", "lights and lamps"), ("theirs", "send an email")), (["mine"], ["theirs"]))
    assert d.skills == ["theirs"] and d.tier == 2
    assert len([c for c in fake.calls if "pick" in c[1]]) == 1


def test_a_request_sharing_no_word_with_the_second_tier_does_not_read_it(cfg):
    fake = FakeSystemOne(Picks("theirs"))
    jev = Jev(cfg, fake)
    d = jev.pick_skills("what is the capital of Utah", persona("a"), named(("mine", "lights and lamps"), ("theirs", "send an email")), (["mine"], ["theirs"]))
    assert d.skills == [] and "theirs" not in fake.calls[0][1]["pick"]["criteria"]


def test_it_is_one_choice_however_many_skills_there_are(cfg):
    fake = FakeSystemOne(Picks("none"))
    jev = Jev(cfg, fake)
    roster = named(*[(f"s{i}", "send an email") for i in range(500)])
    jev.pick_skills("send an email", persona("a"), roster, (list(roster)[:250], list(roster)[250:]))
    assert len(fake.calls) == 1 and len(fake.calls[0][1]["pick"]["criteria"]) <= 16


def test_no_shelves_reads_everything_as_before(cfg):
    fake = FakeSystemOne(Picks("b"))
    jev = Jev(cfg, fake)
    d = jev.pick_skills("x", persona("a"), named(("a", "guide a"), ("b", "guide b")))
    assert d.skills == ["b"] and d.tier == 1
    assert set(fake.calls[0][1]["pick"]["criteria"]) >= {"a", "b"}


# -- routing -----------------------------------------------------------------------------

FIRST = {"daily_assistant": persona("daily_assistant", desc="general help"), "dev": persona("dev", desc="writes code")}
BACK = {"coach": persona("coach", desc="workout programs and lifting")}


def router(pick):
    def rule(k, q, s):
        if k == "persona":
            return choice_ans(pick if pick in q["criteria"] else "daily_assistant", 0.8, q["criteria"])
    return rule


def test_a_moved_back_persona_competes_when_the_request_shares_a_word(cfg):
    fake = FakeSystemOne(router("coach"))
    assert Jev(cfg, fake).route_tiered("plan my workout", FIRST, BACK).persona == "coach"
    assert len(fake.calls) == 1


def test_it_does_not_compete_when_no_word_is_shared(cfg):
    fake = FakeSystemOne(router("coach"))
    assert Jev(cfg, fake).route_tiered("what is the capital of Utah", FIRST, BACK).persona == "daily_assistant"
    assert set(fake.calls[0][1]["persona"]["criteria"]) == set(FIRST)


def test_a_persona_is_found_by_its_skills_words(cfg, tmp_path):
    t = tiers(tmp_path)
    t.set_home("workout-programming", ["coach"])
    docs = t.persona_docs(BACK, {"workout-programming": skill("workout-programming", "splits, sets and deloads")})
    fake = FakeSystemOne(router("coach"))
    assert Jev(cfg, fake).route_tiered("time for a deload", FIRST, BACK, docs=docs).persona == "coach"


# -- assigning ---------------------------------------------------------------------------

def forge_with_tiers(cfg, tmp_path, rules=None, llm_replies=None):
    forge, llm, events, rules, memory = make_forge(cfg, tmp_path, rules, llm_replies)
    forge.tiers = Tiers(cfg.workspace / "tiers.db")
    return forge, llm, events, rules, memory


def test_jev_chooses_a_home_among_the_personas_allowed_the_skill(cfg, tmp_path):
    rules = Rules()
    rules.home = "high_end_dev"
    forge, llm, *_ = forge_with_tiers(cfg, tmp_path, rules)
    s = learned_skill(forge.skills_home)
    a = forge.assign_skill(s, llm)
    assert a.personas == ["high_end_dev"] and a.by == "jev"
    assert forge.tiers.homes()[s.name] == ["high_end_dev"]


def test_a_skill_only_one_persona_is_allowed_needs_no_call(cfg, tmp_path):
    forge, *_ = forge_with_tiers(cfg, tmp_path)
    personas = {"a": persona("a", allowed=("only-me",)), "b": persona("b", allowed=("other",))}
    a = forge.home_of(skill("only-me"), personas)
    assert a.personas == ["a"] and a.by == "allowlist" and forge.jev.client.calls == []


def test_a_skill_no_persona_is_allowed_is_a_misfit(cfg, tmp_path):
    forge, *_ = forge_with_tiers(cfg, tmp_path)
    a = forge.home_of(skill("nobody"), {"a": persona("a", allowed=("other",))})
    assert a.orphan and a.personas == [] and forge.jev.client.calls == []


def test_a_skill_a_persona_lists_by_name_is_never_a_misfit(cfg, tmp_path):
    def rule(k, q, s):
        if k == "pick" and q.get("instructions") == SKILL_FIT_Q:
            return choice_ans("none_of_these", 0.9, q["criteria"])
    forge, *_ = forge_with_tiers(cfg, tmp_path, rule)
    personas = {"a": persona("a", allowed=("listed",)), "b": persona("b", allowed=("*",))}
    a = forge.home_of(skill("listed"), personas)
    assert a.personas == ["a"] and not a.orphan


def test_a_persona_nearly_as_suited_shares_the_skill(cfg, tmp_path):
    def rule(k, q, s):
        if k == "pick" and q.get("instructions") == SKILL_FIT_Q:
            return {"probabilities": {"a": 0.5, "b": 0.35, "c": 0.1, "none_of_these": 0.05}, "choice": "a", "confidence": 0.5}
    forge, *_ = forge_with_tiers(cfg, tmp_path, rule)
    a = forge.home_of(skill("x"), {n: persona(n) for n in "abc"})
    assert a.personas == ["a", "b"]


def test_a_skill_that_fits_nobody_gets_a_new_persona_and_stays_reachable(cfg, tmp_path):
    forge, llm, *_ = forge_with_tiers(cfg, tmp_path)   # Rules: "none of these" for a skill's home
    s = learned_skill(forge.skills_home)
    a = forge.assign_skill(s, llm)
    assert a.orphan and a.created == "tax_helper" and a.personas == ["tax_helper"]
    assert "owner:" not in (forge.skills_home / "learned" / s.name / "SKILL.md").read_text(encoding="utf-8")
    assert load_personas(cfg.personas_dir)["daily_assistant"].offered_skill(s)   # others can still reach it


def test_a_draft_that_does_not_go_live_leaves_the_skill_in_the_second_tier(cfg, tmp_path):
    rules = Rules()
    rules.probe_to = lambda text: "daily_assistant"
    forge, llm, events, *_ = forge_with_tiers(cfg, tmp_path, rules)
    s = learned_skill(forge.skills_home)
    a = forge.assign_skill(s, llm)
    assert a.orphan and a.personas == [] and forge.tiers.homes()[s.name] == []


def test_without_a_model_a_misfit_is_recorded_not_drafted(cfg, tmp_path):
    forge, *_ = forge_with_tiers(cfg, tmp_path)
    s = learned_skill(forge.skills_home)
    a = forge.assign_skill(s, None)
    assert a.orphan and a.created == "" and forge.tiers.homes()[s.name] == []


def test_a_dry_run_writes_nothing_and_drafts_nothing(cfg, tmp_path):
    forge, llm, *_ = forge_with_tiers(cfg, tmp_path)
    s = learned_skill(forge.skills_home)
    done = forge.assign_all(load_roster([forge.skills_home]), llm, dry_run=True)
    assert [a.skill for a in done] == [s.name] and done[0].orphan
    assert not forge.tiers.started() and not forge.learned_dir.exists()


def test_assign_all_skips_what_it_has_looked_at_unless_fresh(cfg, tmp_path):
    rules = Rules()
    rules.home = "high_end_dev"
    forge, llm, *_ = forge_with_tiers(cfg, tmp_path, rules)
    learned_skill(forge.skills_home)
    roster = load_roster([forge.skills_home])
    assert len(forge.assign_all(roster, llm)) == 1
    assert forge.assign_all(roster, llm) == []
    assert len(forge.assign_all(roster, llm, fresh=True)) == 1


def test_deleting_a_created_persona_sends_its_skill_back_to_be_looked_at(cfg, tmp_path):
    forge, llm, *_ = forge_with_tiers(cfg, tmp_path)
    s = learned_skill(forge.skills_home)
    assert forge.assign_skill(s, llm).created == "tax_helper"
    forge.delete("tax_helper")
    assert s.name not in forge.tiers.homes()


# -- a whole turn ------------------------------------------------------------------------

def make_harness(cfg, tmp_path, rules, replies):
    skills = tmp_path / "skills"
    for name, desc in (("own-guide", "lighting the living room lamps"), ("far-guide", "submitting expense reports")):
        d = skills / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\nStep one.\n", encoding="utf-8")
    cfg.skills_dirs = [skills]
    for f in cfg.personas_dir.glob("*.yaml"):
        f.write_text(f.read_text(encoding="utf-8").replace("skills_allowed:", "skills_allowed: ['*-guide']\nold_allowed:"), encoding="utf-8")
    llm = ScriptedLLM(replies)
    return Harness(cfg, jev=Jev(cfg, FakeSystemOne(rules)), llm_factory=lambda p: llm), llm


def test_a_turn_before_any_assignment_reads_every_skill_as_before(cfg, tmp_path):
    seen = []

    def rule(k, q, s):
        if k == "pick" and q.get("instructions") == SKILL_CHOICE_Q:
            seen.append(set(q["criteria"]))
    h, _ = make_harness(cfg, tmp_path, rule, [py("final('done')")])
    h.learning = False
    h.turn("submit my expense report", force="daily_assistant")
    assert seen and {"own-guide", "far-guide"} <= seen[0]


def test_a_skill_found_in_the_second_tier_comes_forward_for_that_persona(cfg, tmp_path):
    seen = []

    def rule(k, q, s):
        if k == "pick" and q.get("instructions") == SKILL_CHOICE_Q:
            seen.append(set(q["criteria"]))
            opts = q["criteria"]
            return choice_ans("far-guide", 0.95, opts) if "far-guide" in opts else choice_ans("none_of_these", 0.95, opts)
    h, _ = make_harness(cfg, tmp_path, rule, [py("final('done')"), py("final('done again')")])
    h.learning = False
    h.tiers.set_home("own-guide", ["daily_assistant"])
    h.tiers.set_home("far-guide", ["high_end_dev"])
    h.turn("submit my expense report", force="daily_assistant")
    assert "far-guide" in seen[0]                                            # its words matched: it competes
    assert "daily_assistant" in h.tiers.homes()["far-guide"]
    seen.clear()
    h.turn("what time is it", force="daily_assistant")
    assert "far-guide" in seen[0]                                            # no shared word now, but it is this persona's own


def test_a_broken_tiers_file_costs_nothing(cfg, tmp_path):
    h, _ = make_harness(cfg, tmp_path, lambda k, q, s: None, [py("final('done')")])
    h.learning = False
    h.tiers.path = tmp_path / "no" / "such" / "folder" / "tiers.db"
    assert h.turn("hello").answer == "done"
