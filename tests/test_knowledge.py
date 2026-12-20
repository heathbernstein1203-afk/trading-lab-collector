import csv
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collector as col
import knowledge

NOW = dt.datetime(2026, 12, 19, 3, 0, tzinfo=dt.timezone.utc)

NEWS = {"articles": [{"id": 1, "published": "2026-12-19T01:00:00Z", "headline": "Star guard out tonight",
                      "description": "Ankle", "links": {"web": {"href": "https://example.test/a"}},
                      "categories": [{"type": "team", "description": "Boston Celtics"},
                                     {"type": "athlete", "description": "Jayson Tatum"}]}]}
RSS = """<?xml version="1.0"?><rss><channel>
<item><title>NVDA beats estimates</title><link>https://example.test/n</link><guid>g1</guid>
<pubDate>Fri, 18 Dec 2026 21:00:00 GMT</pubDate><description>Record data-center sales</description></item>
</channel></rss>"""
INJ_A = {"injuries": [{"displayName": "Boston Celtics", "injuries": [
    {"status": "Day-To-Day", "shortComment": "ankle", "athlete": {"displayName": "Jayson Tatum", "position": {"abbreviation": "F"}}}]}]}
INJ_B = {"injuries": [{"displayName": "Boston Celtics", "injuries": [
    {"status": "Out", "shortComment": "ankle", "athlete": {"displayName": "Jayson Tatum", "position": {"abbreviation": "F"}}},
    {"status": "Out", "athlete": {"displayName": "Derrick White", "position": {"abbreviation": "G"}}}]}]}
STAND = {"name": "NBA", "children": [{"name": "East", "standings": {"entries": [
    {"team": {"abbreviation": "BOS", "displayName": "Boston Celtics"},
     "stats": [{"name": "wins", "value": 20}, {"name": "losses", "value": 8}, {"name": "streak", "displayValue": "W3"}]}]}}]}
TRADES = {"trades": [
    {"trade_id": "t1", "ticker": "KXNBAGAME-X-BOS", "taker_side": "yes", "count_fp": "1000.00", "yes_price_dollars": "0.6000", "created_time": "2026-12-19T02:59:00Z"},
    {"trade_id": "t2", "ticker": "KXNBAGAME-X-BOS", "taker_side": "no", "count_fp": "10.00", "yes_price_dollars": "0.6000", "created_time": "2026-12-19T02:58:00Z"},
    {"trade_id": "t3", "ticker": "KXNBAGAME-X-NYK", "taker_side": "no", "count": 2000, "yes_price": 70, "created_time": "2026-12-19T02:57:00Z"}],
    "cursor": ""}


def test_parsers():
    n = knowledge.parse_espn_news(NEWS, "NBA")
    assert n[0]["teams"] == "Boston Celtics" and n[0]["athletes"] == "Jayson Tatum" and n[0]["id"] == "espn-1"
    r = knowledge.parse_rss(RSS, "GoogleNews", "NVDA")
    assert r[0]["headline"] == "NVDA beats estimates" and r[0]["id"] == "googlenews-g1"
    assert knowledge.parse_rss("not xml", "Yahoo", "X") == []
    s = knowledge.parse_standings(STAND)
    assert s == [{"group": "East", "team": "BOS", "name": "Boston Celtics", "wins": 20, "losses": 8, "streak": "W3"}]
    t = knowledge.parse_trades(TRADES, 500)
    assert [x[1] for x in t] == ["KXNBAGAME-X-BOS", "KXNBAGAME-X-NYK"]
    assert t[0][5] == 600.0 and t[1][5] == 600.0  # NO side pays 1 - yes price


def test_injury_changes():
    a, b = knowledge.parse_injuries(INJ_A), knowledge.parse_injuries(INJ_B)
    rows = knowledge.injury_changes(a, b, "t", "NBA")
    kinds = sorted((r[3], r[5]) for r in rows)
    assert kinds == [("Derrick White", "added"), ("Jayson Tatum", "status")]
    back = knowledge.injury_changes(b, a, "t", "NBA")
    assert ("Derrick White", "removed") in [(r[3], r[5]) for r in back]


def test_injury_flap_is_not_logged():
    a, b = knowledge.parse_injuries(INJ_A), knowledge.parse_injuries(INJ_B)
    missing = {}
    # White (in B) disappears for one run and comes back: no rows at all
    assert [r[5] for r in knowledge.injury_changes(b, a, "t1", "NBA", missing)] == ["status"]
    assert "Boston Celtics|Derrick White" in missing
    rows = knowledge.injury_changes(a, b, "t2", "NBA", missing)
    assert [(r[3], r[5]) for r in rows] == [("Jayson Tatum", "status")]
    assert missing == {}
    # gone two runs in a row: logged as removed once, on the second run
    assert [r[5] for r in knowledge.injury_changes(b, a, "t3", "NBA", missing)] == ["status"]
    rows = knowledge.injury_changes(a, a, "t4", "NBA", missing)
    assert [(r[3], r[5], r[7]) for r in rows] == [("Derrick White", "removed", "Out")]
    assert missing == {}
    assert knowledge.injury_changes(a, a, "t5", "NBA", missing) == []
    # with runs=4, a 3-run gap is ignored and a 4-run gap is logged once
    m = {}
    knowledge.injury_changes(b, a, "u1", "NBA", m, runs=4)
    assert knowledge.injury_changes(a, a, "u2", "NBA", m, runs=4) == []
    assert knowledge.injury_changes(a, a, "u3", "NBA", m, runs=4) == []
    assert [(r[3], r[5]) for r in knowledge.injury_changes(a, b, "u4", "NBA", m, runs=4)] == [("Jayson Tatum", "status")]
    knowledge.injury_changes(b, a, "v1", "NBA", m, runs=4)
    for i in range(2):
        assert knowledge.injury_changes(a, a, "v", "NBA", m, runs=4) == []
    assert [r[5] for r in knowledge.injury_changes(a, a, "v4", "NBA", m, runs=4)] == ["removed"]


def test_run_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "KDIR", str(tmp_path))
    calls = {"inj": 0}

    def fake_json(url, tries=3, headers=None):
        if "/news" in url:
            return NEWS
        if "/injuries" in url:
            calls["inj"] += 1
            return INJ_A if calls["inj"] <= 3 else INJ_B
        if "/standings" in url:
            return STAND
        if "trades" in url:
            return TRADES
        return None

    monkeypatch.setattr(col, "get_json", fake_json)
    monkeypatch.setattr(knowledge, "_get_text", lambda url, timeout=20: RSS)
    cfg = {"knowledge": {"on": True}}
    ev = knowledge.run(NOW, cfg)
    assert ev and ev[0].startswith("knowledge:")
    st = json.load(open(tmp_path / "state.json"))
    assert st["last_counts"]["sports_news"] == 1  # same article from every league feed counts once
    assert st["last_counts"]["injury_changes"] == 0  # first sight only sets the baseline
    assert st["last_counts"]["big_trades"] == 2 and st["trades_since"] == "2026-12-19T02:59:00Z"
    assert os.path.exists(tmp_path / "standings" / "NBA.csv")
    # second run: no repeated news, injury changes logged, standings not refetched yet
    ev2 = knowledge.run(NOW + dt.timedelta(minutes=30), cfg)
    st2 = json.load(open(tmp_path / "state.json"))
    assert st2["last_counts"]["sports_news"] == 0 and st2["last_counts"]["stock_news"] == 0
    assert st2["last_counts"]["injury_changes"] == 6  # 2 changes x 3 leagues (same fake feed)
    assert "standings_teams" not in st2["last_counts"]
    with open(tmp_path / "injury_changes" / "2026-12.csv") as f:
        assert len(list(csv.reader(f))) == 7


def test_off_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "KDIR", str(tmp_path))
    assert knowledge.run(NOW, {"knowledge": {"on": False}}) == []
    assert not os.listdir(tmp_path)
