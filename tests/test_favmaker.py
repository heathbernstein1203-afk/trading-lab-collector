import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot

def test_fav_ok_rules():
    st = json.load(open("config.json"))["strategies"]["fav-maker"]
    assert st["min_margin"] == 0.02 and "KXNBAGAME" in st["skip_series"]
    # NBA skipped even with a big margin
    assert not bot.fav_ok(st, "KXNBAGAME-26DEC19BOSNYK", 0.90, 0.80)
    assert not bot.fav_ok(st, "E1", 0.90, 0.80, "KXNBAGAME-26DEC19BOSNYK-BOS")
    # other leagues need the sportsbook 2c+ above the limit
    assert bot.fav_ok(st, "KXNFLGAME-26DEC20SEAPHI", 0.83, 0.81)
    assert not bot.fav_ok(st, "KXNFLGAME-26DEC20SEAPHI", 0.82, 0.81)
    # no skip list and no margin: old behaviour
    assert bot.fav_ok({}, "KXNBAGAME-X", 0.81, 0.81)
