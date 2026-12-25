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
    monkeypatch.setattr(col, "DATA", str(tmp_path / "nodata"))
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
    monkeypatch.setattr(knowledge, "_get_text", lambda url, timeout=20, headers=None: RSS)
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


SUMMARY = {"boxscore": {"players": [
    {"team": {"abbreviation": "SA"}, "statistics": [{"labels": ["MIN", "PTS", "+/-"], "athletes": [
        {"athlete": {"displayName": "Julian Champagnie", "id": "1", "position": {"abbreviation": "F"}},
         "starter": True, "didNotPlay": False, "reason": "COACH'S DECISION", "stats": ["33", "24", "-3"]},
        {"athlete": {"displayName": "Bench Guy", "id": "2", "position": {"abbreviation": "G"}},
         "starter": False, "didNotPlay": True, "reason": "COACH'S DECISION", "stats": []}]}]},
    {"team": {"abbreviation": "NO"}, "statistics": [{"name": "passing", "labels": ["C/ATT", "YDS"], "athletes": [
        {"athlete": {"displayName": "QB One", "id": "3"}, "stats": ["18/23", "261"]}]}]}]},
    "injuries": [{"team": {"abbreviation": "NO"}, "injuries": [
        {"status": "Out", "athlete": {"displayName": "Trendon Watford"},
         "details": {"type": "Ankle", "detail": "Sprain", "side": "Right", "returnDate": "2026-12-21"}}]}]}
EARN = {"data": {"rows": [
    {"symbol": "AMZN", "name": "Amazon.com, Inc.", "time": "time-after-hours", "eps": "$1.89", "surprise": "-5.97",
     "epsForecast": "$2.01", "fiscalQuarterEnding": "Sep/2026", "noOfEsts": "14", "marketCap": "$2,805"},
    {"symbol": "LLY", "name": "Eli Lilly", "eps": "$7.48"}]}}


def test_box_and_earnings_parsers():
    rows = knowledge.parse_boxscore(SUMMARY, "NBA", "401", "2026-12-21", home="NO")
    assert rows[0][:7] == ["2026-12-21", "NBA", "401", "SA", "NO", "away", "Julian Champagnie"]
    assert rows[0][-1] == "MIN=33;PTS=24;+/-=-3" and rows[0][10] == 1 and rows[0][12] == ""
    assert rows[1][11] == 1 and rows[1][12] == "COACH'S DECISION" and rows[1][-1] == ""
    assert rows[2][3] == "NO" and rows[2][5] == "home" and rows[2][9] == "passing" and rows[2][-1] == "C/ATT=18/23;YDS=261"
    inj = knowledge.parse_game_injuries(SUMMARY, "NBA", "401", "2026-12-21")
    assert inj == [["2026-12-21", "NBA", "401", "NO", "Trendon Watford", "Out", "Right Ankle Sprain", "2026-12-21"]]
    e = knowledge.parse_earnings(EARN, "2026-10-29", ["AMZN", "NVDA"])
    assert len(e) == 1 and e[0]["eps"] == "$1.89" and e[0]["time"] == "after-hours" and e[0]["surprise_pct"] == "-5.97"
    assert len(knowledge.parse_earnings(EARN, "2026-10-29")) == 2
    assert knowledge.parse_earnings(None, "2026-10-29") == [] and knowledge.parse_boxscore({}, "NBA", "1", "d") == []


def test_box_scores_and_earnings_run(tmp_path, monkeypatch):
    kdir, ddir = tmp_path / "k", tmp_path / "d"
    monkeypatch.setattr(knowledge, "KDIR", str(kdir))
    monkeypatch.setattr(col, "DATA", str(ddir))
    os.makedirs(ddir / "espn")
    with open(ddir / "espn" / "2026-12-19.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(col.ESPN_HDR)
        base = ["2026-12-19T02:00:00Z"]
        w.writerow(base + ["NCAAMB", "900", "2026-12-18T23:00Z", "post", "A", "A", "B", "B"] + [""] * 9)
        w.writerow(base + ["NBA", "401", "2026-12-19T00:00Z", "post", "SA", "SA", "NO", "NO"] + [""] * 9)
        w.writerow(base + ["NBA", "402", "2026-12-19T03:00Z", "in", "X", "X", "Y", "Y"] + [""] * 9)
        w.writerow(base + ["EPL", "403", "2026-12-19T03:00Z", "post", "X", "X", "Y", "Y"] + [""] * 9)
    seen_urls = []

    def fake_json(url, tries=3, headers=None):
        seen_urls.append(url)
        if "/summary" in url:
            return SUMMARY
        return None

    def fake_fetch(url, headers=None, timeout=10):
        seen_urls.append(url)
        if "nasdaq" in url:
            assert headers and "Referer" in headers and timeout <= 10
            return EARN if "2026-12-18" in url else {"data": {"rows": []}}
        return None

    monkeypatch.setattr(col, "get_json", fake_json)
    monkeypatch.setattr(knowledge, "_fetch_json", fake_fetch)
    monkeypatch.setattr(knowledge, "_get_text", lambda url, timeout=20: None)
    cfg = {"knowledge": {"stock_symbols": ["AMZN", "NVDA"]}}
    knowledge.run(NOW, cfg)
    st = json.load(open(kdir / "state.json"))
    summaries = [u for u in seen_urls if "/summary" in u]
    assert "basketball/nba/summary?event=401" in summaries[0]  # pro leagues first
    assert len(summaries) == 2  # 402 still in progress, EPL not a box-score league
    assert st["last_counts"]["box_score_rows"] == 6 and st["last_counts"]["game_injury_rows"] == 2
    assert os.path.exists(kdir / "box_scores" / "NBA" / "2026-12.csv")
    assert st["last_counts"]["earnings_results"] == 1  # AMZN reported (Dec 18 is a Friday)
    with open(kdir / "earnings" / "calendar.csv") as f:
        cal = list(csv.DictReader(f))
    assert [(r["date"], r["symbol"], r["eps"]) for r in cal] == [("2026-12-18", "AMZN", "$1.89")]
    # next run: nothing fetched twice, results not logged twice
    seen_urls.clear()
    knowledge.run(NOW + dt.timedelta(minutes=30), cfg)
    st2 = json.load(open(kdir / "state.json"))
    assert not [u for u in seen_urls if "/summary" in u or "nasdaq" in u]
    assert st2["last_counts"]["box_score_rows"] == 0 and "earnings_results" not in st2["last_counts"]
    knowledge.run(NOW + dt.timedelta(hours=13), cfg)
    st3 = json.load(open(kdir / "state.json"))
    assert st3["last_counts"]["earnings_results"] == 0 and st3["last_counts"]["earnings_days"] > 0


SUBS = {"filings": {"recent": {
    "form": ["8-K", "10-Q", "8-K", "8-K", "8-K", "8-K"],
    "items": ["2.02,9.01", "", "5.02", "2.02,9.01", "2.02,9.01", "2.02,9.01"],
    "filingDate": ["2026-11-17", "2026-11-20", "2026-10-01", "2026-08-26", "2026-05-20", "2026-02-25"],
    "acceptanceDateTime": ["2026-11-17T21:20:51.000Z", "", "", "2026-08-26T12:05:00.000Z", "2026-05-20T20:21:19.000Z", ""]}}}
EPS = {"units": {"USD/shares": [
    {"start": "2025-01-27", "end": "2026-01-25", "val": 4.9, "fy": 2026, "fp": "FY", "form": "10-K", "filed": "2026-02-25"},
    {"start": "2026-01-26", "end": "2026-07-26", "val": 4.85, "fy": 2027, "fp": "Q2", "form": "10-Q", "filed": "2026-08-26"},
    {"start": "2026-07-27", "end": "2026-10-25", "val": 2.7, "fy": 2027, "fp": "Q3", "form": "10-Q", "filed": "2026-12-09"},
    {"start": "2026-07-27", "end": "2026-10-25", "val": 2.7, "fy": 2027, "fp": "Q3", "form": "10-Q", "filed": "2026-12-09"}]}}


def test_sec_parsers():
    reps = knowledge.parse_sec_reports(SUBS, "NVDA", "2026-01-01")
    assert [r["filed"] for r in reps] == ["2026-11-17", "2026-08-26", "2026-05-20", "2026-02-25"]
    assert reps[0]["session"] == "after-close" and reps[1]["session"] == "before-open"  # 4:20 PM EST, 8:05 AM EDT
    assert reps[2]["session"] == "after-close" and reps[3]["session"] == ""
    assert reps[0]["next_estimate"] == "2027-02-09"  # median gap 84 days
    eps = knowledge.parse_sec_eps(EPS, "NVDA")
    assert [(e["fp"], e["eps_diluted"]) for e in eps] == [("FY", 4.9), ("Q3", 2.7)]  # 6-month Q2 total skipped
    assert knowledge.parse_sec_reports(None, "X", "2026-01-01") == [] and knowledge.parse_sec_eps(None, "X") == []


def test_sec_run(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "KDIR", str(tmp_path / "k"))
    monkeypatch.setattr(col, "DATA", str(tmp_path / "d"))
    monkeypatch.setattr(col, "get_json", lambda url, tries=3, headers=None: None)
    monkeypatch.setattr(knowledge, "_get_text", lambda url, timeout=20, headers=None: None)
    subs = {"v": SUBS}
    calls = []

    def fake_fetch(url, headers=None, timeout=10):
        calls.append(url)
        if "company_tickers" in url:
            assert "noreply" in headers["User-Agent"]
            return {"0": {"cik_str": 1045810, "ticker": "NVDA"}, "1": {"cik_str": 884394, "ticker": "SPY"}}
        if "submissions/CIK0001045810" in url:
            return subs["v"]
        if "submissions/CIK0000884394" in url:
            return {"filings": {"recent": {"form": ["N-CSR"], "items": [""], "filingDate": ["2026-12-01"]}}}
        if "EarningsPerShareDiluted" in url:
            return EPS
        return None

    monkeypatch.setattr(knowledge, "_fetch_json", fake_fetch)
    cfg = {"knowledge": {"stock_symbols": ["NVDA", "SPY", "AAPL"]}}
    now = dt.datetime(2026, 12, 20, 12, tzinfo=dt.timezone.utc)
    knowledge.run(now, cfg)
    st = json.load(open(tmp_path / "k" / "state.json"))
    assert st["sec_cik"] == {"NVDA": 1045810, "SPY": 884394, "AAPL": 320193}  # AAPL from the built-in list
    assert st["last_counts"]["sec_symbols"] == 2 and st["last_counts"]["sec_new_reports"] == 0  # baseline
    assert st["sec"]["SPY"]["fund"] is True and st["sec"]["NVDA"]["fund"] is False
    assert not [u for u in calls if "CIK0000884394/us-gaap" in u]  # no EPS lookup for a fund
    with open(tmp_path / "k" / "earnings" / "sec_eps.csv") as f:
        assert len(list(csv.reader(f))) == 3
    # a new earnings release appears: logged once, with the latest quarter's EPS
    new = json.loads(json.dumps(SUBS))
    for k, v in [("form", "8-K"), ("items", "2.02"), ("filingDate", "2026-12-20"), ("acceptanceDateTime", "2026-12-20T13:00:00.000Z")]:
        new["filings"]["recent"][k].insert(0, v)
    subs["v"] = new
    calls.clear()
    knowledge.run(now + dt.timedelta(minutes=30), cfg)
    st2 = json.load(open(tmp_path / "k" / "state.json"))
    assert st2["last_counts"]["sec_new_reports"] == 1
    assert not [u for u in calls if "company_tickers" in u]  # ticker map cached for a week
    assert not [u for u in calls if "CIK0000884394" in u]  # fund re-checked only weekly
    with open(tmp_path / "k" / "earnings" / "sec_new_reports.csv") as f:
        rows = list(csv.reader(f))
    assert rows[1][1:5] == ["NVDA", "2026-12-20", "2026-12-20T13:00:00.000Z", "before-open"] and rows[1][6] == "2.7"
    knowledge.run(now + dt.timedelta(minutes=60), cfg)
    assert json.load(open(tmp_path / "k" / "state.json"))["last_counts"]["sec_new_reports"] == 0


def test_nasdaq_failure_backs_off(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "KDIR", str(tmp_path / "k"))
    monkeypatch.setattr(col, "DATA", str(tmp_path / "d"))
    monkeypatch.setattr(col, "get_json", lambda url, tries=3, headers=None: None)
    calls = []
    monkeypatch.setattr(knowledge, "_fetch_json", lambda url, headers=None, timeout=10: calls.append(url))
    monkeypatch.setattr(knowledge, "_get_text", lambda url, timeout=20, headers=None: None)
    cfg = {"knowledge": {"stock_symbols": ["NVDA"]}}
    knowledge.run(NOW, cfg)
    assert len([u for u in calls if "nasdaq" in u]) == 1  # stops at the first failure
    calls.clear()
    knowledge.run(NOW + dt.timedelta(hours=1), cfg)
    assert not [u for u in calls if "nasdaq" in u]
    knowledge.run(NOW + dt.timedelta(hours=6, minutes=5), cfg)
    assert len([u for u in calls if "nasdaq" in u]) == 1  # retried after 6 hours


def test_off_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "KDIR", str(tmp_path))
    assert knowledge.run(NOW, {"knowledge": {"on": False}}) == []
    assert not os.listdir(tmp_path)


def test_sec_ticker_list_blocked_uses_built_in(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "KDIR", str(tmp_path / "k"))
    monkeypatch.setattr(col, "DATA", str(tmp_path / "d"))
    monkeypatch.setattr(col, "get_json", lambda url, tries=3, headers=None: None)
    monkeypatch.setattr(knowledge, "_get_text", lambda url, timeout=20, headers=None: None)
    calls = []

    def fake_fetch(url, headers=None, timeout=10):
        calls.append(url)
        return SUBS if "submissions/CIK0001045810" in url else (EPS if "EarningsPerShare" in url else None)

    monkeypatch.setattr(knowledge, "_fetch_json", fake_fetch)
    knowledge.run(NOW, {"knowledge": {"stock_symbols": ["SPY", "NVDA"]}})
    st = json.load(open(tmp_path / "k" / "state.json"))
    assert st["sec_cik"] == {"NVDA": 1045810} and st["last_counts"]["sec_symbols"] == 1
    calls.clear()
    knowledge.run(NOW + dt.timedelta(minutes=30), {"knowledge": {"stock_symbols": ["SPY", "NVDA"]}})
    assert not [u for u in calls if "company_tickers" in u]  # blocked list is not retried every run


def test_is_quote_page():
    assert knowledge.is_quote_page("SPY Dec 2026 702.000 put (SPY261223P00702000) Stock Price, News, Quote & History - Yahoo! Finance Canada")
    assert knowledge.is_quote_page("TQQQ 261224 38.50C (TQQQ261224C38500) Stock Options Chain | Quotes & News - Moomoo")
    assert knowledge.is_quote_page("SOXL270129C00065000 Interactive Stock Chart | SOXL Jan 2027 65.000 call Stock - Yahoo Finance")
    assert knowledge.is_quote_page("Alphabet (GOOGL) Share CFD Trading - ThinkMarkets")
    assert not knowledge.is_quote_page("Strategy Soars 8% as Bitcoin Rebound Lifts Crypto Stocks - Yahoo Finance")
    assert not knowledge.is_quote_page("Treasuries Pay 5% and SCHD Yields 2.98%. Why Own the Dividend ETF? - Yahoo Finance")
    assert not knowledge.is_quote_page("Jensen Huang Just Said Nvidia's Chip Rental Plan Will \"Turn Out Fantastic\" for Shareholders.")
