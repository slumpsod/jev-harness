import pytest


def ev(name, value, ts, unit="count"):
    return {"name": name, "value": value, "unit": unit, "ts": ts}


# ---------------- the eight seeded bugs (4 local, 4 across modules) ----------------
def test_bug_percentile_rank(aggregate):
    assert aggregate.percentile(list(range(1, 11)), 95) == 10
    assert aggregate.percentile(list(range(1, 8)), 50) == 4


def test_bug_percentile_default_is_95(aggregate):
    assert aggregate.percentile(list(range(1, 101))) == 95


def test_bug_alert_equal_to_limit_fires(alerts):
    assert alerts.check({"name": "a", "metric": "max", "op": ">=", "limit": 2.0}, {"count": 3, "max": 2.0})


def test_bug_group_by_name_keeps_no_state(aggregate):
    aggregate.group_by_name([ev("a", 1, 1)])
    assert aggregate.group_by_name([ev("b", 1, 1)]) == {"b": [ev("b", 1, 1)]}


def test_bug_report_shows_seconds_as_seconds(report):
    st = {"count": 4, "mean": 0.25, "max": 1.5, "p95": 1.5, "unit": "s"}
    assert report.render({"api.latency": st}, [], 0, 10).splitlines()[1] == "api.latency: n=4 mean=250ms max=1.5s p95=1.5s"


def test_bug_pipeline_passes_window_in_order(pipeline, monkeypatch):
    monkeypatch.setattr(pipeline, "load_events", lambda text: ([ev("hits", 1, 5), ev("hits", 3, 7), ev("hits", 9, 50)], []))
    out = pipeline.run("ignored", [], 0, 10)
    assert out.splitlines()[1] == "hits: n=2 mean=2 max=3 p95=3"


def test_bug_load_events_gets_event_dicts(pipeline):
    events, errors = pipeline.load_events("100 api.latency 250ms\n101 queue.depth 7\n")
    assert errors == [] and events == [{"name": "api.latency", "value": 0.25, "unit": "s", "ts": 100}, {"name": "queue.depth", "value": 7.0, "unit": "count", "ts": 101}]


def test_bug_fired_alerts_reach_the_report(alerts, report):
    per = {"q": {"count": 3, "mean": 5.0, "max": 9.0, "p95": 9.0, "unit": "count"}}
    fired = alerts.evaluate([{"name": "q", "metric": "max", "op": ">=", "limit": 8}], per)
    assert report.render(per, fired, 0, 10).splitlines()[-1] == "ALERT q max >= 8 (value 9)"


# ---------------- regression: passes on the module as given ----------------
@pytest.mark.parametrize("v,u,want", [(250, "ms", 0.25), (2, "s", 2.0), (1.5, "m", 90.0), (2, "h", 7200.0), (0, "ms", 0.0)])
def test_reg_to_seconds(units, v, u, want):
    assert units.to_seconds(v, u) == pytest.approx(want)


@pytest.mark.parametrize("v,u,want", [(1, "b", 1), (1, "kb", 1024), (2, "mb", 2097152), (1, "gb", 1073741824)])
def test_reg_to_bytes(units, v, u, want):
    assert units.to_bytes(v, u) == want


def test_reg_unit_errors(units):
    with pytest.raises(ValueError):
        units.to_seconds(1, "kb")
    with pytest.raises(ValueError):
        units.to_bytes(1, "s")


@pytest.mark.parametrize("s,want", [(0, "0ms"), (0.25, "250ms"), (0.9996, "1000ms"), (1, "1.0s"), (1.54, "1.5s"), (59.94, "59.9s"), (60, "1m00s"), (125, "2m05s"),
                                    (3599, "59m59s"), (3600, "1h00m"), (5400, "1h30m"), (7384, "2h03m")])
def test_reg_fmt_duration(units, s, want):
    assert units.fmt_duration(s) == want


@pytest.mark.parametrize("n,want", [(0, "0B"), (512, "512B"), (1023, "1023B"), (1024, "1.0KB"), (1536, "1.5KB"), (1048576, "1.0MB"), (5 * 1024 ** 3, "5.0GB")])
def test_reg_fmt_bytes(units, n, want):
    assert units.fmt_bytes(n) == want


@pytest.mark.parametrize("t,want", [("1h30m", 5400), ("90s", 90), ("2m", 120), ("1.5h", 5400), ("1h1m1s", 3661)])
def test_reg_parse_duration(units, t, want):
    assert units.parse_duration(t) == pytest.approx(want)


@pytest.mark.parametrize("t", ["", "5x", "30s1h", "m"])
def test_reg_parse_duration_bad(units, t):
    with pytest.raises(ValueError):
        units.parse_duration(t)


@pytest.mark.parametrize("r,want", [(0, "0/s"), (2.5, "2.5/s"), (1, "1.0/s"), (0.5, "30.0/min"), (0.02, "1.2/min"), (0.0005, "1.8/h")])
def test_reg_fmt_rate(units, r, want):
    assert units.fmt_rate(r) == want


def test_reg_parse_line_units(collector):
    assert collector.parse_line("100 api.latency 250ms") == {"name": "api.latency", "value": 0.25, "unit": "s", "ts": 100}
    assert collector.parse_line("100 job 2m") == {"name": "job", "value": 120.0, "unit": "s", "ts": 100}
    assert collector.parse_line("7 mem.used 1.5kb") == {"name": "mem.used", "value": 1536.0, "unit": "b", "ts": 7}
    assert collector.parse_line("7 queue.depth 12") == {"name": "queue.depth", "value": 12.0, "unit": "count", "ts": 7}
    assert collector.parse_line("  9   a-b_c   -3  ") == {"name": "a-b_c", "value": -3.0, "unit": "count", "ts": 9}


@pytest.mark.parametrize("line", ["", "x y z", "100 name", "100 name 5parsecs", "abc name 5s", "100 name 5 s", "100 name 5S"])
def test_reg_parse_line_bad(collector, line):
    with pytest.raises(ValueError):
        collector.parse_line(line)


def test_reg_parse_log(collector):
    ev_, err = collector.parse_log("# header\n\n1 a 1s\nbroken\n2 b 5\n  # c\n3 a 2s\n4 c 5xyz\n")
    assert [e["name"] for e in ev_] == ["a", "b", "a"] and [n for n, _ in err] == [4, 8]


def test_reg_names(collector):
    assert collector.names([ev("b", 1, 1), ev("a", 1, 2), ev("b", 1, 3)]) == ["a", "b"] and collector.names([]) == []


@pytest.mark.parametrize("p,want", [(100, 10), (0, 1), (10, 1), (20, 2), (50, 5), (90, 9)])
def test_reg_percentile_exact_ranks(aggregate, p, want):
    assert aggregate.percentile(list(range(10, 0, -1)), p) == want


def test_reg_percentile_empty(aggregate):
    with pytest.raises(ValueError):
        aggregate.percentile([], 50)


def test_reg_window_stats(aggregate):
    events = [ev("a", v, ts) for v, ts in ((1.0, 10), (2.0, 11), (3.0, 12), (10.0, 20))]
    st = aggregate.window_stats(events, 10, 20)
    assert (st["count"], st["mean"], st["max"]) == (3, 2.0, 3.0)
    assert aggregate.window_stats(events, 10, 21)["count"] == 4 and aggregate.window_stats(events, 11, 12)["count"] == 1


def test_reg_window_stats_empty_and_units(aggregate):
    assert aggregate.window_stats([], 0, 10) == {"count": 0, "mean": 0.0, "max": 0.0, "p95": 0.0, "unit": "count"}
    assert aggregate.window_stats([ev("a", 0.3333333, 5, "s")], 0, 10)["mean"] == 0.333
    assert aggregate.window_stats([ev("a", 1, 50, "s")], 0, 10)["unit"] == "s"


def test_reg_rate_per_minute(aggregate):
    events = [ev("a", 1, t) for t in (0, 10, 20, 30, 40, 59, 60)]
    assert aggregate.rate_per_minute(events, 0, 60) == 6.0 and aggregate.rate_per_minute(events, 0, 120) == 3.5
    with pytest.raises(ValueError):
        aggregate.rate_per_minute(events, 5, 5)


def test_reg_top_n(aggregate):
    per = {"b": {"mean": 2.0}, "a": {"mean": 2.0}, "c": {"mean": 9.0}, "d": {"mean": 1.0}}
    assert aggregate.top_n(per) == [("c", 9.0), ("a", 2.0), ("b", 2.0)]
    assert aggregate.top_n(per, "mean", 1) == [("c", 9.0)] and aggregate.top_n(per, "mean", 0) == []


def test_reg_moving_average(aggregate):
    assert aggregate.moving_average([1, 2, 3, 4], 2) == [1.5, 2.5, 3.5] and aggregate.moving_average([1, 2], 3) == []
    assert aggregate.moving_average([1, 2, 4], 3) == [2.333]
    with pytest.raises(ValueError):
        aggregate.moving_average([1], 0)


RULE = {"name": "a", "metric": "mean", "op": ">=", "limit": 2.0}


def test_reg_check_clear_cases(alerts):
    assert alerts.check(RULE, {"count": 2, "mean": 3.0}) and not alerts.check(RULE, {"count": 2, "mean": 1.0})
    le = {"name": "a", "metric": "mean", "op": "<=", "limit": 2.0}
    assert alerts.check(le, {"count": 2, "mean": 2.0}) and alerts.check(le, {"count": 2, "mean": 1.0}) and not alerts.check(le, {"count": 2, "mean": 3.0})


def test_reg_check_min_events(alerts):
    r = {**RULE, "min_events": 5}
    assert not alerts.check(r, {"count": 4, "mean": 99.0}) and alerts.check(r, {"count": 5, "mean": 99.0})
    assert not alerts.check(RULE, {"count": 0, "mean": 99.0})


def test_reg_check_bad_op(alerts):
    with pytest.raises(ValueError):
        alerts.check({**RULE, "op": "=="}, {"count": 1, "mean": 3.0})


def test_reg_evaluate_order_and_values(alerts):
    per = {"b": {"count": 3, "mean": 5.0, "max": 9.0, "p95": 9.0}, "a": {"count": 3, "mean": 5.0, "max": 9.0, "p95": 9.0}}
    rules = [{"name": "b", "metric": "max", "op": ">=", "limit": 8}, {"name": "a", "metric": "p95", "op": ">=", "limit": 8},
             {"name": "a", "metric": "mean", "op": ">=", "limit": 8}, {"name": "zzz", "metric": "max", "op": ">=", "limit": 1}]
    got = alerts.evaluate(rules, per)
    assert [(f["name"], f["metric"], f["value"]) for f in got] == [("a", "p95", 9.0), ("b", "max", 9.0)]


@pytest.mark.parametrize("op,limit,value,want", [(">=", 10, 25, "critical"), (">=", 10, 19.9, "warning"), (">=", 10, 20, "critical"), ("<=", 10, 5, "critical"), ("<=", 10, 6, "warning")])
def test_reg_severity(alerts, op, limit, value, want):
    assert alerts.severity({"op": op, "limit": limit}, value) == want


def test_reg_merge_rules(alerts):
    base = [{"name": "b", "metric": "max", "op": ">=", "limit": 1}, {"name": "a", "metric": "mean", "op": ">=", "limit": 1}]
    over = [{"name": "b", "metric": "max", "op": ">=", "limit": 5}, {"name": "a", "metric": "count", "op": "<=", "limit": 2}]
    assert [(r["name"], r["metric"], r["limit"]) for r in alerts.merge_rules(base, over)] == [("a", "count", 2), ("a", "mean", 1), ("b", "max", 5)]


def test_reg_report_counts(report):
    per = {"q": {"count": 3, "mean": 2.5, "max": 4.0, "p95": 4.0, "unit": "count"}}
    assert report.render(per, [], 100, 200) == "window 100-200\nq: n=3 mean=2.5 max=4 p95=4"
    assert report.render({}, [], 1, 2) == "window 1-2\nno events"


def test_reg_report_alert_lines_from_given_dicts(report):
    per = {"q": {"count": 3, "mean": 2.5, "max": 9.0, "p95": 9.0, "unit": "count"}}
    fired = [{"name": "q", "metric": "max", "op": ">=", "limit": 8, "value": 9.0}]
    assert report.render(per, fired, 0, 1).splitlines()[2] == "ALERT q max >= 8 (value 9)"


def test_reg_fmt_value_other_units(report):
    assert report.fmt_value(1536, "b") == "1.5KB" and report.fmt_value(12, "count") == "12" and report.fmt_value(2.5, "count") == "2.5"


@pytest.mark.parametrize("n,e,want", [(3, 120, "3 metrics, 120 events"), (1, 1, "1 metric, 1 event"), (0, 0, "0 metrics, 0 events"), (2, 1, "2 metrics, 1 event")])
def test_reg_summary_line(report, n, e, want):
    per = {f"m{i}": {"count": (e if i == 0 else 0)} for i in range(n)}
    assert report.summary_line(per) == want


def test_reg_load_events_errors_only_path(pipeline):
    events, errors = pipeline.load_events("# note\n\nbroken line\n")
    assert events == [] and errors == ["line 3: bad line: 'broken line'"]
