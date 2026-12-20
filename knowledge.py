"""Knowledge collector: news, injuries, standings, company headlines, world news and big Kalshi trades.

Heath (Dec 18): don't just watch the odds; know the teams, players, stocks, companies and the
world 24/7, because the more you know a sport or a stock the better. This module runs inside
every auto-bot run (about every 30 minutes) and saves what it reads to data/knowledge/ so the
daily review can learn from it (for example: did an injury report move the Kalshi price, and how
fast; which teams are in the news; what big traders bought and whether they won).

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

NEWS_HDR = ["seen", "published", "source", "league", "id", "headline", "description", "teams", "athletes", "link"]
INJ_HDR = ["seen", "league", "team", "player", "position", "change", "status", "before", "detail"]
TRADE_HDR = ["seen", "created", "ticker", "taker_side", "count", "yes_price", "dollars", "trade_id"]

DEFAULTS = {"on": True, "budget_seconds": 150, "standings_every_hours": 12, "trade_pages": 5,
            "big_trade_dollars": 500, "stock_symbols": None, "stocks_per_run": 10,
            "remove_after_runs": 12}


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

    st["seen_ids"] = list(seen_ids)[-15000:]
    st["last_run"] = seen
    st["last_counts"] = counts
    st["seconds"] = round(time.time() - t0, 1)
    _save(st_path, st)
    return [f"knowledge: {', '.join(f'{k} {v}' for k, v in counts.items())} ({st['seconds']}s)"]
