import base64
import json
import re

from scripts import report_tools as rt


def sample():
    return rt.extract_data(rt.TEMPLATE.read_text(encoding="utf-8"))


def test_template_sample_is_valid():
    assert rt.validate_data(sample()) == []


# テンプレートが読み込んでよい外部のファイル（AGENTS.md 守ること4）
ALLOWED_LOADS = ("https://cdnjs.cloudflare.com/ajax/libs/d3/",)
EXTERNAL_LOAD = re.compile(
    r"""<(?:script|link|img|iframe|source|video|audio|embed|object)\b[^>]*?"""
    r"""\b(?:src|href|data)\s*=\s*["']?((?:https?:)?//[^"'\s>]+)"""
    r"""|url\(\s*["']?((?:https?:)?//[^"')\s]+)"""
    r"""|@import\s+(?:url\()?\s*["']?([^"');\s]+)""",
    re.I,
)


def external_loads(html: str) -> list[str]:
    html = rt.BLOCK.sub("", html)  # report-data の URL は表示用のリンクで、読み込みではない
    return [next(g for g in m.groups() if g) for m in EXTERNAL_LOAD.finditer(html)]


def test_template_loads_nothing_but_d3():
    loads = external_loads(rt.TEMPLATE.read_text(encoding="utf-8"))
    assert loads, "d3 の読み込みが見つからない"
    assert [u for u in loads if not u.startswith(ALLOWED_LOADS)] == []


def test_external_loads_finds_fonts_images_and_imports():
    html = (
        '<link href="https://fonts.googleapis.com/css2?family=X" rel="stylesheet">'
        '<img src="//example.com/a.png"><style>@import "https://x.test/a.css";'
        ".a{background:url('https://x.test/b.png')}</style>"
    )
    assert external_loads(html) == [
        "https://fonts.googleapis.com/css2?family=X",
        "//example.com/a.png",
        "https://x.test/a.css",
        "https://x.test/b.png",
    ]


def test_company_icons_are_embedded_in_template():
    # レポートは1ファイルで公開するので、template/icons/ の画像はテンプレートに data URI で入れておく
    template = rt.TEMPLATE.read_text(encoding="utf-8")
    icons = sorted((rt.TEMPLATE.parent / "icons").iterdir())
    assert icons
    for icon in icons:
        embedded = base64.b64encode(icon.read_bytes()).decode()
        assert f'[data-co="{icon.stem}"]' in template and embedded in template, icon.name


def test_pick_reasons_are_optional_for_existing_reports():
    data = sample()
    del data["pick_reasons"]
    assert rt.validate_data(data) == []


def test_pick_reasons_reject_unknown_ids_empty_text_and_wrong_types():
    data = sample()
    for reasons in ({"nope": "理由"}, {"s1": " "}, {"s1": 7}, ["理由"], None):
        data["pick_reasons"] = reasons
        assert any("pick_reasons" in error for error in rt.validate_data(data))


def test_pick_reasons_build_roundtrip_escapes_article_text(tmp_path):
    data = sample()
    data["pick_reasons"] = {"s1": "</script><script>alert(1)</script>"}
    src, out = tmp_path / "d.json", tmp_path / "r.html"
    src.write_text(json.dumps(data, ensure_ascii=False))
    rt.cmd_build(src, out)
    assert rt.cmd_validate(out) == []
    assert "</script><script>alert" not in out.read_text()
    assert rt.extract_data(out.read_text())["pick_reasons"] == data["pick_reasons"]


def test_build_and_validate_roundtrip(tmp_path):
    data = sample()
    data["lede"] = "</script><script>alert(1)</script>"
    src, out = tmp_path / "d.json", tmp_path / "r.html"
    src.write_text(json.dumps(data, ensure_ascii=False))
    rt.cmd_build(src, out)
    html = out.read_text()
    assert "</script><script>alert" not in html
    assert rt.cmd_validate(out) == []
    assert rt.extract_data(html)["lede"] == data["lede"]


def test_validate_rejects_changes_outside_block(tmp_path):
    out = tmp_path / "r.html"
    out.write_text(rt.TEMPLATE.read_text(encoding="utf-8").replace("<main>", "<main class=x>"))
    assert "report-data 以外の部分がテンプレートと違う" in rt.cmd_validate(out)


def test_validate_catches_bad_items():
    data = sample()
    data["posts"][0]["theme"] = "my_new_theme"
    data["posts"][1]["url"] = "javascript:alert(1)"
    data["picks"].append("nope")
    del data["blogs"][0]["fetch_status"]
    data["posts"][2]["read_min"] = 54
    errors = rt.validate_data(data)
    assert any("theme" in e for e in errors)
    assert any("https" in e for e in errors)
    assert any("nope" in e for e in errors)
    assert any("fetch_status" in e for e in errors)
    assert any("read_min" in e for e in errors)


def test_trend_counts_missing_days_as_zero(monkeypatch, tmp_path):
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "2026-10-03.json").write_text(json.dumps({"posts": [{}, {}]}))
    trend = rt.cmd_trend("2026-10-03")
    assert (
        len(trend) == 14
        and trend[-1] == {"date": "2026-10-03", "count": 2}
        and trend[0]["count"] == 0
    )


def test_build_rejects_invalid_data_without_overwriting_output(tmp_path):
    import pytest

    src, out = tmp_path / "invalid.json", tmp_path / "report.html"
    src.write_text("{}")
    out.write_text("previous report")
    with pytest.raises(SystemExit, match="検証に失敗"):
        rt.cmd_build(src, out)
    assert out.read_text() == "previous report"


def test_validate_checks_visual_shapes():
    data = sample()
    types = {p["visual"]["type"] for p in data["posts"] if p.get("visual")}
    assert "matrix" in types  # サンプルに新しい種類の例がある
    post = data["posts"][0]
    post["visual"] = {
        "type": "matrix",
        "x": {"label": "x"},
        "y": {"label": "y"},
        "items": [{"name": "A", "x": 4, "y": 1}],
    }
    data["posts"][1]["visual"] = {"type": "flow", "steps": [{"detail": "label がない"}]}
    data["posts"][3]["visual"] = {"type": "options", "items": [{"name": "A", "value": "多い"}]}
    data["posts"][5]["visual"] = {
        "type": "versus",
        "a": {"label": "A"},
        "b": {"label": "B"},
        "criteria": [{"name": "速さ", "better": "c"}],
    }
    data["github"][0]["visual"] = {"type": "stat", "value": 3, "compare": {"label": "前回"}}
    errors = rt.validate_data(data)
    for word in ("matrix", "flow", "options", "versus", "stat.compare"):
        assert any(word in e for e in errors), word


def test_validate_checks_section_summaries():
    data = sample()
    assert data["section_summaries"]["blogs"]
    data["section_summaries"] = {"blogs": 1, "other": "x"}
    assert any("section_summaries" in e for e in rt.validate_data(data))


def write_report(reports, day, data):
    data = {**data, "date": day}
    src = reports / f"{day}.json"
    src.write_text(json.dumps(data, ensure_ascii=False))
    rt.cmd_build(src, reports / f"{day}.html")


def test_carryover_takes_the_three_previous_days_only(tmp_path):
    base = {k: v for k, v in sample().items() if k != "carryover"}
    for day in ("2026-10-09", "2026-10-08", "2026-10-07", "2026-10-06"):
        write_report(tmp_path, day, base)
    carry = rt.cmd_carryover("2026-10-10", tmp_path)
    assert [c["date"] for c in carry] == ["2026-10-09", "2026-10-08", "2026-10-07"]
    assert set(carry[0]) == {"date", *rt.CARRY_SECTIONS}
    assert [p["id"] for p in carry[0]["posts"]] == [p["id"] for p in base["posts"]]


def test_carryover_does_not_carry_a_reports_own_carryover(tmp_path):
    write_report(
        tmp_path, "2026-10-03", sample()
    )  # サンプルは 2026-10-02 分の繰り越し（c1 など）を持つ
    carry = rt.cmd_carryover("2026-10-04", tmp_path)
    carried_ids = {item["id"] for section in rt.CARRY_SECTIONS for item in carry[0][section]}
    assert "c1" not in carried_ids


def test_carryover_skips_missing_days_and_invalid_items(tmp_path):
    data = {k: v for k, v in sample().items() if k != "carryover"}
    write_report(tmp_path, "2026-10-08", data)
    html = tmp_path / "2026-10-08.html"
    broken = rt.extract_data(html.read_text())
    broken["posts"][0]["theme"] = "not_a_topic"
    html.write_text(
        rt.BLOCK.sub(lambda m: m.group(1) + rt.embed(broken) + m.group(3), html.read_text())
    )
    carry = rt.cmd_carryover("2026-10-10", tmp_path)
    assert [c["date"] for c in carry] == ["2026-10-08"]
    assert broken["posts"][0]["id"] not in [p["id"] for p in carry[0]["posts"]]
    assert rt.cmd_carryover("2026-10-20", tmp_path) == []


def test_validate_checks_carryover():
    data = sample()
    assert rt.validate_data({**data, "carryover": []}) == []
    future = [{"date": data["date"], "posts": []}]
    assert any("carryover.date" in e for e in rt.validate_data({**data, "carryover": future}))
    bad = [{"date": "2026-10-01", "posts": [{**data["posts"][0], "url": "javascript:alert(1)"}]}]
    assert any(
        e.startswith("carryover 2026-10-01") for e in rt.validate_data({**data, "carryover": bad})
    )
    four = [{"date": f"2026-09-2{i}"} for i in range(4)]
    assert any("3日分まで" in e for e in rt.validate_data({**data, "carryover": four}))


def save_bookmarks(root, day, posts):
    path = root / "data" / f"{day}.json"
    path.parent.mkdir(exist_ok=True)
    data = {"date": day, "fetched_at": f"{day}T08:49:00+09:00", "posts": posts}
    path.write_text(json.dumps(data))


def bookmark(pid, label="tech"):
    return {"id": pid, "url": f"https://x.com/a/status/{pid}", "jev": {"tech_label": label}}


def test_backlog_lists_bookmarks_no_report_has_shown(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    base = {k: v for k, v in sample().items() if k not in ("carryover", "archive")}
    post = {**base["posts"][0], "id": "1", "related_ids": []}
    gone = {"source": "bookmarks", "title": "x", "tech_prob": 0.4, "url": bookmark("2")["url"]}
    empty = {**base, "picks": [], "pick_reasons": {}, "pick_audiences": {}}
    empty |= {key: [] for key in rt.CARRY_SECTIONS}
    write_report(reports, "2026-10-05", {**empty, "posts": [post], "excluded": [gone]})
    write_report(reports, "2026-10-06", {**empty, "excluded": []})  # データなしの日
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    save_bookmarks(tmp_path, "2026-10-04", [bookmark("0")])  # 最初のレポートより前
    save_bookmarks(tmp_path, "2026-10-05", [bookmark("1"), bookmark("2", "hold")])
    save_bookmarks(
        tmp_path, "2026-10-06", [bookmark("3"), bookmark("4", "excluded"), bookmark("5", "hold")]
    )
    save_bookmarks(tmp_path, "2026-10-07", [bookmark("6")])  # 当日分は posts で扱う
    got = rt.cmd_backlog("2026-10-07", reports)
    assert [(i["date"], i["post"]["id"]) for i in got["items"]] == [
        ("2026-10-06", "3"),
        ("2026-10-06", "5"),
    ]
    limited = rt.cmd_backlog("2026-10-07", reports, limit=1)
    assert limited["total"] == 2 and len(limited["items"]) == 1
    assert rt.cmd_backlog("2026-10-07", tmp_path / "none") == {"total": 0, "items": []}


def test_done_needs_items_made_after_the_last_fetch(tmp_path, monkeypatch):
    base = {k: v for k, v in sample().items() if k not in ("carryover", "archive")}
    empty = {**base, "picks": [], "pick_reasons": {}, "pick_audiences": {}}
    empty |= {key: [] for key in rt.CARRY_SECTIONS}
    day = "2026-10-07"
    assert not rt.cmd_done(day, tmp_path)
    write_report(tmp_path, day, {**empty, "generated_at": f"{day}T09:00:00+09:00"})
    empty_html = (tmp_path / f"{day}.html").read_text()
    write_report(tmp_path, day, {**base, "generated_at": f"{day}T09:00:00+09:00"})
    made_html = (tmp_path / f"{day}.html").read_text()
    write_report(tmp_path, day, {**base, "generated_at": f"{day}T07:31:00+09:00"})
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    save_bookmarks(tmp_path, day, [])
    assert not rt.cmd_done(day, tmp_path)  # 取得より前に作ったもの
    (tmp_path / f"{day}.html").write_text(empty_html)
    assert not rt.cmd_done(day, tmp_path)  # データなしのレポート
    (tmp_path / f"{day}.html").write_text(made_html)
    assert rt.cmd_done(day, tmp_path)


def test_archive_indexes_the_previous_fourteen_days(tmp_path):
    base = {k: v for k, v in sample().items() if k not in ("carryover", "archive")}
    for day in ("2026-10-19", "2026-10-06", "2026-10-05"):
        write_report(tmp_path, day, base)
    archive = rt.cmd_archive("2026-10-20", tmp_path)
    # 14日前（10/06）までは入り、15日前（10/05）は入らない。新しい日が先
    assert [a["date"] for a in archive] == ["2026-10-19", "2026-10-06"]
    rows = {row["id"]: row for row in archive[0]["items"]}
    post = base["posts"][0]
    assert rows[post["id"]] == {
        "id": post["id"],
        "source": "bookmarks",
        "title": post["title"],
        "url": post["url"],
        "theme": post["theme"],
        "label": "@" + post["handle"],
        "note": post["points"][0],
    }
    article = base["articles"][0]
    assert rows[article["id"]]["source"] == article["site"]
    assert rows[article["id"]]["note"] == article["summary"]
    assert rt.validate_archive(archive, "2026-10-20") == []


def test_archive_skips_carried_items_and_bad_rows(tmp_path):
    data = {k: v for k, v in sample().items() if k != "archive"}
    write_report(tmp_path, "2026-10-08", {**data, "carryover": []})
    html = tmp_path / "2026-10-08.html"
    broken = rt.extract_data(html.read_text())
    broken["posts"][0]["url"] = "javascript:alert(1)"
    broken["posts"][1]["theme"] = "not_a_topic"
    html.write_text(
        rt.BLOCK.sub(lambda m: m.group(1) + rt.embed(broken) + m.group(3), html.read_text())
    )
    rows = {r["id"]: r for r in rt.cmd_archive("2026-10-09", tmp_path)[0]["items"]}
    assert rows[data["posts"][0]["id"]]["url"] == ""
    assert data["posts"][1]["id"] not in rows


def test_validate_checks_archive():
    data = sample()
    assert data["archive"], "サンプルに archive がない"
    assert rt.validate_data(data) == []
    data["archive"][0]["date"] = data["date"]
    data["archive"][0]["items"][0]["url"] = "http://example.com"
    errors = rt.validate_data(data)
    assert any("archive.date" in e for e in errors)
    assert any("https://" in e for e in errors)


def test_validate_rejects_malformed_nested_data_without_raising():
    import copy

    mutations = [
        lambda d: d.update(date="2026-99-99"),
        lambda d: d.update(themes=[None]),
        lambda d: d.update(trend=[None]),
        lambda d: d.update(picks=[{}]),
        lambda d: d["posts"][0].update(points=None),
        lambda d: d["posts"][0].update(theme=[]),
        lambda d: d["posts"][0].update(id=1),
        lambda d: d["posts"][0].update(read_min=True),
        lambda d: d["posts"][0].update(visual={"type": "before_after"}),
        lambda d: d["posts"][0].update(visual={"type": "versus", "criteria": 1}),
        lambda d: d["posts"][0].update(visual={"type": "stat", "value": float("nan")}),
        lambda d: d["posts"][0].update(visual={"type": "flow", "steps": ["one"]}),
        lambda d: d["posts"][0].update(visual={"type": "options", "items": []}),
        lambda d: d.update(generated_at="invalid"),
        lambda d: d["source_status"][0].update(count=-1),
        lambda d: d["trend"][0].update(count=-1),
    ]
    for mutate in mutations:
        data = copy.deepcopy(sample())
        mutate(data)
        assert rt.validate_data(data), mutate


def test_template_topics_match_config():
    import re

    html = rt.TEMPLATE.read_text()
    block = re.search(r"var TOPICS = \[(.*?)\];", html, re.S).group(1)
    pairs = re.findall(r"\['([^']+)','([^']+)'\]", block)
    assert pairs == [(t["id"], t["name"]) for t in rt.load_topics()]


def test_saves_only_verified_summary_json(monkeypatch, tmp_path):
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    inputs = tmp_path / "data" / "sources"
    inputs.mkdir(parents=True)
    incoming, reports = tmp_path / "incoming", tmp_path / "history"
    incoming.mkdir()
    key = "0123456789ab"
    (inputs / "2026-10-04.json").write_text(
        json.dumps(
            {
                "date": "2026-10-04",
                "github": [{"article_key": key, "url": "https://github.com/a/b"}],
            }
        )
    )
    valid = {
        "key": key,
        "source": "github",
        "url": "https://github.com/a/b",
        "date": "2026-10-04",
        "title": "a/b",
        "summary": "説明",
        "theme": "devtools",
        "keywords": ["Git"],
        "extra": "捨てる",
    }
    # 設定は信頼したリポジトリのものを使う。
    monkeypatch.setattr(rt, "load_topics", lambda: [{"id": "devtools", "name": "開発ツール"}])
    (incoming / "arbitrary-name.json").write_text(json.dumps(valid))
    (incoming / "wrong-source.json").write_text(json.dumps({**valid, "source": "zenn"}))
    (incoming / "wrong-url.json").write_text(json.dumps({**valid, "url": "https://other.test"}))
    (incoming / "wrong-day.json").write_text(json.dumps({**valid, "date": "2026-10-03"}))
    (incoming / "invalid-key.json").write_text(json.dumps({**valid, "key": "../bad"}))
    (incoming / "link.json").symlink_to(incoming / "arbitrary-name.json")
    assert rt.cmd_save_summaries("2026-10-04", incoming, reports) == {"saved": 1, "skipped": 5}
    saved = json.loads((reports / "summaries" / f"{key}.json").read_text())
    assert saved["summary"] == "説明" and "extra" not in saved
    assert len(list((reports / "summaries").iterdir())) == 1


def test_enrich_saved_input_status_links_and_yesterday(tmp_path, monkeypatch):
    from scripts.lib.urls import url_key

    data = sample()
    topics = rt.load_topics()
    monkeypatch.setattr(rt, "load_topics", lambda: topics)
    monkeypatch.setattr(rt, "ROOT", tmp_path)
    root = tmp_path / "data"
    (root / "articles").mkdir(parents=True)
    (root / "sources").mkdir()
    url = data["posts"][0]["article"]["url"]
    key = url_key(url)
    data["articles"][0].update(id=key, url=url + "?utm_source=test#section")
    data["posts"][0]["article"]["url"] += "?ref=feed"
    data["picks"] = ["s1", key]
    data["pick_reasons"] = {"s1": "設計に使う", key: "詳細を確認する"}
    data["pick_audiences"] = {"s1": "開発者", key: "運用担当"}
    (root / "articles" / f"{key}.json").write_text(
        json.dumps(
            {
                "fetch_status": "partial",
                "chars": 9000,
                "text": "文" * 501,
            }
        )
    )
    # 要約に使った主な1本以外のリンクも関連づける。
    (root / f"{data['date']}.json").write_text(
        json.dumps(
            {
                "posts": [
                    {
                        "id": "s2",
                        "links": [{"url": url}],
                    }
                ]
            }
        )
    )
    for day, rank, likes in ((data["date"], 1, 40), ("2026-10-02", 3, 30)):
        (root / "sources" / f"{day}.json").write_text(
            json.dumps(
                {
                    "date": day,
                    "qiita": [{"article_key": key, "rank": rank, "likes": likes}],
                }
            )
        )
    rt.enrich_data(data)
    assert data["posts"][0]["fetch_status"] == "partial"
    assert data["posts"][0]["read_min"] == 2
    assert data["articles"][0]["read_min"] == 2
    assert data["posts"][0]["related_ids"] == [key]
    assert data["posts"][1]["related_ids"] == [key]
    assert data["articles"][0]["related_ids"] == ["s1", "s2"]
    assert data["articles"][0]["changes"] == {
        "rank": {"before": 3, "after": 1},
        "likes": {"before": 30, "after": 40},
    }
    assert "changes" not in data["articles"][1]
    assert rt.validate_data(data) == []
    # 繰り越しは参照先がなくても、項目自体を失わない。
    assert rt.item_errors("articles", data["articles"][0]) == []
    incoming, out = tmp_path / "report.json", tmp_path / "report.html"
    incoming.write_text(json.dumps(data))
    rt.cmd_build(incoming, out)
    assert json.loads(incoming.read_text()) == rt.extract_data(out.read_text())


def test_enrich_does_not_invent_missing_metrics_or_merge_distinct_urls(tmp_path, monkeypatch):
    from scripts.lib.urls import clean_url

    monkeypatch.setattr(rt, "ROOT", tmp_path)
    data = sample()
    data["posts"][0]["article"]["url"] = "https://example.com/a?page=1"
    data["articles"][0]["url"] = "https://example.com/a?page=2"
    for url in (
        "https://EXAMPLE.com/a?utm_source=x&page=1#abc",
        "https://example.com/a?ref=x&gclid=y",
        "https://example.com/a?page=2",
    ):
        assert rt.article_url(url) == clean_url(url)
    rt.enrich_data(data)
    assert data["posts"][0]["related_ids"] == []
    assert all("changes" not in p for p in data["github"] + data["articles"])
    assert data["github"][1]["fetch_status"] == "error"


def test_new_report_metadata_validation():
    data = sample()
    for audiences in ({"missing": "開発者"}, {"s1": " "}, {"s1": 1}, None):
        data["pick_audiences"] = audiences
        assert rt.validate_data(data)
    data = sample()
    for field, value in (
        ("fetch_status", "unknown"),
        ("read_min", 0),
        ("related_ids", ["missing"]),
        ("related_ids", ["s1"]),
        ("changes", {"rank": {"before": True, "after": 1}}),
    ):
        bad = sample()
        bad["posts"][0][field] = value
        assert rt.validate_data(bad)
    for field, value in (("url", "javascript:alert(1)"), ("title", ""), ("tech_prob", 2)):
        bad = sample()
        bad["excluded"][0][field] = value
        assert rt.validate_data(bad)
