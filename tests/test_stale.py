import os, sys, json, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot

NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)


def _state(limit, side="no"):
    return {"cash": 1000.0, "peak": 1000.0, "log": [], "bets": [{
        "id": "x", "ticker": "T-ROC", "event": "T", "side": side, "strategy": "no-longshot", "qty": 43,
        "start": (NOW + dt.timedelta(hours=10)).isoformat(), "placed": NOW.isoformat(), "status": "pending",
        "limit": limit, "price": None, "cost": 0.0, "fee": 0.0, "last_seen": limit, "close": None}]}


def test_stale_limit_is_cancelled_not_filled():
    # Rockford case: NO limit 0.91, market re-priced so NO can be bought at 0.58 (YES bid 0.42)
    st = _state(0.91)
    ev = bot.manage_book(st, {"T-ROC": {"ask": 0.43, "bid": 0.42}}, NOW, 0.03)
    b = st["bets"][0]
    assert b["status"] == "cancelled" and "stale" in b["cancel_reason"]
    assert st["cash"] == 1000.0 and any("stale" in e for e in ev)


def test_normal_fill_still_fills():
    # NO ask falls to the limit (YES bid 0.09 -> NO ask 0.91): fill at the limit
    st = _state(0.91)
    bot.manage_book(st, {"T-ROC": {"ask": 0.10, "bid": 0.09}}, NOW, 0.03)
    assert st["bets"][0]["status"] == "open" and st["bets"][0]["price"] == 0.91
    # 2c through the limit is still a fill (under the 3c stale line)
    st = _state(0.91)
    bot.manage_book(st, {"T-ROC": {"ask": 0.12, "bid": 0.11}}, NOW, 0.03)
    assert st["bets"][0]["status"] == "open"


def test_stale_check_can_be_turned_off_and_config_has_it():
    st = _state(0.91)
    bot.manage_book(st, {"T-ROC": {"ask": 0.43, "bid": 0.42}}, NOW, 0)
    assert st["bets"][0]["status"] == "open"
    assert json.load(open("config.json"))["stale_limit"] == 0.03
