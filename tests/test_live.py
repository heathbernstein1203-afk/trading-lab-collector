"""Live in-game bets, the women's college test, demo retries and the maker fee (added Dec 16)."""
import copy
import datetime as dt
import json

import pytest

import backtest
import bot
import collector as col
import live

NOW = dt.datetime(2026, 12, 16, 2, 0, tzinfo=dt.timezone.utc)  # 9 PM ET on Dec 15
CFG = json.load(open("config.json"))
CFG["strategies"]["live-ingame"]["on"] = True  # test the rule even while it is paused in config.json


def event(prob, sa=50, sh=52, period=3, clock="6:00", state="in"):
    team = lambda ab, loc, side, sc: {"homeAway": side, "score": str(sc), "team": {"abbreviation": ab, "location": loc}}
    return {"id": "9", "date": "2026-12-16T00:30Z",
            "status": {"period": period, "displayClock": clock, "type": {"state": state, "shortDetail": clock}},
            "competitions": [{"competitors": [team("BOS", "Boston", "home", sh), team("NY", "New York", "away", sa)],
                              "situation": {"lastPlay": {"probability": {"homeWinPercentage": prob}}}}]}


def market(code, team, bid, ask, vol=50000, ev="KXNBAGAME-26DEC15NYKBOS", series="KXNBAGAME"):
    t = f"{ev}-{code}"
    return {"ticker": t, "event": ev, "team": team, "code": code, "bid": bid, "ask": ask, "volume": vol,
            "volume_24h": vol, "status": "active", "start": "2026-12-16T03:30:00Z", "expected_end": "2026-12-16T03:30:00Z",
            "start_dt": dt.datetime(2026, 12, 16, 0, 30, tzinfo=dt.timezone.utc)}


def board():
    ms = [market("BOS", "Boston", .54, .55), market("NYK", "New York", .45, .46)]
    return {m["ticker"]: m for m in ms}


def feed(monkeypatch, probs, ask=.55, **kw):
    """ESPN answers with probs in turn; Kalshi always quotes the same fresh ask."""
    left = list(probs)

    def get(url, tries=3, headers=None):
        assert url.startswith(("https://site.api.espn.com/", col.KALSHI)), url
        if "espn" in url:
            return {"events": [event(left.pop(0) if len(left) > 1 else left[0], **kw)]}
        return {"markets": [{"ticker": "KXNBAGAME-26DEC15NYKBOS-BOS", "status": "active", "yes_ask_dollars": str(ask),
                             "yes_bid_dollars": str(round(ask - .01, 2))}]}
    monkeypatch.setattr(col, "get_json", get)


def state(cash=5000.0):
    return {"cash": cash, "peak": cash, "bets": []}


def test_bets_when_both_espn_reads_clear_the_bar(monkeypatch):
    feed(monkeypatch, [.70, .68])
    st = state()
    new = live.find(bot, st, CFG, board(), NOW)
    assert [(b["ticker"][-3:], b["side"], b["price"], b["fair"]) for b in new] == [("BOS", "yes", .55, .68)]
    assert new[0]["qty"] == int(60 // .55) and new[0]["fee"] > 0 and new[0]["status"] == "open"
    assert live.find(bot, st, CFG, board(), NOW) == [], "one live bet per game"
    new[0]["status"] = "lost"
    assert live.find(bot, st, CFG, board(), NOW) == [], "not even after the first one settles"


@pytest.mark.parametrize("probs,kw", [
    ([.70, .60], {}),                                     # second read dropped
    ([.62, .62], {}),                                     # edge too small after fees
    ([.70, .70], {"period": 4, "clock": "2:30"}),         # last minutes
    ([.70, .70], {"period": 5, "clock": "4:00"}),         # overtime
    ([.70, .70], {"sa": 70, "sh": 50}),                   # number contradicts a 20-point lead
    ([.70, .70], {"state": "post"}),
])
def test_guards(monkeypatch, probs, kw):
    feed(monkeypatch, probs, **kw)
    assert live.find(bot, state(), CFG, board(), NOW) == []


def test_fresh_price_volume_and_held_games(monkeypatch):
    feed(monkeypatch, [.70], ask=.66)
    assert live.find(bot, state(), CFG, board(), NOW) == [], "the fresh ask decides, not the collector's"
    feed(monkeypatch, [.70])
    thin = {t: dict(m, volume_24h=500) for t, m in board().items()}
    assert live.find(bot, state(), CFG, thin, NOW) == []
    st = state()
    st["bets"].append({"event": "KXNBAGAME-26DEC15NYKBOS", "status": "open", "strategy": "fav-maker", "cost": 10, "fee": 0})
    assert live.find(bot, st, CFG, board(), NOW) == []


def test_away_side_and_daily_cap(monkeypatch):
    def get(url, tries=3, headers=None):
        if "espn" in url:
            return {"events": [event(.35)]}
        return {"markets": [{"ticker": "KXNBAGAME-26DEC15NYKBOS-NYK", "status": "active", "yes_ask_dollars": "0.46",
                             "yes_bid_dollars": "0.45"}]}
    monkeypatch.setattr(col, "get_json", get)
    new = live.find(bot, state(), CFG, board(), NOW)
    assert [(b["ticker"][-3:], b["fair"]) for b in new] == [("NYK", .65)]
    st = state()
    st["bets"] = [{"event": f"E{i}", "status": "won", "strategy": "live-ingame", "placed": NOW.isoformat()} for i in range(10)]
    assert live.find(bot, st, CFG, board(), NOW) == []


def test_live_bet_gets_next_price_not_a_fake_close(monkeypatch):
    feed(monkeypatch, [.70])
    st = state()
    b = live.find(bot, st, CFG, board(), NOW)[0]
    later = board()
    later[b["ticker"]].update(bid=.60, ask=.62)
    bot.manage_book(st, later, NOW + dt.timedelta(minutes=27))
    assert b["after"] == .61 and b["close"] is None


def test_wcbb_fade():
    ev = "KXNCAAWBGAME-26DEC16AAABBB"
    ms = {m["ticker"]: m for m in [market("AAA", "Alpha", .69, .71, ev=ev), market("BBB", "Beta", .29, .31, ev=ev)]}
    for m in ms.values():
        m["start_dt"] = NOW + dt.timedelta(hours=2)
    cfg = copy.deepcopy(CFG)
    st = state()
    new = bot.find_bets(st, cfg, ms, NOW)
    assert [(b["strategy"], b["side"], b["price"], b["team"]) for b in new] == [("wcbb-fade", "no", .31, "Alpha")]
    assert new[0]["cost"] <= 5
    wide = copy.deepcopy(ms)
    wide[ev + "-AAA"].update(bid=.65, ask=.75)
    assert bot.find_bets(state(), cfg, wide, NOW) == []


def test_service_unavailable_is_retried_next_run(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "DEMO_STATE", str(tmp_path / "demo.json"))
    monkeypatch.setenv("KALSHI_DEMO_KEY_ID", "x")
    bodies, down = [], [True]

    def req(method, path, body=None):
        if method == "GET":
            return {"balance": 200000}
        bodies.append(body)
        return {"error": 503, "detail": '{"error":{"code":"service_unavailable"}}'} if down[0] else {"order_id": "ok"}
    monkeypatch.setattr(bot, "demo_request", req)
    b = {"id": "1", "ticker": "T", "side": "no", "strategy": "no-longshot", "status": "pending", "limit": .95, "price": None,
         "qty": 10, "start": (NOW + dt.timedelta(hours=3)).isoformat()}
    bot.demo_mirror(CFG, [b], NOW, {"bets": [b]})
    assert len(json.load(open(bot.DEMO_STATE))["retry"]) == 1
    down[0] = False
    bot.demo_mirror(CFG, [], NOW, {"bets": [b]})
    ds = json.load(open(bot.DEMO_STATE))
    assert ds["retry"] == [] and ds["orders"][-1]["ok"] and bodies[-1]["time_in_force"] == "good_till_canceled"
    # resting limit orders are maker-only and expire at kickoff
    assert bodies[-1]["post_only"] is True
    assert bodies[-1]["expiration_time"] == int(bot.parse_time(b["start"]).timestamp())
    bot.demo_order(dict(b, strategy="live-ingame", status="open", price=.5, limit=None), 1, .5)
    assert bodies[-1]["time_in_force"] == "immediate_or_cancel"
    assert "post_only" not in bodies[-1] and "expiration_time" not in bodies[-1]


def test_backtest_bands_switch_less():
    import math
    import random
    random.seed(4)
    d0, dates, px = dt.date(2019, 1, 1), [], {s: {} for s in backtest.ALL}
    p = {s: 100.0 for s in backtest.ALL}
    for i in range(1500):
        d = (d0 + dt.timedelta(days=i)).isoformat()
        for s in backtest.ALL:
            p[s] *= math.exp(random.gauss(.0002, .012))
            px[s][d] = p[s]
    res = backtest.run_all(px)["results"]
    for k in ("spy-200day", "spy-200day-band1", "spy-200day-band2", "high-beta", "high-beta-band2"):
        assert "strategy" in res[k], (k, res[k])


def test_demo_budget_keeps_room_for_live_bets(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, "DEMO_STATE", str(tmp_path / "demo.json"))
    monkeypatch.setenv("KALSHI_DEMO_KEY_ID", "x")
    monkeypatch.setattr(bot, "demo_request", lambda m, p, b=None: {"balance": 200000} if m == "GET" else {"order_id": "ok"})
    cfg = dict(CFG, demo=dict(CFG["demo"], daily_budget=300, reserve_live=120))
    mk = lambda i, s: {"id": i, "ticker": i, "side": "yes", "strategy": s, "status": "open", "price": .5, "limit": None,
                       "qty": 1000, "start": (NOW + dt.timedelta(hours=3)).isoformat()}
    bot.demo_mirror(cfg, [mk("a", "no-longshot"), mk("b", "no-longshot"), mk("c", "live-ingame")], NOW, {"bets": []})
    assert [(o["bet"], o["qty"]) for o in json.load(open(bot.DEMO_STATE))["orders"]] == [("a", 360), ("c", 240)]
