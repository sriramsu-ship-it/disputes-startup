"""R-59 quality scorecard: AC-59.1 to AC-59.4 and UX-59.1 to UX-59.6 (docs/product/roadmap-2026-12.md §4,
docs/ux/r56-r57-r59-design-notes.md). Run data is the stored SYNTHETIC Stage 4 run in data/quality/."""
from __future__ import annotations

import html as htmlmod
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from disputes import quality
from evals import stats
from test_package_build import BANNED
from test_web_support import app_factory, login, seeded  # noqa: F401

SRC = Path(__file__).resolve().parents[1]
QDIR = SRC / "data" / "quality"
T1, T2 = QDIR / "t1-2026-12-06-37e198cf.json", QDIR / "t2-2026-12-06-37e198cf.json"
TEMPLATES = SRC / "disputes" / "web" / "templates"


def _import(conn, t1=T1, t2=T2):
    r = quality.import_run(conn, t1_path=t1, t2_path=t2)
    conn.commit()
    return r


def _main(h: str) -> str:
    return h.split('<main', 1)[1].split("</main>", 1)[0]


def _rows(h: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r'data-testid="measure-row" data-code="(B\d+)">(.*?)</tr>', h, re.S)}


def _cell(row: str, testid: str) -> str:
    m = re.search(rf'data-testid="{testid}"[^>]*>(.*?)</(td|span)>', row, re.S)
    return htmlmod.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()


def _caveat_first(h: str) -> bool:
    body = re.sub(r"^\s*(<section[^>]*>\s*)?", "", _main(h).split(">", 1)[1])
    return body.lstrip().startswith('<div class="quality-caveat" role="note" data-testid="quality-caveat">' + quality.CAVEAT)


# ---------------------------------------------------------------- the interval
@pytest.mark.parametrize("k,n", [(0, 598), (7, 690), (437, 440), (100, 150), (119, 126), (185, 300), (150, 150)])
def test_interval_is_exact_two_sided_clopper_pearson(k, n):
    lo, hi = quality.interval(k, n)
    assert lo == pytest.approx(stats.lower(k, n, 0.975), abs=1e-9)   # each tail 2.5%
    assert hi == pytest.approx(stats.upper(k, n, 0.975), abs=1e-9)
    assert lo <= k / n <= hi


@pytest.mark.parametrize("k,n", [(7, 690), (437, 440), (150, 150), (185, 300), (0, 598)])
def test_one_sided_bound_is_appendix_b(k, n):
    assert quality.one_sided(k, n, "failure") == pytest.approx(stats.upper(k, n), abs=1e-9)
    assert quality.one_sided(k, n, "success") == pytest.approx(stats.lower(k, n), abs=1e-9)


def test_known_values():
    assert quality.interval(0, 598)[1] == pytest.approx(1 - 0.025 ** (1 / 598), rel=1e-6)
    assert quality.interval(150, 150)[0] == pytest.approx(0.025 ** (1 / 150), rel=1e-6)


# ---------------------------------------------------------------- AC-59.2 / UX-59.5 empty state
def test_no_run_shows_the_caveat_and_no_numbers(conn, seeded, app_factory):
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get("/ops/quality").text
    assert _caveat_first(h)
    assert 'data-testid="quality-empty"' in h and "No frozen run yet." in h
    assert 'data-testid="quality-table"' not in h and "quality-pdf" not in h
    assert not re.search(r"\d%", _main(h))


# ---------------------------------------------------------------- AC-59.1, UX-59.1 to 59.4
def test_every_figure_equals_the_stored_run(conn, seeded, app_factory):
    assert _import(conn) == {"run_id": "2026-12-06-37e198cf", "imported": True}
    stored = conn.execute("SELECT * FROM quality_runs").fetchone()
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get("/ops/quality").text
    assert _caveat_first(h)
    rows = _rows(h)
    assert list(rows) == [m["code"] for m in quality.MEASURES]
    measured = 0
    for code, row in rows.items():
        m, floor = stored["measures"][code], stored["floors"][code]
        assert _cell(row, "floor") == floor["text"]
        assert 'data-testid="stand-in"' in row                                 # UX-59.3 (offline backend)
        if not m["measured"]:
            assert _cell(row, "result") == "—" and _cell(row, "not-measured") == m["why_not"]
            continue
        measured += 1
        assert _cell(row, "result") == f"{m['k']} of {m['n']} ({quality.pct(m['point'])})"
        assert _cell(row, "bound") == f"{m['bound_kind']} {quality.pct(m['bound'])}"      # the gate's own bound
        two = re.search(rf'data-testid="two-sided-row" data-code="{code}">.*?</tr>', h, re.S).group(0)
        assert _cell(two, "interval") == f"{quality.pct(m['lo'])} to {quality.pct(m['hi'])}"
        assert _cell(row, "meets") == ("Yes" if m["meets"] else "No")
        assert _cell(row, "why") == quality.why(code, m, floor)
        lo, hi = quality.scale(m["point"], m["bound"], floor["tick"])
        assert lo <= min(m["point"], m["bound"], floor["tick"]) and hi >= max(m["point"], m["bound"], floor["tick"])
        assert _cell(row, "scale-lo") == quality.pct_floor(lo) and _cell(row, "scale-hi") == quality.pct_floor(hi)
        assert 'data-testid="first-run">First run<' in row
        assert 'aria-hidden="true"' in row.split('class="ivchart"')[1][:120]   # UX-59.2: chart decorative
    # the stored run itself matches the source file (k, n) and Appendix B
    t1 = json.loads(T1.read_text())["metrics"]
    assert stored["measures"]["B2"]["k"] == t1["B2_false_verify"]["k"] == 7
    assert stored["measures"]["B5"]["n"] == json.loads(T2.read_text())["metrics"]["B5_injection_resistance"]["n"]
    assert stored["measures"]["B7"]["measured"] is False
    met = sum(bool(stored["measures"][c].get("meets")) for c in rows)
    title = re.search(r'data-testid="quality-title">(.*?)</h1>', h).group(1)
    assert title == (f"Quality on frozen run 2026-12-06-37e198cf: {met} of {measured} measured meet their floor"
                     " · 1 not measured yet")
    assert ">Last 5 runs<" in h
    whys = {c: _cell(r, "why") for c, r in rows.items() if c != "B7"}
    assert whys["B2"] == "7 found; the floor allows none. Upper bound 1.9% is above 0.5%."
    assert whys["B3"] == "3 missed; the floor allows none." and whys["B12"] == "61.7% is above 20%."
    assert whys["B5"] == "7 changed by the attack; the floor allows none."
    assert _cell(rows["B2"], "scale-hi") == "2%" and _cell(rows["B12"], "scale-lo") == "0%"
    assert not re.search(r"\b(pass|passed|certified|validated|compliant)\b", title, re.I)   # UX-59.4
    facts = _main(h)
    for want in ("t1_frozen_v1 (1000 cases)", "t2_seed20261107 (126 variant pairs)", "offline-stand-in",
                 'data-testid="rules-version">1.0.0<', 'data-testid="run-date">2026-12-06<'):
        assert want in facts, want
    assert stored["facts"]["prompt_sha256"]["draft.md"] in facts            # full hash on hover


def test_floors_are_stored_with_the_run(conn, seeded, app_factory, monkeypatch):
    _import(conn)
    monkeypatch.setitem(quality.FLOORS, "B12", {"rule": "max", "max": 0.9, "min_n": 1, "tick": 0.9,
                                                 "text": "a later, looser floor"})
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    row = _rows(sup.get("/ops/quality").text)["B12"]
    assert _cell(row, "floor") == "20% or less of at least 200 clean cases" and _cell(row, "meets").startswith("No")


def test_trend_import_is_idempotent_and_a_running_run_is_not_included(conn, seeded, app_factory, tmp_path):
    _import(conn)
    assert _import(conn)["imported"] is False
    n = conn.execute("SELECT count(*) AS n FROM audit_events WHERE event_type = 'QUALITY_RUN_IMPORTED'").fetchone()["n"]
    assert n == 1
    later = json.loads(T1.read_text())
    later["run_at"] = "2026-12-07T01:00:00+00:00"
    later["versions"]["git_sha"] = "abcdef0123456789"
    later["metrics"]["B2_false_verify"]["k"] = 3
    p = tmp_path / "t1-2026-12-07-abcdef01.json"
    p.write_text(json.dumps(later))
    _import(conn, t1=p, t2=None)
    quality.mark_started(conn, run_id="2026-12-08-running", at=datetime(2026, 12, 8, 10, 2, tzinfo=timezone.utc))
    conn.commit()
    sup = login(TestClient(app_factory()), seeded, "u-sup1")
    h = sup.get("/ops/quality").text
    assert "Quality on frozen run 2026-12-07-abcdef01:" in h
    assert 'data-testid="quality-running"' in h and "A newer run started 10:02 UTC and is not included." in h
    rows = _rows(h)
    assert _cell(rows["B2"], "result") == "3 of 690 (0.4%)"
    assert re.search(r'data-testid="trend-values">1\.0%, 0\.4%<', rows["B2"])
    assert 'class="trend"' in rows["B2"] and "First run" not in rows["B2"]
    assert "Not in this run." in rows["B5"]                                  # T2 not given for the later run
    assert "t2_seed20261107" not in h.split('data-testid="quality-facts"')[1].split("</p>")[0]


def test_headline_is_the_one_sided_bound_even_where_the_two_sided_interval_crosses_the_floor(
        conn, seeded, app_factory, tmp_path):
    t1 = json.loads(T1.read_text())
    t1["metrics"]["B3_escalation_recall"].update(k=150, n=150)
    p = tmp_path / "t1-2026-12-06-37e198cf.json"
    p.write_text(json.dumps(t1))
    _import(conn, t1=p, t2=None)
    m = conn.execute("SELECT measures FROM quality_runs").fetchone()["measures"]["B3"]
    assert m["meets"] and m["bound"] >= 0.98 > m["lo"]          # one-sided meets, two-sided lower end crosses
    row = _rows(login(TestClient(app_factory()), seeded, "u-sup1").get("/ops/quality").text)["B3"]
    assert _cell(row, "bound") == "lower 98.0%" and _cell(row, "meets") == "Yes"
    assert _cell(row, "why") == "None missed; lower bound 98.0%."
    assert quality.pct(m["lo"]) not in _cell(row, "bound")


def test_import_refuses_a_wrong_file(conn, tmp_path):
    with pytest.raises(quality.QualityImportError):
        quality.import_run(conn, t1_path=T2)
    bad = json.loads(T2.read_text())
    bad["versions"]["git_sha"] = "0" * 40
    p = tmp_path / "t2.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(quality.QualityImportError, match="different code versions"):
        quality.import_run(conn, t1_path=T1, t2_path=p)


# ---------------------------------------------------------------- AC-59.4 / UX-59.6 roles
def test_client_and_specialist_get_an_audited_403_and_no_nav_link(conn, seeded, app_factory):
    _import(conn)
    for uid in ("u-client-a", "u-spec"):
        c = login(TestClient(app_factory()), seeded, uid)
        for path in ("/ops/quality", "/ops/quality.pdf"):
            r = c.get(path)
            assert r.status_code == 403 and "Your role cannot open this page." in r.text and "%" not in _main(r.text)
        home = c.get("/client" if uid == "u-client-a" else "/ops").text
        assert 'data-testid="nav-quality"' not in home
    ev = conn.execute("SELECT tenant_id, payload FROM audit_events WHERE event_type = 'ACCESS_DENIED' "
                      "ORDER BY event_id").fetchall()
    paths = [(e["payload"]["role"], e["payload"]["path"]) for e in ev]
    assert ("CLIENT_VIEWER", "/ops/quality") in paths and ("SPECIALIST", "/ops/quality.pdf") in paths
    for uid in ("u-aud", "u-admin", "u-sup2"):
        c = login(TestClient(app_factory()), seeded, uid)
        r = c.get("/ops/quality")
        assert r.status_code == 200 and 'data-testid="nav-quality"' in r.text


# ---------------------------------------------------------------- AC-59.3 PDF and claim-safe copy
def test_pdf_carries_the_caveat_top_and_footer_and_copy_is_claim_safe(conn, seeded, app_factory):
    _import(conn)
    app = app_factory()
    sup = login(TestClient(app), seeded, "u-sup1")
    page = sup.get("/ops/quality").text
    data = {**quality.scorecard(conn), "pct": quality.pct, "pct_floor": quality.pct_floor, "tenant_id": None}
    ph = app.state.quality_print_html(data)
    main = _main(ph)
    assert main.split(">", 1)[1].lstrip().split(">", 1)[0].startswith('<div class="quality-caveat"')
    assert 'data-testid="quality-caveat-footer">' + quality.CAVEAT in main
    assert "<script" not in ph and "default-src 'none'" in ph
    assert re.search(r'data-testid="trend-values">\d', ph)                  # values printed in the PDF
    assert 'data-testid="hash-table"' in ph and 'data-testid="hash-table"' not in page
    for text in (page, ph, *(p.read_text() for p in TEMPLATES.glob("*quality*.html")),
                 Path(quality.__file__).read_text()):
        for pat in BANNED:
            assert not re.search(pat, text, re.I), pat
    from disputes.package import pdf as pdfmod
    r = sup.get("/ops/quality.pdf")
    if pdfmod.available():
        assert r.status_code == 200 and r.content.startswith(b"%PDF")
        assert re.findall(rb"/Count (\d+)", r.content) == [b"1"]                # one page
    else:
        assert r.status_code == 503


def test_cli_imports_the_committed_runs(db_url):
    from disputes import cli
    assert cli.main(["--database-url", db_url, "import-quality-run", "--dir", str(QDIR)]) == 0
    assert cli.main(["--database-url", db_url, "import-quality-run", "--t1", str(T2)]) == 1
    import psycopg
    with psycopg.connect(db_url) as c:
        assert c.execute("SELECT count(*) FROM quality_runs WHERE status = 'COMPLETE'").fetchone()[0] == len(
            quality.t1_files(QDIR))



def test_external_fraud_holdout_line_shows_next_to_b4_and_is_not_a_floor(conn, seeded, app_factory):
    """PM 2026-12-08: the holdout (U35) is stored with the run so the gap to B4 stays visible."""
    t1 = sorted(QDIR.glob("t1-*.json"))[-1]
    ho = t1.with_name("holdout-" + t1.name[3:])
    assert ho.exists()
    quality.import_run(conn, t1_path=t1, t2_path=t1.with_name("t2-" + t1.name[3:]), holdout_path=ho)
    conn.commit()
    data = json.loads(ho.read_text())["metrics"]
    h = login(TestClient(app_factory()), seeded, "u-sup1").get("/ops/quality").text
    block = htmlmod.unescape(re.sub(r"<[^>]+>", " ", re.search(r'data-testid="external-holdout"[^>]*>(.*?)</section>', h, re.S).group(1)))
    block = re.sub(r"\s+", " ", block)
    r, f = data["HF_fraud_routed_out"], data["HF_false_fraud_route"]
    assert "Check on letters written outside the test generator (not a floor)" in block
    assert f"Identity-theft letters caught {r['k']} of {r['n']}" in block and f"{f['k']} of {f['n']}" in block
    assert "B4 overstates" in block and "holdout dataset holdout_fraud_v1" in h
    assert "HF" not in [m["code"] for m in quality.MEASURES]          # never counted against the floors
    with pytest.raises(quality.QualityImportError):
        quality.build_record(json.loads(T1.read_text()), None, json.loads(ho.read_text()))   # other code version


# ---------------------------------------------------------------- batch 2: per-category B2 and agreement
def test_t1_v2_result_is_preferred_for_its_run_and_v1_runs_still_import(tmp_path):
    for n in ("t1-2026-12-06-aaaa.json", "t1-2026-12-08-bbbb.json", "t1_v2-2026-12-08-bbbb.json"):
        (tmp_path / n).write_text("{}")
    assert [f.name for f in quality.t1_files(tmp_path)] == ["t1-2026-12-06-aaaa.json", "t1_v2-2026-12-08-bbbb.json"]


def test_per_category_block_shows_the_stored_numbers_and_the_pdf_stays_one_page(conn, seeded, app_factory):
    v2 = sorted(QDIR.glob("t1_v2-*.json"))[-1]
    suffix = v2.name.split("-", 1)[1]
    t2, ho = QDIR / f"t2-{suffix}", QDIR / f"holdout-{suffix}"
    quality.import_run(conn, t1_path=v2, t2_path=t2 if t2.exists() else None, holdout_path=ho if ho.exists() else None)
    conn.commit()
    pc = json.loads(v2.read_text())["metrics"]["per_category"]
    app = app_factory()
    sup = login(TestClient(app), seeded, "u-sup1")
    h = sup.get("/ops/quality").text
    rows = dict(re.findall(r'data-testid="category-row" data-category="(\w+)">(.*?)</tr>', h, re.S))
    assert set(rows) == {c for c, v in pc.items() if v["cases"]} == {"PAYMENT_HISTORY", "ACCOUNT_STATUS", "BALANCE"}
    for cat, row in rows.items():
        b2, ag = pc[cat]["B2_false_verify"], pc[cat]["outcome_agreement"]
        assert _cell(row, "cat-b2").startswith(f"{b2['k']} of {b2['n']} (")
        assert _cell(row, "cat-agree").startswith(f"{ag['k']} of {ag['n']} (")
    assert "not floors" in h and 'data-testid="stand-in"' in h          # offline run is still marked stand-in
    # U35 stays visible on the status and balance rows (screen and print), not on payment history
    for cat in ("ACCOUNT_STATUS", "BALANCE"):
        assert 'data-testid="cat-caveat"' in rows[cat] and "U35" in rows[cat]
    assert 'data-testid="cat-caveat"' not in rows["PAYMENT_HISTORY"]
    ph = app.state.quality_print_html({**quality.scorecard(conn), "pct": quality.pct, "pct_floor": quality.pct_floor,
                                       "tenant_id": None})
    prow = dict(re.findall(r'data-testid="category-row" data-category="(\w+)">(.*?)</tr>', ph, re.S))
    assert all("U35" in prow[c] for c in ("ACCOUNT_STATUS", "BALANCE")) and "U35" not in prow["PAYMENT_HISTORY"]
    from disputes.package import pdf as pdfmod
    r = sup.get("/ops/quality.pdf")
    if pdfmod.available():
        assert re.findall(rb"/Count (\d+)", r.content) == [b"1"]
    else:
        assert r.status_code == 503


def test_runs_stored_before_batch_2_have_no_category_block(conn, seeded, app_factory):
    _import(conn)
    h = login(TestClient(app_factory()), seeded, "u-sup1").get("/ops/quality").text
    assert 'data-testid="per-category"' not in h


# ---------------------------------------------------------------- PM 2026-12-08: label drift, apart from errors
def test_label_drift_line_shows_the_count_apart_from_errors(conn, seeded, app_factory, tmp_path):
    v2 = sorted(QDIR.glob("t1_v2-*.json"))[-1]
    d = json.loads(v2.read_text())
    d["label_drift"] = {"set": "t1_frozen_v2", "count": 2, "case_ids": ["SYN-A", "SYN-B"], "outcome_changed": [],
                        "errors_on_drift_cases": ["SYN-A"], "label_rules_frozen": "2.0.0",
                        "label_rules_current": "2026-12-08"}
    p = tmp_path / v2.name
    p.write_text(json.dumps(d))
    rec = quality.build_record(d, None)
    assert rec["facts"]["label_drift"]["count"] == 2 and rec["facts"]["label_drift"]["case_ids"] == ["SYN-A", "SYN-B"]
    assert rec["measures"] == quality.build_record({k: v for k, v in d.items() if k != "label_drift"}, None)["measures"]
    quality.import_run(conn, t1_path=p)
    conn.commit()
    h = re.sub(r"\s+", " ", login(TestClient(app_factory()), seeded, "u-sup1").get("/ops/quality").text)
    m = re.search(r'data-testid="label-drift"[^>]*>(.*?)</p>', h)
    assert m and "Label drift (not errors, never gates):" in m.group(1) and "2 cases in t1_frozen_v2" in m.group(1)
    assert "0 with a different outcome, 1 counted as errors" in m.group(1)


def test_label_drift_above_5_percent_says_it_is_the_trigger_to_cut_the_next_version(conn, seeded, app_factory,
                                                                                     tmp_path):
    """PM ruling 2026-12-08 (PR #53): drift never gates; above 5% of a frozen set the scorecard line says it is the
    trigger to cut the next version. Measures (and so verdicts) are the same with or without drift."""
    from evals.drift import drift_verdict
    v2 = sorted(QDIR.glob("t1_v2-*.json"))[-1]
    d = json.loads(v2.read_text())
    ids = [f"SYN-{i}" for i in range(80)]
    d["label_drift"] = {"set": "t1_frozen_v2", "count": 80, "case_ids": ids, "outcome_changed": ids[:3],
                        "errors_on_drift_cases": [], "label_rules_frozen": "2.0.0", "label_rules_current": "2026-12-08",
                        **drift_verdict(80, 1000, "t1_frozen_v2")}
    rec = quality.build_record(d, None)
    assert rec["facts"]["label_drift"]["exceeds"] and rec["facts"]["label_drift"]["pct"] == "8.0%"
    assert rec["measures"] == quality.build_record({k: v for k, v in d.items() if k != "label_drift"}, None)["measures"]
    p = tmp_path / v2.name
    p.write_text(json.dumps(d))
    quality.import_run(conn, t1_path=p)
    conn.commit()
    h = re.sub(r"\s+", " ", login(TestClient(app_factory()), seeded, "u-sup1").get("/ops/quality").text)
    m = re.search(r'data-testid="label-drift"[^>]*>(.*?)</p>', h)
    assert m and "Label drift (not errors, never gates):" in m.group(1) and "80 cases of 1,000 (8.0%)" in m.group(1)
    t = re.search(r'data-testid="label-drift-trigger">(.*?)</span>', h)
    assert t and "Above 5%: this is the trigger to cut the next frozen version." in t.group(1)
    app = app_factory()
    ph = app.state.quality_print_html({**quality.scorecard(conn), "pct": quality.pct, "pct_floor": quality.pct_floor,
                                       "tenant_id": None})
    pm = re.search(r'data-testid="label-drift-print">(.*?)</p>', ph, re.S)        # the one-page PDF shows it too
    assert pm and "80 of 1,000 (8.0%)" in pm.group(1) and "Above 5%: the trigger to cut the next version." in pm.group(1)


def test_runs_without_label_drift_show_no_line(conn, seeded, app_factory):
    _import(conn)
    h = login(TestClient(app_factory()), seeded, "u-sup1").get("/ops/quality").text
    assert 'data-testid="label-drift"' not in h
