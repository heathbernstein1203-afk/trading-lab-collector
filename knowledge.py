"""Knowledge collector: news, injuries, standings, company headlines, world news and big Kalshi trades.

Heath (Dec 18): don't just watch the odds; know the teams, players, stocks, companies and the
world 24/7, because the more you know a sport or a stock the better. This module runs inside
every auto-bot run (about every 30 minutes) and saves what it reads to data/knowledge/ so the
daily review can learn from it (for example: did an injury report move the Kalshi price, and how
fast; which teams are in the news; what big traders bought and whether they won).

Dec 20 (Heath: learn in depth, who the players are and how much each one matters, and what is
going on with each company): box scores and per-game injury lists for finished NBA, NFL, NHL,
college football and men's college basketball games (ESPN game summary), and the earnings
calendar with consensus and reported EPS for our stock symbols (Nasdaq's public calendar).

Read-only, public pages, no keys, no trading. Standard library only. A failure here never stops
the bot, and the whole module stops after a time budget so a slow site can't hold up a run.
"""
import csv
import datetime as dt
import hashlib
import json
import os
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import collector as col

KDIR = os.path.join(col.DATA, "knowledge")
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
ESPN_V2 = "https://site.api.espn.com/apis/v2/sports"
KALSHI_TRADES = "https://api.elections.kalshi.com/trade-api/v2/markets/trades"
GNEWS = "https://news.google.com/rss/headlines/section/topic/{topic}?hl=en-US&gl=US&ceid=US:en"
GNEWS_SEARCH = "https://news.google.com/rss/search"

NEWS_LEAGUES = {  # ESPN news feeds
    "NFL": "football/nfl", "CFB": "football/college-football", "NBA": "basketball/nba",
    "NHL": "hockey/nhl", "NCAAMB": "basketball/mens-college-basketball",
    "NCAAWB": "basketball/womens-college-basketball", "EPL": "soccer/eng.1", "UFC": "mma/ufc",
}
INJURY_LEAGUES = {"NFL": "football/nfl", "NBA": "basketball/nba", "NHL": "hockey/nhl"}
STANDING_LEAGUES = {"NFL": "football/nfl", "NBA": "basketball/nba", "NHL": "hockey/nhl", "EPL": "soccer/eng.1"}
WORLD_TOPICS = ["WORLD", "NATION", "BUSINESS", "TECHNOLOGY", "SPORTS"]
# Box scores (Dec 20, Heath: know the players, how much each one matters): pro leagues first.
BOX_LEAGUES = {"NBA": "basketball/nba", "NFL": "football/nfl", "NHL": "hockey/nhl",
               "CFB": "football/college-football", "NCAAMB": "basketball/mens-college-basketball"}
NASDAQ_EARNINGS = "https://api.nasdaq.com/api/calendar/earnings?date={date}"
NASDAQ_HDR = {**col.BROWSER_UA, "Accept": "application/json, text/plain, */*",
              "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}

NEWS_HDR = ["seen", "published", "source", "league", "id", "headline", "description", "teams", "athletes", "link"]
INJ_HDR = ["seen", "league", "team", "player", "position", "change", "status", "before", "detail"]
TRADE_HDR = ["seen", "created", "ticker", "taker_side", "count", "yes_price", "dollars", "trade_id"]
BOX_HDR = ["date", "league", "event_id", "team", "opponent", "home_away", "athlete", "athlete_id", "position",
           "group", "starter", "did_not_play", "reason", "stats"]
GAMEINJ_HDR = ["date", "league", "event_id", "team", "player", "status", "injury", "return_date"]
EARN_HDR = ["date", "symbol", "name", "time", "fiscal_quarter", "eps_forecast", "eps", "surprise_pct",
            "num_ests", "market_cap", "last_year_eps", "updated"]
EARN_RESULT_HDR = ["seen"] + EARN_HDR[:-1]

DEFAULTS = {"on": True, "budget_seconds": 150, "standings_every_hours": 12, "trade_pages": 5,
            "big_trade_dollars": 500, "stock_symbols": None, "stocks_per_run": 10,
            "remove_after_runs": 12, "box_per_run": 20, "box_seconds": 75, "earnings_every_hours": 12,
            "earnings_days_back": 3, "earnings_days_ahead": 21}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _get_text(url, timeout=20):
    """One try only: news can wait for the next run."""
    try:
        req = urllib.request.Request(url, headers=col.BROWSER_UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        print(f"knowledge: FAILED {urllib.parse.urlsplit(url).netloc}: {type(e).__name__} {getattr(e, 'code', '')}")
        col.ERRORS.append(f"{urllib.parse.urlsplit(url).netloc}: {type(e).__name__} {getattr(e, 'code', '')}".strip())
        return None


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)


def _append(path, header, rows):
    return col.append_rows(path, header, rows)


def _month(now):
    return now.strftime("%Y-%m")


# ---------- parsers (pure functions, tested offline) ----------

def parse_espn_news(js, league):
    out = []
    for a in (js or {}).get("articles", []) or []:
        teams = [c.get("description") or "" for c in a.get("categories", []) if c.get("type") == "team"]
        athletes = [c.get("description") or "" for c in a.get("categories", []) if c.get("type") == "athlete"]
        link = ((a.get("links") or {}).get("web") or {}).get("href") or ""
        out.append({"published": a.get("published") or "", "source": "ESPN", "league": league,
                    "id": f"espn-{a.get('id') or a.get('dataSourceIdentifier') or a.get('headline')}",
                    "headline": (a.get("headline") or "").strip(), "description": (a.get("description") or "").strip(),
                    "teams": "|".join(t for t in teams if t), "athletes": "|".join(x for x in athletes if x), "link": link})
    return out


def parse_rss(text, source, league):
    out = []
    try:
        root = ET.fromstring(text)
    except Exception:
        return out
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        guid = (it.findtext("guid") or it.findtext("link") or title).strip()
        out.append({"published": (it.findtext("pubDate") or "").strip(), "source": source, "league": league,
                    "id": f"{source.lower()}-{guid}", "headline": title,
                    "description": (it.findtext("description") or "").strip()[:500], "teams": "", "athletes": "",
                    "link": (it.findtext("link") or "").strip()})
    return out


def parse_injuries(js):
    """ESPN league injury feed -> {(team, player): (status, position, detail)}."""
    out = {}
    for team in (js or {}).get("injuries", []) or []:
        tname = team.get("displayName") or (team.get("team") or {}).get("displayName") or ""
        for inj in team.get("injuries", []) or []:
            ath = inj.get("athlete") or {}
            name = ath.get("displayName") or ""
            if not name:
                continue
            pos = (ath.get("position") or {}).get("abbreviation") or ""
            detail = inj.get("shortComment") or inj.get("longComment") or ""
            out[f"{tname}|{name}"] = [inj.get("status") or "", pos, detail[:300]]
    return out


def injury_changes(old, new, seen, league, missing=None, runs=2):
    """Rows for every injury added, changed or removed between two lists.

    With a `missing` dict (kept between runs), a player who drops off the feed is only logged as
    removed after `runs` runs in a row without him: ESPN's NHL feed sometimes leaves out its whole
    injured-reserve block for one run, which used to log the same 13 players as removed and
    re-added every other run (Dec 19), and on Dec 20 it dropped the block for 3-6 runs at a
    time, so the default in run() is 12 runs (about 6 hours). Players who come back after one missed run are not re-added.
    """
    rows = []
    gone = {} if missing is None else missing
    for k, (st, pos, det) in new.items():
        team, player = k.split("|", 1)
        prev = old.get(k) or (gone[k][:3] if k in gone else None)
        if prev is None:
            rows.append([seen, league, team, player, pos, "added", st, "", det])
        elif prev[0] != st:
            rows.append([seen, league, team, player, pos, "status", st, prev[0], det])
        gone.pop(k, None)
    for k, (st, pos, det) in old.items():
        if k in new:
            continue
        if missing is None:
            team, player = k.split("|", 1)
            rows.append([seen, league, team, player, pos, "removed", "", st, ""])
        else:
            gone[k] = [st, pos, det, 1]
    if missing is not None:
        for k in [k for k, v in gone.items() if k not in new and k not in old]:
            gone[k][3] += 1
            if gone[k][3] >= runs:
                team, player = k.split("|", 1)
                rows.append([seen, league, team, player, gone[k][1], "removed", "", gone[k][0], ""])
                del gone[k]
    return rows


def parse_standings(js):
    """ESPN standings -> rows of team + every stat ESPN gives (wins, losses, point diff, streak...)."""
    rows = []

    def walk(node, group):
        st = node.get("standings") or {}
        for e in st.get("entries", []) or []:
            t = e.get("team") or {}
            stats = {}
            for s in e.get("stats", []) or []:
                key = s.get("name") or s.get("abbreviation")
                if key:
                    stats[key] = s.get("displayValue") if s.get("value") is None else s.get("value")
            rows.append({"group": group, "team": t.get("abbreviation") or "", "name": t.get("displayName") or "", **stats})
        for c in node.get("children", []) or []:
            walk(c, c.get("name") or group)

    walk(js or {}, (js or {}).get("name") or "")
    return rows


def parse_trades(js, min_dollars):
    out = []
    for t in (js or {}).get("trades", []) or []:
        count = _num(t.get("count_fp")) or _num(t.get("count")) or 0
        yp = _num(t.get("yes_price_dollars"))
        if yp is None and _num(t.get("yes_price")) is not None:
            yp = _num(t.get("yes_price")) / 100.0
        if yp is None or not count:
            continue
        side = t.get("taker_side") or ""
        price = yp if side == "yes" else 1 - yp
        dollars = round(count * price, 2)
        if dollars >= min_dollars:
            out.append([t.get("created_time") or "", t.get("ticker") or "", side, count, round(yp, 4), dollars,
                        t.get("trade_id") or ""])
    return out


def parse_boxscore(js, league, event_id, date, home=""):
    """ESPN game summary -> one row per player per stat group (NBA: one group; NFL: passing,
    rushing, receiving, defensive...; NHL: forwards, defense, goalies). Stats are kept as
    LABEL=value pairs so every sport fits one file. Players who did not play are kept too
    (with ESPN's reason), because who sat matters as much as who played."""
    rows = []
    teams = [((t.get("team") or {}).get("abbreviation") or "") for t in ((js or {}).get("boxscore") or {}).get("players", []) or []]
    for t in ((js or {}).get("boxscore") or {}).get("players", []) or []:
        team = (t.get("team") or {}).get("abbreviation") or ""
        opp = next((x for x in teams if x != team), "")
        ha = "" if not home else ("home" if team == home else "away")
        for g in t.get("statistics", []) or []:
            labels = g.get("labels") or g.get("keys") or []
            group = g.get("name") or g.get("type") or ""
            for a in g.get("athletes", []) or []:
                ath = a.get("athlete") or {}
                name = ath.get("displayName") or ""
                if not name:
                    continue
                stats = ";".join(f"{l}={v}" for l, v in zip(labels, a.get("stats") or []) if v not in ("", None))
                rows.append([date, league, event_id, team, opp, ha, name, ath.get("id") or "",
                             (ath.get("position") or {}).get("abbreviation") or "", group,
                             1 if a.get("starter") else 0, 1 if a.get("didNotPlay") else 0,
                             (a.get("reason") or "") if a.get("didNotPlay") else "", stats])
    return rows


def parse_game_injuries(js, league, event_id, date):
    """Who was listed injured for one game (ESPN game summary), with injury type and return date."""
    rows = []
    for t in (js or {}).get("injuries", []) or []:
        team = (t.get("team") or {}).get("abbreviation") or ""
        for i in t.get("injuries", []) or []:
            ath = i.get("athlete") or {}
            det = i.get("details") or {}
            kind = " ".join(x for x in [det.get("side") or "", det.get("type") or "", det.get("detail") or ""] if x)
            rows.append([date, league, event_id, team, ath.get("displayName") or "", i.get("status") or "",
                         kind, det.get("returnDate") or ""])
    return rows


def parse_earnings(js, date, symbols=None):
    """Nasdaq earnings calendar for one day -> rows for our symbols (all rows if symbols is None).
    Past days carry the reported EPS and % surprise; future days carry the consensus forecast."""
    rows = []
    want = set(symbols) if symbols else None
    for r in (((js or {}).get("data") or {}).get("rows") or []):
        sym = (r.get("symbol") or "").strip().upper()
        if not sym or (want is not None and sym not in want):
            continue
        rows.append({"date": date, "symbol": sym, "name": r.get("name") or "",
                     "time": (r.get("time") or "").replace("time-", ""),
                     "fiscal_quarter": r.get("fiscalQuarterEnding") or "", "eps_forecast": r.get("epsForecast") or "",
                     "eps": r.get("eps") or "", "surprise_pct": r.get("surprise") or "",
                     "num_ests": r.get("noOfEsts") or "", "market_cap": r.get("marketCap") or "",
                     "last_year_eps": r.get("lastYearEPS") or ""})
    return rows


def finished_games(data_dir, now, leagues, done, limit):
    """Finished games (state 'post') from the bot's ESPN snapshots for today and yesterday (UTC),
    pro leagues first, skipping ones already fetched."""
    found = {}
    for day in [now - dt.timedelta(days=1), now]:
        p = os.path.join(data_dir, "espn", f"{day:%Y-%m-%d}.csv")
        if not os.path.exists(p):
            continue
        with open(p, newline="") as f:
            for r in csv.DictReader(f):
                lg, eid = r.get("league"), r.get("event_id")
                if lg in leagues and eid and r.get("state") == "post" and eid not in done:
                    found[(lg, eid)] = ((r.get("start") or "")[:10], r.get("home") or "")
    order = list(leagues)
    keys = sorted(found, key=lambda k: (order.index(k[0]), found[k][0]))
    return [(lg, eid, *found[(lg, eid)]) for lg, eid in keys[:limit]]


# ---------- collectors ----------

def _key(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12]


def _new_news(rows, seen_ids, seen):
    """seen_ids: dict of short hashes in insertion order (oldest first)."""
    fresh = []
    for r in rows:
        k = _key(r["id"])
        if k in seen_ids or not r["headline"]:
            continue
        seen_ids[k] = 1
        fresh.append([seen] + [r[h] for h in NEWS_HDR[1:]])
    return fresh


def run(now, cfg):
    d = dict(DEFAULTS, **(cfg.get("knowledge") or {}))
    if not d["on"]:
        return []
    t0 = time.time()
    out_of_time = lambda: time.time() - t0 > d["budget_seconds"]
    seen = now.isoformat(timespec="seconds")
    st_path = os.path.join(KDIR, "state.json")
    st = _load(st_path, {})
    seen_ids = dict.fromkeys(st.get("seen_ids", []), 1)
    counts = {}

    # 1) sports news (ESPN) and world/business news (Google News)
    news = []
    for lg, path in NEWS_LEAGUES.items():
        if out_of_time():
            break
        news += parse_espn_news(col.get_json(f"{ESPN}/{path}/news?limit=50", tries=1), lg)
    sports_rows = _new_news(news, seen_ids, seen)
    counts["sports_news"] = _append(os.path.join(KDIR, "sports_news", f"{_month(now)}.csv"), NEWS_HDR, sports_rows)

    world = []
    for topic in WORLD_TOPICS:
        if out_of_time():
            break
        txt = _get_text(GNEWS.format(topic=topic))
        if txt:
            world += parse_rss(txt, "GoogleNews", topic)
    counts["world_news"] = _append(os.path.join(KDIR, "world_news", f"{_month(now)}.csv"), NEWS_HDR,
                                   _new_news(world, seen_ids, seen))

    # 2) company headlines: Google News search per stock symbol, a few symbols per run in rotation
    syms = d["stock_symbols"] or col.STOCKS
    start = st.get("stock_cursor", 0) % len(syms)
    batch = (syms[start:] + syms[:start])[:d["stocks_per_run"]]
    stock_news = []
    for sym in batch:
        if out_of_time():
            break
        q = f'"{sym}" stock when:2d'
        txt = _get_text(f"{GNEWS_SEARCH}?" + urllib.parse.urlencode({"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}))
        if txt:
            stock_news += parse_rss(txt, "GoogleNews", sym)[:15]
    st["stock_cursor"] = (start + len(batch)) % len(syms)
    counts["stock_news"] = _append(os.path.join(KDIR, "stock_news", f"{_month(now)}.csv"), NEWS_HDR,
                                   _new_news(stock_news, seen_ids, seen))

    # 3) injury reports: keep the latest list and log every change with the time we first saw it
    inj_rows = []
    inj_state = st.get("injuries", {})
    for lg, path in INJURY_LEAGUES.items():
        if out_of_time():
            break
        js = col.get_json(f"{ESPN}/{path}/injuries", tries=1)
        if not js:
            continue
        new = parse_injuries(js)
        if lg in inj_state:  # first sight of a league only sets the baseline
            inj_rows += injury_changes(inj_state[lg], new, seen, lg, st.setdefault("inj_missing", {}).setdefault(lg, {}),
                                      int(d.get("remove_after_runs", 12)))
        inj_state[lg] = new
    st["injuries"] = inj_state
    counts["injury_changes"] = _append(os.path.join(KDIR, "injury_changes", f"{_month(now)}.csv"), INJ_HDR, inj_rows)

    # 4) standings and team stats, twice a day
    last = st.get("standings_at")
    if not last or (now - dt.datetime.fromisoformat(last)).total_seconds() > d["standings_every_hours"] * 3600:
        n = 0
        for lg, path in STANDING_LEAGUES.items():
            if out_of_time():
                break
            rows = parse_standings(col.get_json(f"{ESPN_V2}/{path}/standings", tries=1))
            if rows:
                keys = ["group", "team", "name"] + sorted({k for r in rows for k in r} - {"group", "team", "name"})
                p = os.path.join(KDIR, "standings", f"{lg}.csv")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=keys)
                    w.writeheader()
                    w.writerows(rows)
                n += len(rows)
        st["standings_at"] = seen
        counts["standings_teams"] = n

    # 5) big Kalshi trades since the last run (what large traders buy; the review checks who won)
    big, cursor, since = [], None, st.get("trades_since")
    newest = since
    for _ in range(d["trade_pages"]):
        if out_of_time():
            break
        q = {"limit": 1000}
        if since:
            q["min_ts"] = int(dt.datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp())
        if cursor:
            q["cursor"] = cursor
        p = col.get_json(f"{KALSHI_TRADES}?" + urllib.parse.urlencode(q), tries=2)
        if not p:
            break
        for r in parse_trades(p, d["big_trade_dollars"]):
            big.append([seen] + r)
        for t in p.get("trades", []) or []:
            c = t.get("created_time")
            if c and (not newest or c > newest):
                newest = c
        cursor = p.get("cursor")
        if not cursor:
            break
    if newest:
        st["trades_since"] = newest
    counts["big_trades"] = _append(os.path.join(KDIR, "big_trades", f"{_month(now)}.csv"), TRADE_HDR, big)

    # 6) earnings calendar and results (Nasdaq), twice a day: dates, consensus, actual EPS, surprise
    last = st.get("earnings_at")
    if not last or (now - dt.datetime.fromisoformat(last)).total_seconds() > d["earnings_every_hours"] * 3600:
        cal = st.get("earnings", {})  # "date|SYM" -> row
        fresh, ok = [], 0
        for k in range(-int(d["earnings_days_back"]), int(d["earnings_days_ahead"]) + 1):
            if out_of_time():
                break
            day = (now + dt.timedelta(days=k)).date()
            if day.weekday() >= 5:
                continue
            js = col.get_json(NASDAQ_EARNINGS.format(date=day.isoformat()), tries=1, headers=NASDAQ_HDR)
            if js is None:
                continue
            ok += 1
            for r in parse_earnings(js, day.isoformat(), syms):
                key = f"{r['date']}|{r['symbol']}"
                if r["eps"] and not (cal.get(key) or {}).get("eps"):
                    fresh.append([seen] + [r[h] for h in EARN_HDR[:-1]])
                cal[key] = {**r, "updated": seen}
        cutoff = (now - dt.timedelta(days=120)).date().isoformat()
        cal = {k: v for k, v in cal.items() if v["date"] >= cutoff}
        st["earnings"] = cal
        if ok:
            st["earnings_at"] = seen
            p = os.path.join(KDIR, "earnings", "calendar.csv")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(EARN_HDR)
                for k in sorted(cal):
                    w.writerow([cal[k].get(h, "") for h in EARN_HDR])
        counts["earnings_days"] = ok
        counts["earnings_results"] = _append(os.path.join(KDIR, "earnings", "results.csv"), EARN_RESULT_HDR, fresh)

    # 7) box scores and game injury lists for finished games: who played, how much, who sat.
    #    Each ESPN game summary is large (~1 MB), so box scores get their own time cap and run last.
    t_box = time.time()
    done = st.get("box_done", [])
    done_set = set(done)
    box_n = inj_n = 0
    for lg, eid, date, home in finished_games(col.DATA, now, BOX_LEAGUES, done_set, int(d["box_per_run"])):
        if out_of_time() or time.time() - t_box > d["box_seconds"]:
            break
        js = col.get_json(f"{ESPN}/{BOX_LEAGUES[lg]}/summary?event={eid}", tries=1)
        if not js:
            continue
        rows = parse_boxscore(js, lg, eid, date, home)
        if not rows:
            continue  # summary without a box score yet: try again next run
        month = (date or f"{now:%Y-%m}")[:7]
        box_n += _append(os.path.join(KDIR, "box_scores", lg, f"{month}.csv"), BOX_HDR, rows)
        inj_n += _append(os.path.join(KDIR, "game_injuries", f"{month}.csv"), GAMEINJ_HDR,
                         parse_game_injuries(js, lg, eid, date))
        done.append(eid)
    st["box_done"] = done[-5000:]
    counts["box_score_rows"] = box_n
    counts["game_injury_rows"] = inj_n

    st["seen_ids"] = list(seen_ids)[-15000:]
    st["last_run"] = seen
    st["last_counts"] = counts
    st["seconds"] = round(time.time() - t0, 1)
    _save(st_path, st)
    return [f"knowledge: {', '.join(f'{k} {v}' for k, v in counts.items())} ({st['seconds']}s)"]
