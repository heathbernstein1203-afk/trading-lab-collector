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
import gzip
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib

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
# SEC EDGAR (public, keyless; SEC asks for a descriptive User-Agent with a contact address):
# earnings release dates (8-K item 2.02, with the time filed) and reported diluted EPS by quarter.
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SEC_EPS = "https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/EarningsPerShareDiluted.json"
SEC_HDR = {"User-Agent": "TradingLab research heathbernstein1203-afk@users.noreply.github.com",
           "Accept-Encoding": "gzip, deflate"}
# SEC company ids (CIK) for our stocks, from www.sec.gov/files/company_tickers.json on Dec 20. That file
# answered 403 from GitHub's servers, so these are built in; the weekly refresh only adds or updates ids.
SEC_CIK = {"AAPL": 320193, "MSFT": 789019, "NVDA": 1045810, "AMZN": 1018724, "GOOGL": 1652044, "META": 1326801,
           "TSLA": 1318605, "AMD": 2488, "AVGO": 1730168, "JPM": 19617, "COST": 909832, "NFLX": 1065280,
           "DIS": 1744489, "NKE": 320187, "PLTR": 1321655, "UBER": 1543151, "DKNG": 1883685, "SPOT": 1639920,
           "COIN": 1679788, "HOOD": 1783879, "RKLB": 1819994, "MSTR": 1050446, "SOFI": 1818874, "IONQ": 1824920,
           "AFRM": 1820953, "CVNA": 1690820, "SMCI": 1375365, "UPST": 1647639, "GME": 1326380}
NASDAQ_HDR = {**col.BROWSER_UA, "Accept-Language": "en-US,en;q=0.9", "Accept": "application/json, text/plain, */*",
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
SEC_REPORT_HDR = ["symbol", "filed", "accepted_utc", "session", "next_estimate"]
SEC_EPS_HDR = ["symbol", "period_start", "period_end", "fy", "fp", "form", "filed", "eps_diluted"]
SEC_NEW_HDR = ["seen", "symbol", "filed", "accepted_utc", "session", "latest_quarter_end", "latest_quarter_eps"]

DEFAULTS = {"on": True, "budget_seconds": 150, "standings_every_hours": 12, "trade_pages": 5,
            "big_trade_dollars": 500, "stock_symbols": None, "stocks_per_run": 10,
            "remove_after_runs": 12, "box_per_run": 20, "box_seconds": 75, "earnings_every_hours": 12,
            "earnings_days_back": 3, "earnings_days_ahead": 21, "nasdaq_timeout": 8,
            "nasdaq_retry_hours": 6, "sec_per_run": 6, "sec_seconds": 30}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _get_text(url, timeout=20, headers=None):
    """One try only: news can wait for the next run."""
    try:
        req = urllib.request.Request(url, headers=headers or col.BROWSER_UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            enc = (r.headers.get("Content-Encoding") or "").lower()
            if enc == "gzip":
                raw = gzip.decompress(raw)
            elif enc == "deflate":
                raw = zlib.decompress(raw)
            return raw.decode("utf-8", "replace")
    except Exception as e:
        print(f"knowledge: FAILED {urllib.parse.urlsplit(url).netloc}: {type(e).__name__} {getattr(e, 'code', '')}")
        col.ERRORS.append(f"{urllib.parse.urlsplit(url).netloc}: {type(e).__name__} {getattr(e, 'code', '')}".strip())
        return None


def _fetch_json(url, headers=None, timeout=10):
    """One try with a short timeout (a site that hangs must not eat the run's time budget)."""
    txt = _get_text(url, timeout=timeout, headers=headers)
    if not txt:
        return None
    try:
        return json.loads(txt)
    except ValueError:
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


QUOTE_PAGE = re.compile(r"\b(call|put)\b[^)]*\(|\b\d{6}[CP]\d|options chain|stock price, news, quote|interactive stock chart|"
                        r"stock historical prices|share cfd", re.I)


def is_quote_page(headline):
    """True for option-quote and chart pages (e.g. 'SPY Dec 2026 702.000 put (SPY261223P00702000) ...'):
    they carry no news, so stock_news skips them (Claude, 2026-12-25: 60% of December rows were these)."""
    return bool(QUOTE_PAGE.search(headline or ""))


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


def _session(accepted_utc):
    """Before the open / during / after the close, in New York time (EST/EDT by US rules)."""
    try:
        t = dt.datetime.fromisoformat(accepted_utc.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return ""
    y = t.year
    dst_start = dt.datetime(y, 3, 8 + (6 - dt.date(y, 3, 8).weekday()) % 7, 7, tzinfo=dt.timezone.utc)
    dst_end = dt.datetime(y, 11, 1 + (6 - dt.date(y, 11, 1).weekday()) % 7, 6, tzinfo=dt.timezone.utc)
    et = t - dt.timedelta(hours=4 if dst_start <= t < dst_end else 5)
    mins = et.hour * 60 + et.minute
    return "before-open" if mins < 9 * 60 + 30 else ("after-close" if mins >= 16 * 60 else "during-market")


def parse_sec_reports(js, symbol, since):
    """SEC submissions JSON -> earnings releases (8-K with item 2.02) filed on or after `since`, newest first,
    plus an estimate of the next one (last release + median gap between releases)."""
    r = (((js or {}).get("filings") or {}).get("recent")) or {}
    forms, items = r.get("form") or [], r.get("items") or []
    out = []
    for i, f in enumerate(forms):
        if f != "8-K" or "2.02" not in (items[i] if i < len(items) else "") or (r["filingDate"][i] or "") < since:
            continue
        acc = (r.get("acceptanceDateTime") or [""] * len(forms))[i] or ""
        out.append({"symbol": symbol, "filed": r["filingDate"][i], "accepted_utc": acc, "session": _session(acc)})
    out.sort(key=lambda x: x["filed"], reverse=True)
    dates = sorted({x["filed"] for x in out})
    gaps = sorted((dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days for a, b in zip(dates, dates[1:]))
    gaps = [g for g in gaps if 45 <= g <= 140]
    nxt = ""
    if out and gaps:
        nxt = (dt.date.fromisoformat(out[0]["filed"]) + dt.timedelta(days=gaps[len(gaps) // 2])).isoformat()
    for x in out:
        x["next_estimate"] = nxt
    return out


def parse_sec_eps(js, symbol, keep=8):
    """SEC companyconcept EarningsPerShareDiluted -> the latest quarterly (about 3-month) and full-year values."""
    rows, seen_keys = [], set()
    for unit, vals in (((js or {}).get("units")) or {}).items():
        for v in vals or []:
            try:
                days = (dt.date.fromisoformat(v["end"]) - dt.date.fromisoformat(v["start"])).days
            except (KeyError, ValueError, TypeError):
                continue
            if not (80 <= days <= 100 or 350 <= days <= 380) or v.get("form") not in ("10-Q", "10-K"):
                continue
            k = (v["start"], v["end"])
            if k in seen_keys:
                continue
            seen_keys.add(k)
            rows.append({"symbol": symbol, "period_start": v["start"], "period_end": v["end"], "fy": v.get("fy") or "",
                         "fp": v.get("fp") or "", "form": v.get("form") or "", "filed": v.get("filed") or "",
                         "eps_diluted": v.get("val")})
    rows.sort(key=lambda x: (x["period_end"], x["period_start"]))
    return rows[-keep:]


def _write_csv(path, header, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") for h in header])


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
            stock_news += [r for r in parse_rss(txt, "GoogleNews", sym) if not is_quote_page(r["headline"])][:15]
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
            js = _fetch_json(NASDAQ_EARNINGS.format(date=day.isoformat()), NASDAQ_HDR, d["nasdaq_timeout"])
            if js is None:
                break  # Nasdaq hangs from some cloud servers: stop at the first failure, retry later
            ok += 1
            for r in parse_earnings(js, day.isoformat(), syms):
                key = f"{r['date']}|{r['symbol']}"
                if r["eps"] and not (cal.get(key) or {}).get("eps"):
                    fresh.append([seen] + [r[h] for h in EARN_HDR[:-1]])
                cal[key] = {**r, "updated": seen}
        cutoff = (now - dt.timedelta(days=120)).date().isoformat()
        cal = {k: v for k, v in cal.items() if v["date"] >= cutoff}
        st["earnings"] = cal
        if not ok:  # try again in nasdaq_retry_hours instead of every run
            st["earnings_at"] = (now - dt.timedelta(hours=d["earnings_every_hours"] - d["nasdaq_retry_hours"])).isoformat(timespec="seconds")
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

    # 6b) SEC filings: earnings release dates (with before-open / after-close) and reported EPS,
    #     a few symbols per run in rotation; funds with no EPS are re-checked only once a week.
    t_sec = time.time()
    sec = st.get("sec", {})
    if not st.get("sec_cik_at") or (now - dt.datetime.fromisoformat(st["sec_cik_at"])).days >= 7:
        tick = _fetch_json(SEC_TICKERS, SEC_HDR, 20)
        ciks = {}
        if tick:
            ciks = {v.get("ticker"): v.get("cik_str") for v in tick.values() if isinstance(v, dict)}
        st["sec_cik"] = {s_: ciks.get(s_) or SEC_CIK.get(s_) for s_ in syms if ciks.get(s_) or SEC_CIK.get(s_)}
        st["sec_cik_at"] = seen
    cikmap = st.get("sec_cik") or {s_: SEC_CIK[s_] for s_ in syms if s_ in SEC_CIK}
    order = [s_ for s_ in syms if s_ in cikmap]
    new_reports, sec_n = [], 0
    if order:
        start = st.get("sec_cursor", 0) % len(order)
        todo = (order[start:] + order[:start])[:int(d["sec_per_run"])]
        n_done = 0
        for sym in todo:
            if out_of_time() or time.time() - t_sec > d["sec_seconds"]:
                break
            n_done += 1
            info = sec.get(sym, {})
            if info.get("fund") and info.get("checked", "") > (now - dt.timedelta(days=7)).isoformat():
                continue
            since = (now - dt.timedelta(days=730)).date().isoformat()
            subs = _fetch_json(SEC_SUBMISSIONS.format(cik=int(cikmap[sym])), SEC_HDR, 15)
            if subs is None:
                continue
            reps = parse_sec_reports(subs, sym, since)
            eps = parse_sec_eps(_fetch_json(SEC_EPS.format(cik=int(cikmap[sym])), SEC_HDR, 15), sym) if reps else []
            old = {r["filed"] for r in info.get("reports", [])}
            if info.get("reports") is not None:  # first sight of a symbol only sets the baseline
                for r in reps:
                    if r["filed"] not in old:
                        q = eps[-1] if eps else {}
                        new_reports.append([seen, sym, r["filed"], r["accepted_utc"], r["session"],
                                            q.get("period_end", ""), q.get("eps_diluted", "")])
            sec[sym] = {"reports": reps[:8], "eps": eps, "checked": seen, "fund": not reps}
            sec_n += 1
        st["sec_cursor"] = (start + n_done) % len(order)
    st["sec"] = sec
    if sec_n:
        _write_csv(os.path.join(KDIR, "earnings", "sec_reports.csv"), SEC_REPORT_HDR,
                   [r for k in sorted(sec) for r in sec[k].get("reports", [])])
        _write_csv(os.path.join(KDIR, "earnings", "sec_eps.csv"), SEC_EPS_HDR,
                   [r for k in sorted(sec) for r in sec[k].get("eps", [])])
    counts["sec_symbols"] = sec_n
    counts["sec_new_reports"] = _append(os.path.join(KDIR, "earnings", "sec_new_reports.csv"), SEC_NEW_HDR, new_reports)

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
