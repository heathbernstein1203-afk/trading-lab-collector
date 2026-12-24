import os, sys, json, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot

NOW = dt.datetime(2026, 12, 23, 17, 46, tzinfo=dt.timezone.utc)


def _cfg():
    cfg = json.load(open("config.json"))
    for k, v in cfg["strategies"].items():
        if k != "line-edge":
            v["on"] = False
    return cfg


def _market(bid, ask, fair):
    return {"KXNBAGAME-26DEC23OKCNOP-OKC": {
        "ticker": "KXNBAGAME-26DEC23OKCNOP-OKC", "event": "KXNBAGAME-26DEC23OKCNOP", "code": "OKC",
        "status": "active", "bid": bid, "ask": ask, "last": ask, "volume": 60000, "volume_24h": 60000,
        "start_dt": NOW + dt.timedelta(hours=7), "fair": fair, "league": "NBA", "team": "Oklahoma City"}}


def _state(prev=None):
    st = {"cash": 5000.0, "peak": 5000.0, "bets": [], "log": []}
    if prev is not None:
        st["prev_mids"] = {"KXNBAGAME-26DEC23OKCNOP-OKC": prev}
    return st


def test_okc_case_is_skipped_after_a_jump():
    # Zion ruled out: OKC YES mid 0.495 last run -> 0.565 now; stale DraftKings fair 0.491 says buy NO at 0.44
    new = bot.find_bets(_state(prev=0.495), _cfg(), _market(0.56, 0.57, 0.4907), NOW)
    assert not [b for b in new if b["strategy"] == "line-edge"]


def test_same_gap_without_a_jump_still_bets():
    new = bot.find_bets(_state(prev=0.565), _cfg(), _market(0.56, 0.57, 0.4907), NOW)
    assert [b for b in new if b["strategy"] == "line-edge" and b["side"] == "no"]
    # no history yet (first run after the change) also still bets
    new = bot.find_bets(_state(), _cfg(), _market(0.56, 0.57, 0.4907), NOW)
    assert [b for b in new if b["strategy"] == "line-edge"]


def test_jump_toward_our_side_does_not_block():
    m = _market(0.56, 0.57, 0.4907)["KXNBAGAME-26DEC23OKCNOP-OKC"]
    st = _state(prev=0.62)  # YES mid fell 5.5c: bad for a YES buyer, good for NO
    assert not bot.jumped_against(st, m, "no", 0.03)
    assert bot.jumped_against(st, m, "yes", 0.03)
    assert not bot.jumped_against(st, m, "yes", 0)
    assert json.load(open("config.json"))["strategies"]["line-edge"]["max_jump"] == 0.03
