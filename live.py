"""Live in-game paper bets (strategy "live-ingame"), run by the auto-bot every ~27 minutes.

Heath approved moving this into the auto-bot on Dec 16. For games in progress it compares
Kalshi's price with ESPN's live win probability and buys when ESPN is at least min_edge
higher than the ask after the taker fee.

Guards (lessons from the hand-run version):
  - ESPN is read, then Kalshi, then ESPN again; both ESPN reads must clear the bar, because
    single snapshots swing play by play.
  - No bets in the last minutes or overtime, when snapshots seconds apart don't compare.
  - Skip when ESPN's number contradicts a 10+ point lead (it was once attached to the wrong team).
  - One live bet per game, ever, and none on a game the book already holds.
Paper money only. This module never places an order itself.
"""
import datetime as dt
import re
import urllib.parse

import collector as col

DEFAULTS = {"on": True, "stake": 60, "min_edge": 0.08, "lo": 0.15, "hi": 0.85, "min_volume_24h": 10000,
            "max_per_run": 5, "max_per_day": 10}
LEAGUES = ("NBA", "NFL", "CFB", "NCAAMB")  # ESPN has no live win probability for the NHL
SERIES = {"NBA": "KXNBAGAME", "NFL": "KXNFLGAME", "CFB": "KXNCAAFGAME", "NCAAMB": "KXNCAAMBGAME"}
PERIODS = {"NBA": 4, "NFL": 4, "CFB": 4, "NCAAMB": 2}
LAST_MINUTES = 3.0


def et_dates(now):
    """ESPN's scoreboard is by US Eastern date; after midnight also look at last night's games."""
    et = now - dt.timedelta(hours=5)
    return [et.date()] + ([et.date() - dt.timedelta(days=1)] if et.hour < 5 else [])


def scoreboard_url(league, d):
    extra = "&groups=80&limit=300" if league == "CFB" else ("&groups=50&limit=300" if league == "NCAAMB" else "")
    return f"https://site.api.espn.com/apis/site/v2/sports/{col.ESPN_LEAGUES[league]}/scoreboard?dates={d:%Y%m%d}{extra}"


def clock_minutes(s):
    m = re.match(r"^\s*(\d+):(\d+)", str(s or ""))
    return int(m.group(1)) + int(m.group(2)) / 60 if m else 0.0


def live_games(payload, league):
    """In-progress games with a usable ESPN win probability: {event_id: game dict}."""
    out = {}
    for e in (payload or {}).get("events", []):
        c = (e.get("competitions") or [{}])[0]
        status = e.get("status") or c.get("status") or {}
        if ((status.get("type") or {}).get("state")) != "in":
            continue
        teams = c.get("competitors") or []
        home = next((t for t in teams if t.get("homeAway") == "home"), None)
        away = next((t for t in teams if t.get("homeAway") == "away"), None)
        prob = ((((c.get("situation") or {}).get("lastPlay") or {}).get("probability")) or {}).get("homeWinPercentage")
        if not home or not away or prob is None:
            continue
        try:
            prob, sh, sa = float(prob), float(home.get("score") or 0), float(away.get("score") or 0)
        except (TypeError, ValueError):
            continue
        if not 0 < prob < 1:
            continue
        period = int(status.get("period") or 0)
        left = clock_minutes(status.get("displayClock"))
        if period > PERIODS[league] or (period == PERIODS[league] and left < LAST_MINUTES):
            continue
        if abs(sh - sa) >= 10 and (sh > sa) != (prob > 0.5):
            continue
        out[str(e.get("id"))] = {
            "league": league, "start": e.get("date"), "home_prob": prob, "score": f"{sa:.0f}-{sh:.0f}",
            "clock": (status.get("type") or {}).get("shortDetail") or "",
            "away": away["team"].get("abbreviation"), "away_name": away["team"].get("location"),
            "home": home["team"].get("abbreviation"), "home_name": home["team"].get("location")}
    return out


def fetch_live(now, leagues):
    out = {}
    for lg in leagues:
        for d in et_dates(now):
            out.update(live_games(col.get_json(scoreboard_url(lg, d)), lg))
    return out


def edge(prob, ask):
    return prob - ask - 0.07 * ask * (1 - ask)


def candidates(bot, games, markets):
    """Pair each live game with its two Kalshi markets. Returns [(market, event_id, is_home, prob)]."""
    out = []
    for gid, g in games.items():
        pool = {t: dict(m, fair=None, start_dt=None) for t, m in markets.items()
                if t.split("-")[0] == SERIES[g["league"]] and m.get("status") in ("active", "open")}
        row = dict(g, start_dt=bot.parse_time(g["start"]), fair_home=g["home_prob"], fair_away=1 - g["home_prob"])
        bot.attach_fair(pool, [row])
        hit = [m for m in pool.values() if m.get("fair") is not None]
        if len(hit) != 2:  # no match, or two games it could be: leave it alone
            continue
        # the home side is the one whose "fair" is the home probability
        home = hit[0] if bot.match_score(hit[0]["code"], hit[0]["team"], g["home"], g["home_name"]) > \
            bot.match_score(hit[0]["code"], hit[0]["team"], g["away"], g["away_name"]) else hit[1]
        for m in hit:
            out.append((m, gid, m is home, m["fair"]))
    return out


def find(bot, state, cfg, markets, now):
    d = dict(DEFAULTS, **(cfg.get("strategies", {}).get("live-ingame") or {}))
    if not d["on"] or "live-ingame" not in cfg.get("strategies", {}):
        return []
    today = et_dates(now)[0]
    mine = [b for b in state["bets"] if b["strategy"] == "live-ingame"]
    placed_today = sum(1 for b in mine if et_dates(bot.parse_time(b["placed"]))[0] == today)
    slots = min(d["max_per_run"], d["max_per_day"] - placed_today)
    if slots <= 0:
        return []
    blocked = {b["event"] for b in mine} | {b["event"] for b in state["bets"] if b["status"] in ("open", "pending")}
    present = {t.split("-")[0] for t in markets}
    games = fetch_live(now, [lg for lg in LEAGUES if SERIES[lg] in present])
    if not games:
        return []
    # first pass on the collector's prices, a little loose, only to choose which quotes to refresh
    short = [c for c in candidates(bot, games, markets) if c[0]["event"] not in blocked and c[0].get("ask") is not None
             and (c[0].get("volume_24h") or 0) >= d["min_volume_24h"] and edge(c[3], c[0]["ask"]) >= d["min_edge"] - 0.05]
    if not short:
        return []
    tickers = sorted({c[0]["ticker"] for c in short})[:50]
    p = col.get_json(col.KALSHI + "?" + urllib.parse.urlencode({"tickers": ",".join(tickers), "limit": 200})) or {}
    fresh = {m.get("ticker"): m for m in p.get("markets", [])}
    again = fetch_live(now, sorted({games[c[1]]["league"] for c in short}))
    good = []
    for m, gid, is_home, p1 in short:
        q, g2 = fresh.get(m["ticker"]), again.get(gid)
        if not q or not g2 or q.get("status") not in ("active", "open"):
            continue
        ask, bid = bot.num(q.get("yes_ask_dollars")), bot.num(q.get("yes_bid_dollars"))
        if ask is None or bid is None or not d["lo"] <= ask <= d["hi"]:
            continue
        prob = min(p1, g2["home_prob"] if is_home else 1 - g2["home_prob"])
        if edge(prob, ask) >= d["min_edge"]:
            good.append((edge(prob, ask), prob, ask, bid, m, g2))
    bank = bot.equity(state)
    mult = 0.5 if bank < state.get("peak", bank) * (1 - cfg.get("drawdown_brake", 0.2)) else 1.0
    stake = min(d["stake"] * mult, cfg["max_bet_pct"] * bank)
    new = []
    for e, prob, ask, bid, m, g in sorted(good, key=lambda x: -x[0]):
        if len(new) >= slots:
            break
        qty = int(stake // ask)
        if m["event"] in blocked or qty < 1 or bot.open_exposure(state) + qty * ask > cfg["max_open_pct"] * bank:
            continue
        b = bot.place(state, cfg, dict(m, league=g["league"]), "yes", "live-ingame", ask, qty, round(prob, 4),
                      f"Live {g['away']} @ {g['home']} {g['score']} ({g['clock']}): ESPN {prob:.3f} vs ask {ask:.2f}, "
                      f"edge {e * 100:.1f}c after fees", now)
        if b:
            blocked.add(m["event"])
            new.append(b)
    return new
