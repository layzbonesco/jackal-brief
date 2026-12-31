#!/usr/bin/env python3
"""Jackal League daily brief v2. Read-only: never changes anything in Sleeper.

Data:  Sleeper (league, rosters, matchups, players, weekly game stats, last season's stats, projections)
       ESPN (scoreboard for tip times / live state, injuries feed)
Usage: python3 brief.py [--now 2026-10-29T20:00:00Z] [--out DIR] [--league] [--trades] [--selftest]
"""
import argparse, collections, datetime as dt, json, math, os, random, re, sys, time, unicodedata, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json")))


def merge(base, over):
    """Overlay over onto base in place; nested dicts merge key by key."""
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            merge(base[k], v)
        else:
            base[k] = v


if os.path.exists(os.path.join(HERE, "settings.json")):  # tuning dials kept in the Claude Project
    merge(CFG, json.load(open(os.path.join(HERE, "settings.json"))))
ET, NZ, UTC = ZoneInfo("America/New_York"), ZoneInfo("Pacific/Auckland"), dt.timezone.utc
BENCH_NOTE = " (only if he was starting when he played; bench games can't be locked)"  # shown when lineup.json can't tell
SLEEPER, SLEEPER2 = "https://api.sleeper.app/v1/", "https://api.sleeper.com/"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
TEAMMAP = CFG["espn_to_sleeper_team"]
WARN = []  # data problems to surface in the brief


def http(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.load(urllib.request.urlopen(req, timeout=60))
        except Exception as e:  # noqa
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"fetch failed {url}: {last}")


def soft(url, default, label):
    try:
        return http(url)
    except Exception as e:  # noqa
        WARN.append(f"{label} unavailable ({e.__class__.__name__}); continuing without it")
        return default


def cached(name, loader, max_age_h):
    d = os.path.join(HERE, CFG["cache_dir"])
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) / 3600 < max_age_h:
        return json.load(open(p))
    data = loader()
    json.dump(data, open(p, "w"))
    return data


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


# ---------------- scoring (read from the league) ----------------
def make_fp(scoring):
    def fp(st):
        st = dict(st)
        pts = st.get("pts", 0) or 0
        if "bonus_pt_40p" not in st:
            st["bonus_pt_40p"] = 1 if pts >= 40 else 0
        if "bonus_pt_50p" not in st:
            st["bonus_pt_50p"] = 1 if pts >= 50 else 0
        return sum(w * (st.get(k) or 0) for k, w in scoring.items())
    return fp


# ---------------- lock math ----------------
def _phi(z):
    return math.exp(-z * z / 2) / math.sqrt(2 * math.pi)


def _Phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def e_max(c, mu, sd, p_dnp):
    """E[max(X, c)], c >= 0, X = 0 with prob p_dnp else max(0, Normal(mu, sd))."""
    z = (c - mu) / sd
    played = c * _Phi(z) + mu * (1 - _Phi(z)) + sd * _phi(z)
    return p_dnp * c + (1 - p_dnp) * played


def pass_value(mu, sd, dnps):
    """Value of NOT locking now, given the remaining games' DNP chances in order.
    Optimal stopping: an unlocked starter's last game counts at week's end, so the last game is always "locked"."""
    v = 0.0
    for p in reversed(dnps):
        v = e_max(v, mu, sd, p)
    return v


def blend_mu(mu, proj, w):
    """PRD v11: blend the brief's per-game mean with Sleeper's per-game projection (w = Sleeper's share).
    No projection (or w 0) -> the brief's own mean."""
    if proj is None or not w or w <= 0:
        return mu
    w = min(1.0, w)
    return (1 - w) * mu + w * proj


def win_probability(entries, fixed, opp_total, n=12000, seed=7, min_gain=0.005, max_open=8, opp_entries=()):
    """Monte Carlo chance of finishing above opp_total, and the lock/pass calls that maximise it.

    entries: open starters, each dict(name, s0, mu, sd, dnps, ev_lock):
      s0       latest lockable score this week (None if there is nothing to lock yet)
      dnps     miss chance for each remaining game, in order
      ev_lock  whether the points rule (lock if s0 >= value of passing) says lock now
    fixed: points already banked (locked slots, plus forced locks with no games left).
    opp_entries: the opponent's unlocked starters (same fields); each is simulated and added to opp_total, so
    opp_total is his banked total, not his final one. PRD v15: he is simulated twice, on the points rule and passing
    on everything he can still lock (chasing when behind); every chance below uses whichever is better for him.
    A player who passes follows the points rule for his later games; his last game is always locked
    (Sleeper counts it if he's left unlocked). Every lock/pass combination is scored on the same simulated weeks,
    so differences between combinations are not noise. Ties count half."""
    rnd = random.Random(seed)

    def pass_path(e):
        d = e["dnps"]
        th = [pass_value(e["mu"], e["sd"], d[i + 1:]) for i in range(len(d))]
        out = []
        for _ in range(n):
            res = 0.0
            for i, p in enumerate(d):
                g = 0.0 if rnd.random() < p else max(0.0, rnd.gauss(e["mu"], e["sd"]))
                if i == len(d) - 1 or g >= th[i]:
                    res = g
                    break
            out.append(res)
        return out

    for e in entries:
        e["path"] = pass_path(e)
        e["pv"] = pass_value(e["mu"], e["sd"], e["dnps"])
    opp = [float(opp_total)] * n  # drawn after my paths, so adding the opponent never changes my simulated games
    for e in opp_entries:
        pv = pass_value(e["mu"], e["sd"], e["dnps"]) if e["dnps"] else 0.0
        if e["s0"] is not None and (not e["dnps"] or e["s0"] >= pv):
            opp = [o + e["s0"] for o in opp]
        elif e["dnps"]:
            opp = [o + x for o, x in zip(opp, pass_path(e))]
    opp2 = None  # the chasing opponent: drawn last, so the points-rule simulation is unchanged from before v15
    for e in opp_entries:
        if e["s0"] is not None and e["dnps"] and e["s0"] >= pass_value(e["mu"], e["sd"], e["dnps"]):
            opp2 = [o - e["s0"] + x for o, x in zip(opp2 or opp, pass_path(e))]
    choosable = sorted([e for e in entries if e["s0"] is not None], key=lambda e: abs(e["s0"] - e["pv"]))
    var, rest = choosable[:max_open], [e for e in entries if e not in choosable[:max_open]]
    base = [fixed] * n
    for e in rest:
        if e["s0"] is not None and e["ev_lock"]:
            base = [b + e["s0"] for b in base]
        else:
            base = [b + x for b, x in zip(base, e["path"])]
    for e in var:
        base = [b + x for b, x in zip(base, e["path"])]
    deltas = [[e["s0"] - x for x in e["path"]] for e in var]

    def pwin(arr, his):
        return sum(1.0 if t > o else (0.5 if t == o else 0.0) for t, o in zip(arr, his)) / n

    k = len(var)
    score, by_rule = {}, {}

    def rec(j, arr, mask):
        if j == k:
            by_rule[mask] = pwin(arr, opp)
            score[mask] = min(by_rule[mask], pwin(arr, opp2)) if opp2 else by_rule[mask]
            return
        rec(j + 1, arr, mask)
        rec(j + 1, [a + d for a, d in zip(arr, deltas[j])], mask | (1 << j))

    rec(0, base, 0)
    ev_mask = sum(1 << j for j, e in enumerate(var) if e["ev_lock"])
    top = max(score.values())
    # among combinations within simulation noise of the best, prefer the one closest to the points rule
    # (so ties never lock more players than needed)
    best_mask = min((m for m in score if score[m] >= top - 0.002), key=lambda m: (bin(m ^ ev_mask).count("1"), -score[m]))
    if score[best_mask] - score[ev_mask] < min_gain:
        best_mask = ev_mask  # not worth departing from the points rule on a gain this small
    return dict(p_ev=score[ev_mask], p_best=score[best_mask], p_all=score[(1 << k) - 1], n=n, k=k,
                opp_mean=sum(opp) / n, p_rule=by_rule[best_mask], opp_can_chase=opp2 is not None,
                calls={e["name"]: bool(best_mask >> j & 1) for j, e in enumerate(var)},
                ev={e["name"]: e["ev_lock"] for e in var}, skipped=len(choosable) - k)


# ---------- injury-note expiry (PRD v7) ----------
NUMW = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "eleven": 11, "twelve": 12}
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
LONG_NO_DECAY = ("season",)
LONG_DECAY = ("indefinitely", "extended", "expected to miss", "surgery", "weeks", "week", "months", "month")


def _num(w):
    w = w.lower()
    return int(w) if w.isdigit() else NUMW.get(w)


def note_weeks(c):
    """Upper number of weeks a note states ("two weeks", "1-2 weeks", "four to six weeks", "four months"), else None."""
    m = re.search(r"\b(\w+)(?:\s*(?:-|to)\s*(\w+))?\s+(weeks?|months?)\b", c)
    if not m:
        return None
    n = _num(m.group(2) or "") or _num(m.group(1))
    if n is None:
        return None
    return n * (4.3 if m.group(3).startswith("month") else 1)


def note_effect(comment, note_date, today, played_dates, team_done_dates, status="out"):
    """How an ESPN injury note applies today: ("apply" | "expired" | "decayed", reason).
    note_date, today: US Eastern dates. played_dates: US dates the player played (minutes > 0).
    team_done_dates: US dates of his team's finished games. status: ESPN status (lower case).
    The one-game rule only clears an Out note about missing that game (rest, illness). A Day-To-Day note, or an
    in-game exit ("won't return to Sunday's game"), means the problem carries on, so it keeps applying."""
    c = (comment or "").lower()
    status = (status or "").lower()
    if any(d > note_date for d in played_dates):
        return "expired", "he has played since"
    if any(w in c for w in LONG_NO_DECAY):
        return "apply", ""
    wk = note_weeks(c)
    if wk is not None:
        if today > note_date + dt.timedelta(days=round(wk * 7)):
            return "expired", f"the {wk:g} weeks it stated have passed"
        return "apply", ""
    long_ = any(w in c for w in LONG_DECAY)
    day = next((i for i, d in enumerate(DAYS) if d in c), None)
    in_game = any(w in c for w in ("not return", "won't return", "exited", "left the game", "left sunday", "left monday",
                                       "left tuesday", "left wednesday", "left thursday", "left friday", "left saturday"))
    if not long_ and (day is not None or "tonight" in c) and status == "out" and not in_game:
        if day is None:
            target = note_date
        else:  # the named day on or after the day before the note (notes are often posted after midnight)
            start = note_date - dt.timedelta(days=1)
            target = start + dt.timedelta(days=(day - start.weekday()) % 7)
        if target < today or (target == today and target in team_done_dates):
            return "expired", f"it was for {target.strftime('%a %d %b')}, which has been played"
        return "apply", ""
    if long_ and (today - note_date).days > 14:
        return "decayed", "over 14 days old with no return date"
    return "apply", ""


# ---------- minutes-aware values (PRD v9) ----------
def games_back(played_dates, team_dates, absence):
    """Dates he has played since his most recent run of `absence`+ team games in a row without minutes.
    None if there was no such run (or he hasn't played since it). Both lists are US dates of games already played."""
    played = set(played_dates)
    run, back, found = 0, [], False
    for d in sorted(team_dates):
        if d in played:
            if run >= absence:
                back, found = [], True
            if found:
                back.append(d)
            run = 0
        else:
            run += 1
    return back if found and back else None


def minutes_expected(mins_back, base, ratio, ramp, max_back):
    """Expected minutes next game for a player back from an absence, or None when he isn't flagged.
    Flagged while every game back is under ratio x base and he has played fewer than max_back games back.
    Expected = average of his last 3 games back + one ramp step, capped at base."""
    if not mins_back or not base or len(mins_back) >= max_back or any(m >= ratio * base for m in mins_back):
        return None
    recent = mins_back[-3:]
    return min(base, sum(recent) / len(recent) + ramp)


# ---------- PRD v10 helpers ----------
def miss_profile(team_dates, played, absence):
    """Scattered misses for one player (PRD v10): (other games, missed, second nights, missed) over his team's
    games, leaving out runs of `absence`+ missed games in a row (injuries: the injury feed covers those).
    team_dates: US dates (ISO) his team played since he joined it; played: dates he had minutes.
    A second night is a game the day after his team played."""
    ds = sorted(set(team_dates))
    skip, run = set(), []
    for d in ds:
        if d in played:
            if len(run) >= absence:
                skip.update(run)
            run = []
        else:
            run.append(d)
    if len(run) >= absence:
        skip.update(run)
    allset = set(ds)
    on = om = sn = sm = 0
    for d in ds:
        if d in skip:
            continue
        miss = d not in played
        if (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat() in allset:
            sn, sm = sn + 1, sm + miss
        else:
            on, om = on + 1, om + miss
    return on, om, sn, sm


def shrink_rate(misses, games, league_rate, k):
    """Miss rate pulled towards the league rate: (misses + k x league) / (games + k)."""
    return (misses + k * league_rate) / (games + k)


def match_lock_game(rec, games, tol=2.0):
    """The game a locks.json entry refers to (PRD v10): its "game" date when recorded, else this week's game whose
    score is closest to the recorded score, within tol. games: dicts with date and fp. None when nothing matches."""
    if rec.get("game"):
        return next((g for g in games if g["date"] == rec["game"]), None)
    s = float(rec["score"])
    near = [g for g in games if abs(g["fp"] - s) <= tol]
    return min(near, key=lambda g: (abs(g["fp"] - s), g["date"])) if near else None


def lock_window_closed(last_played, team_done_days):
    """PRD v12: the first finished team game after the player's last played game, or None. In Lock-in mode any game his
    team plays, even one he sits, ends the window to lock the game before it (Sleeper then counts that 0 as his latest)."""
    later = sorted(d for d in team_done_days if d > last_played)
    return later[0] if later else None


def missed_runs(snap_times, now, schedule, lookback_h=72, grace_min=90):
    """Scheduled runs in the last lookback_h hours that left no lineup snapshot within grace_min of their time
    (PRD v10 heartbeat). schedule: dicts(name, tz, days [Mon=0..Sun=6], hm "HH:MM"). Runs in the last grace_min
    are skipped (may still be running), and so is anything before the first snapshot on record."""
    if not snap_times:
        return []
    first = min(snap_times)
    start = max(now - dt.timedelta(hours=lookback_h), first)
    grace = dt.timedelta(minutes=grace_min)
    out = []
    for s in schedule:
        tz = ZoneInfo(s["tz"])
        h, m = (int(x) for x in s["hm"].split(":"))
        d = start.astimezone(tz).date()
        while d <= now.astimezone(tz).date():
            if d.weekday() in s["days"]:
                t = dt.datetime.combine(d, dt.time(h, m), tz)
                if start <= t <= now - grace and not any(t <= x <= t + grace for x in snap_times):
                    out.append((s["name"], t))
            d += dt.timedelta(days=1)
    return sorted(out, key=lambda x: x[1])


def opp_staleness(asof, now, max_h, played_since, benched):
    """Why the opponent's total from settings.json can no longer be trusted (PRD v10), or None when it's fresh.
    asof: when Asher gave it (None = unknown); played_since: one of his starters has played since then;
    benched: names listed as open that are now on his bench."""
    if benched:
        return "his lineup changed since (" + ", ".join(benched) + " now on his bench)"
    if asof is None:
        return "time it was given unknown"
    age = (now - asof).total_seconds() / 3600
    if age > max_h and played_since:
        return f"{age:.0f} h old and his starters have played since"
    return None


# ---------- PRD v15: return dates, playoff-week values, call history ----------
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
RECHECK = ("evaluated", "updated", "re-examined", "on-court", "practice")  # a check-up or first workout, not a return


def return_date(comment, note_date, extra_days=14):
    """When an ESPN note says an injured player is back: (date, "date" | "recheck"), or (None, None) when it gives none.
    Always the late end of what it says ("mid-to-late January" -> 31 Jan, "three to four weeks" -> four weeks).
    A re-evaluation isn't a return, so it counts as the re-check plus extra_days and is marked "recheck".
    Season-ending notes, "All-Star break" and open-ended ones give no date."""
    c = (comment or "").lower()
    if not c or not note_date or "season" in c or "remainder" in c or "all-star" in c or "indefinitely" in c:
        return None, None
    m = re.search(r"\b(early|mid|late|end of|middle of)?(?:[- ]to[- ](mid|late))?[- ]?\b(" + "|".join(x for x in MONTHS if x != "may") + r")\b(?:\s+(\d{1,2})\b)?", c)
    if m and any(w in c for w in ("return", "back", "target", "aim", "until", "debut")):
        mon = MONTHS.index(m.group(3)) + 1
        yr = note_date.year + (1 if mon < note_date.month else 0)
        last = (dt.date(yr + mon // 12, mon % 12 + 1, 1) - dt.timedelta(days=1)).day
        part = m.group(2) or m.group(1)
        day = int(m.group(4)) if m.group(4) else {"early": 10, "mid": 20, "middle of": 20}.get(part, last)
        d = dt.date(yr, mon, min(max(day, 1), last))
        if d > note_date:
            return d, "date"
    n = note_weeks(c)
    days = round(n * 7) if n is not None else None
    if days is None:
        q = re.search(r"\b(\w+)(?:\s*(?:-|to)\s*(\w+))?\s+days\b", c)
        n = (_num(q.group(2) or "") or _num(q.group(1))) if q else None
        days = n
    if days is None:
        return None, None
    if any(w in c for w in RECHECK):
        return note_date + dt.timedelta(days=days + extra_days), "recheck"
    return note_date + dt.timedelta(days=days + (7 if "at least" in c else 0)), "date"


def week_value(mu, sd, days, team_days, miss, miss2, back=None, extra=0.0):
    """Expected locked score in one fantasy week under the lock rule. days: his team's US dates that week (ISO);
    team_days: all its dates (to spot second nights); miss, miss2: his miss chance on other nights / second nights;
    back: ISO date he returns (games before it are missed); extra: chance of a new injury absence, added to each game."""
    dn = []
    for d in sorted(days):
        if back and d < back:
            continue
        second = (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat() in team_days
        dn.append(min(1.0, (miss2 if second else miss) + extra))
    return pass_value(mu, sd, dn) if dn else 0.0


def split_calls(calls, week_start, keep_weeks=2):
    """calls.json -> (weeks to keep, finished weeks to file under history/). Keeps this US week and the one before."""
    keep = {(week_start - dt.timedelta(days=7 * i)).isoformat() for i in range(keep_weeks)}
    return {k: v for k, v in calls.items() if k in keep}, {k: v for k, v in calls.items() if k not in keep}


IR_OK_TAGS = ("Out", "IR", "Sus", "DNR")


def ir_fix(bad, ir_ok_active, drop_pool, open_spots=0):
    """PRD v14: what to do for IR players who no longer qualify (Sleeper status not Out/IR/Sus/DNR).
    bad: [name] on IR who no longer qualify. ir_ok_active: [name] on the active roster who qualify (swap first).
    drop_pool: [(name, rest-of-season value)] droppable active players (outside the season-long best 9).
    open_spots: empty active-roster spots (no drop needed while there is one).
    Returns [(bad name, "open"|"swap"|"drop"|"none", other or None)]."""
    out, swaps, drops = [], list(ir_ok_active), sorted(drop_pool, key=lambda x: x[1])
    for b in bad:
        if open_spots > 0:
            open_spots -= 1
            out.append((b, "open", None))
        elif swaps:
            out.append((b, "swap", swaps.pop(0)))
        elif drops:
            out.append((b, "drop", drops.pop(0)[0]))
        else:
            out.append((b, "none", None))
    return out


def selftest():
    D_ = dt.date
    # PRD v9: minutes
    td = [f"2026-11-{d:02d}" for d in range(1, 21, 2)]  # team games on odd days
    okm = (games_back(td[:3] + td[7:], td, 3) == td[7:]  # missed 4 in a row, then 3 games back
           and games_back(td, td, 3) is None  # never missed
           and games_back(td[:5] + td[6:], td, 3) is None  # one missed game is not an absence
           and abs(minutes_expected([13.2, 14.0], 33.2, 0.75, 3, 5) - 16.6) < 0.01  # KPJ, 10 Dec
           and minutes_expected([13.2, 30.0], 33.2, 0.75, 3, 5) is None  # a full-minutes game clears the flag
           and minutes_expected([10, 10, 10, 10, 10], 33.2, 0.75, 3, 5) is None)  # 5 games back clears it
    print(f"selftest: minutes flag (absence, clear, ramp): {'OK' if okm else 'FAIL'}")
    # PRD v10: miss profile, lock matching, heartbeat, opponent staleness
    tdx = ["2026-11-01", "2026-11-02", "2026-11-04", "2026-11-05", "2026-11-07", "2026-11-09", "2026-11-10",
           "2026-11-12", "2026-11-14", "2026-11-15", "2026-11-17"]  # second nights: 02, 05, 10, 15
    pl = set(tdx) - {"2026-11-02", "2026-11-05", "2026-11-10", "2026-11-17"}  # sits 3 second nights, misses one other
    mp1 = miss_profile(tdx, pl, 3) == (7, 1, 4, 3)
    pl2 = set(tdx[:4])  # injured from 7 Nov on: the 7-game run is an absence, left out
    mp2 = miss_profile(tdx, pl2, 3) == (2, 0, 2, 0)
    mp3 = abs(shrink_rate(3, 4, 0.1, 4) - 0.425) < 1e-9
    gms = [dict(date="2026-12-08", fp=17.0), dict(date="2026-12-11", fp=25.0)]
    lk1 = (match_lock_game({"score": 25.0}, gms)["date"] == "2026-12-11"
           and match_lock_game({"score": 24.0, "game": "2026-12-08"}, gms)["fp"] == 17.0
           and match_lock_game({"score": 40.0}, gms) is None)
    UT = dt.timezone.utc
    sched = [dict(name="daily", tz="Pacific/Auckland", days=[0, 1, 2, 3, 4, 5, 6], hm="08:01"),
             dict(name="weekend evening", tz="Pacific/Auckland", days=[5, 6], hm="20:07")]
    snaps_ = [dt.datetime(2026, 12, 10, 19, 7, tzinfo=UT), dt.datetime(2026, 12, 11, 19, 8, tzinfo=UT),
              dt.datetime(2026, 12, 12, 3, 38, tzinfo=UT)]
    mr = missed_runs(snaps_, dt.datetime(2026, 12, 12, 19, 5, tzinfo=UT), sched)  # Sun 13 Dec 08:05 NZ
    hb = [(n, t.strftime("%a %H:%M")) for n, t in mr] == [("weekend evening", "Sat 20:07")]
    asof = dt.datetime(2026, 12, 11, 5, 38, tzinfo=UT)
    st = (opp_staleness(asof, asof + dt.timedelta(hours=5), 12, True, []) is None
          and opp_staleness(asof, asof + dt.timedelta(hours=22), 12, True, []) is not None
          and opp_staleness(asof, asof + dt.timedelta(hours=22), 12, False, []) is None
          and opp_staleness(None, asof, 12, False, []) is not None
          and "Ingram" in opp_staleness(asof, asof + dt.timedelta(hours=1), 12, False, ["Brandon Ingram"]))
    okv10 = mp1 and mp2 and mp3 and lk1 and hb and st
    print(f"selftest: PRD v10 (miss profile {mp1 and mp2 and mp3}, lock match {lk1}, heartbeat {hb}, opponent age {st}): "
          f"{'OK' if okv10 else 'FAIL'}")
    cases = [  # (comment, note date, today, played, team done, want[, ESPN status])
        ("George won't play in Sunday's game against the Knicks (rest).", D_(2026, 11, 22), D_(2026, 11, 24), [], set(), "expired"),
        ("George won't play in Sunday's game against the Knicks (rest).", D_(2026, 11, 22), D_(2026, 11, 22), [], set(), "apply"),
        ("Giddey (ankle) won't play in Saturday's game against the Pacers.", D_(2026, 11, 28), D_(2026, 11, 28), [], {D_(2026, 11, 28)}, "expired"),
        ("Giddey (ankle) won't play in Saturday's game against the Pacers.", D_(2026, 11, 28), D_(2026, 11, 30), [], set(), "apply", "day-to-day"),
        ("Avdija will not return to Sunday's game against the Pelicans due to a right quad contusion.", D_(2026, 11, 29),
         D_(2026, 11, 30), [], {D_(2026, 11, 29)}, "apply", "day-to-day"),
        ("Avdija will not return to Sunday's game against the Pelicans due to a right quad contusion.", D_(2026, 11, 29),
         D_(2026, 11, 30), [], {D_(2026, 11, 29)}, "apply", "out"),
        ("Duren (hamstring) will be re-evaluated in two weeks.", D_(2026, 11, 8), D_(2026, 11, 24), [], set(), "expired"),
        ("Duren (hamstring) will be re-evaluated in two weeks.", D_(2026, 11, 8), D_(2026, 11, 20), [], set(), "apply"),
        ("Wilson (hand) is expected to miss four to six weeks.", D_(2026, 11, 12), D_(2026, 12, 20), [], set(), "apply"),
        ("Out for Wednesday's game (illness).", D_(2026, 11, 24), D_(2026, 11, 26), [D_(2026, 11, 26)], set(), "expired"),
        ("Veesaar tore his ACL and is expected to miss the 2026-27 season.", D_(2026, 9, 21), D_(2026, 11, 30), [], set(), "apply"),
        ("Out indefinitely (personal reasons).", D_(2026, 11, 1), D_(2026, 11, 30), [], set(), "decayed"),
    ]
    ok0 = True
    for case in cases:
        c, nd, td, pl, tdn, want = case[:6]
        got = note_effect(c, nd, td, pl, tdn, case[6] if len(case) > 6 else "out")[0]
        if got != want:
            ok0 = False
            print(f"selftest: note '{c[:40]}' {nd}->{td}: got {got}, want {want}: FAIL")
    print(f"selftest: injury-note expiry, {len(cases)} cases: {'OK' if ok0 else 'FAIL'}")
    r = random.Random(1)
    mu, sd, p = 25.0, 7.0, 0.07
    g = lambda: 0.0 if r.random() < p else max(0.0, r.gauss(mu, sd))
    N = 200000
    last = sum(g() for _ in range(N)) / N
    sim = sum(max(g(), last) for _ in range(N)) / N
    ana = pass_value(mu, sd, [p, p])
    ok = abs(sim - ana) < 0.15
    print(f"selftest: 2 games left mu 25 sd 7 -> simulated {sim:.2f}, analytic {ana:.2f}: {'OK' if ok else 'FAIL'}")
    # win probability: one forced game vs an opponent sitting at the player's mean -> about 50%
    e = dict(name="x", s0=None, mu=20.0, sd=5.0, dnps=[0.0], ev_lock=False)
    w = win_probability([e], 0.0, 20.0, n=40000)
    ok2 = abs(w["p_best"] - 0.5) < 0.02
    print(f"selftest: win chance with one game vs the mean -> {w['p_best']:.3f} (want about 0.5): {'OK' if ok2 else 'FAIL'}")
    # a lockable 30 against an opponent on 29 with 2 weak games left: locking must beat passing
    e = dict(name="y", s0=30.0, mu=12.0, sd=4.0, dnps=[0.05, 0.05], ev_lock=True)
    w = win_probability([e], 0.0, 29.0, n=20000)
    ok3 = w["calls"]["y"] and w["p_best"] > 0.99
    print(f"selftest: lock a 30 vs 29 with weak games left -> lock={w['calls']['y']}, win {w['p_best']:.3f}: {'OK' if ok3 else 'FAIL'}")
    # opponent with an open starter: my 120 banked vs his 100 + one game of mean 20 -> about 50%, and his
    # open game must lower my chance compared with treating his 100 as final
    e = dict(name="o", s0=None, mu=20.0, sd=5.0, dnps=[0.0])
    w = win_probability([], 120.0, 100.0, n=40000, opp_entries=[e])
    ok4 = abs(w["p_best"] - 0.5) < 0.02 and abs(w["opp_mean"] - 120.0) < 0.3
    print(f"selftest: opponent open starter -> win {w['p_best']:.3f} (want about 0.5), his expected final {w['opp_mean']:.1f}: "
          f"{'OK' if ok4 else 'FAIL'}")
    # PRD v11: Sleeper projection blend
    okb = (abs(blend_mu(20.0, 30.0, 0.5) - 25.0) < 1e-9  # 50/50
           and blend_mu(20.0, None, 0.5) == 20.0  # no projection -> brief's own
           and blend_mu(20.0, 30.0, 0) == 20.0  # dial off
           and abs(blend_mu(20.0, 30.0, 1.5) - 30.0) < 1e-9)  # dial capped at 1
    print(f"selftest: Sleeper projection blend (50/50, missing, off, cap): {'OK' if okb else 'FAIL'}")
    # PRD v12: lock window closes when his team plays without him (Davis, 31.0 Tue 22 Dec, sat Wed 23 Dec)
    okw = (lock_window_closed("2026-12-22", ["2026-12-21", "2026-12-22", "2026-12-23"]) == "2026-12-23"
           and lock_window_closed("2026-12-23", ["2026-12-21", "2026-12-23"]) is None
           and lock_window_closed("2026-12-22", []) is None)
    print(f"selftest: lock window closes on a team game he sat: {'OK' if okw else 'FAIL'}")
    # PRD v14: a DTD player on IR needs a swap (if an Out player is active) or the lowest rest-of-season drop
    oki = (ir_fix(["Curry"], [], [("Reed", 16.8), ("KPJ", 15.8)]) == [("Curry", "drop", "KPJ")]
           and ir_fix(["Curry"], ["Davis"], [("KPJ", 15.8)]) == [("Curry", "swap", "Davis")]
           and ir_fix(["A", "B"], [], [("X", 10.0)]) == [("A", "drop", "X"), ("B", "none", None)]
           and ir_fix([], [], [("X", 1.0)]) == []
           and ir_fix(["Curry"], ["Davis"], [("KPJ", 15.8)], open_spots=1) == [("Curry", "open", None)]
           and "DTD" not in IR_OK_TAGS and None not in IR_OK_TAGS)
    print(f"selftest: IR player who no longer qualifies -> swap or lowest drop: {'OK' if oki else 'FAIL'}")
    # PRD v15: return dates (real ESPN notes, 1 Jan 2027), playoff-week values, call history, a chasing opponent
    okr = (return_date("Edwards (knee) is aiming for a mid-to-late January return", D_(2026, 12, 24)) == (D_(2027, 1, 31), "date")
           and return_date("Cunningham (knee) has progressed to on-court basketball activity, and his status will be updated in two weeks.",
                           D_(2026, 12, 26)) == (D_(2027, 1, 23), "recheck")
           and return_date("Kuminga is expected to miss three to four weeks", D_(2026, 12, 28)) == (D_(2027, 1, 25), "date")
           and return_date("he'll be re-evaluated in 7-10 days", D_(2026, 12, 28)) == (D_(2027, 1, 21), "recheck")
           and return_date("He may return in two weeks", D_(2026, 12, 20)) == (D_(2027, 1, 3), "date")
           and return_date("Expected back January 15", D_(2026, 12, 20)) == (D_(2027, 1, 15), "date")
           and all(return_date(c, D_(2026, 12, 19)) == (None, None) for c in (
               "sidelined until at least the All-Star break", "will miss the remainder of the season", "is without a timetable for a return",
               "expected to miss several weeks", "has been ruled out for Tuesday's game", "")))
    print(f"selftest: return dates from injury notes: {'OK' if okr else 'FAIL'}")
    wd = {"2027-03-15", "2027-03-17", "2027-03-18"}
    full = week_value(30, 8, wd, wd, 0.05, 0.05)
    okp = (abs(full - pass_value(30, 8, [0.05] * 3)) < 1e-9 and week_value(30, 8, wd, wd, 0.05, 0.6) < full
           and abs(week_value(30, 8, wd, wd, 0.05, 0.05, back="2027-03-18") - pass_value(30, 8, [0.05])) < 1e-9
           and week_value(30, 8, wd, wd, 0.05, 0.05, back="2027-04-01") == 0.0)
    print(f"selftest: playoff-week value (second nights, return date): {'OK' if okp else 'FAIL'}")
    kp, dn_ = split_calls({"2026-12-28": 1, "2026-12-21": 2, "2026-12-14": 3}, D_(2026, 12, 28))
    okh = kp == {"2026-12-28": 1, "2026-12-21": 2} and dn_ == {"2026-12-14": 3}
    print(f"selftest: finished weeks go to history: {'OK' if okh else 'FAIL'}")
    his = [dict(name="X", s0=26.0, mu=25.0, sd=8.0, dnps=[0.05])]
    ch = win_probability([], 270.0, 235.0, n=4000, opp_entries=his)
    far = win_probability([], 270.0, 235.0, n=4000, opp_entries=[dict(his[0], s0=15.0)])
    okc = ch["p_rule"] == 1.0 and 0.8 < ch["p_best"] < 0.95 and ch["opp_can_chase"] and not far["opp_can_chase"] and far["p_rule"] == far["p_best"]
    print(f"selftest: a trailing opponent chases: {'OK' if okc else 'FAIL'}")
    return okv10 and okm and ok0 and ok and ok2 and ok3 and ok4 and okb and okw and oki and okr and okp and okh and okc


# ---------------- lineup assignment (Hungarian, min cost) ----------------
def assign(cost):
    n, m = len(cost), len(cost[0])
    INF = 10 ** 12
    u, v, p, way = [0] * (n + 1), [0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [INF] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    return {p[j] - 1: j - 1 for j in range(1, m + 1) if p[j]}


ELIG = {"PG": {"PG"}, "SG": {"SG"}, "G": {"PG", "SG"}, "SF": {"SF"}, "PF": {"PF"}, "F": {"SF", "PF"}, "C": {"C"}}


def best_lineup(slots, players):
    """players: dicts with pos and val (val may be a dict slot->value or a float). Returns (total, {slot_i: player_i})."""
    if not slots or not players:
        return 0.0, {}
    BIG = 10 ** 9
    pad = max(0, len(slots) - len(players))
    cost = []
    for s in slots:
        row = []
        for p in players:
            ok = s == "UTIL" or bool(ELIG.get(s, set()) & set(p["pos"]))
            row.append(-int(p["val"] * 100) if ok else BIG)
        row += [0] * pad  # empty slot
        cost.append(row)
    a = assign(cost)
    total, out = 0.0, {}
    for i, j in a.items():
        if j < len(players) and cost[i][j] < BIG:
            total += players[j]["val"]
            out[i] = j
    return total, out


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--now")
    ap.add_argument("--league", action="store_true")
    ap.add_argument("--trades", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--bot-check", nargs=2, metavar=("SIDE_A", "SIDE_B"),
                    help='the trade bot replica on one trade: names joined with "+", e.g. "Paul George+Donovan Clingan" "Alperen Sengun"')
    ap.add_argument("--review", nargs="?", const="last", help="scorecard for a past week (Monday US date, default last week)")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    args = ap.parse_args()
    if args.selftest:
        sys.exit(0 if selftest() else 1)
    now = dt.datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else dt.datetime.now(UTC)
    os.makedirs(args.out, exist_ok=True)
    L = CFG["league_id"]

    # ---- Sleeper league
    state = http(SLEEPER + "state/nba")
    week, season = state["week"], str(state.get("season") or CFG["season"])
    league = http(SLEEPER + f"league/{L}")
    rosters = http(SLEEPER + f"league/{L}/rosters")
    users = {u["user_id"]: u["display_name"] for u in http(SLEEPER + f"league/{L}/users")}
    matchups = http(SLEEPER + f"league/{L}/matchups/{week}")
    P = cached("players.json", lambda: http(SLEEPER + "players/nba"), 20)
    scoring = {k: v for k, v in league["scoring_settings"].items() if v}
    fp = make_fp(scoring)
    owner = {r["roster_id"]: users.get(r["owner_id"], "?") for r in rosters}
    mine = next(r for r in rosters if owner[r["roster_id"]] == CFG["my_display_name"])
    rostered = {pid: r["roster_id"] for r in rosters for pid in (r["players"] or []) + (r.get("reserve") or [])}
    slots = [s for s in league["roster_positions"] if s not in ("BN", "IR")]

    # ---- waivers (PRD v6): a dropped player sits on waivers for waiver_clear_days. Sleeper transactions give the
    # drop time; a drop inside a waiver claim counts from when the claim was processed (status_updated).
    clear_days = (league.get("settings") or {}).get("waiver_clear_days", 2)
    dropped_at = {}  # pid -> latest drop time (UTC) at or before now
    for w in sorted({max(1, week - 1), week}):
        tx = soft(SLEEPER + f"league/{L}/transactions/{w}", None, f"Sleeper transactions week {w}")
        if tx is None:
            WARN.append("waiver status falls back to 'his team played today' only")
            continue
        for t in tx:
            if t.get("status") != "complete" or not t.get("drops"):
                continue
            at = dt.datetime.fromtimestamp((t.get("status_updated") or t.get("created") or 0) / 1000, UTC)
            if at > now:  # replays with --now ignore later drops
                continue
            for pid in t["drops"]:
                if pid not in dropped_at or at > dropped_at[pid]:
                    dropped_at[pid] = at
    my_wpos = (mine.get("settings") or {}).get("waiver_position")

    # ---- week window (Mon-Sun US Eastern)
    now_et = now.astimezone(ET)
    wk_start = (now_et - dt.timedelta(days=now_et.weekday())).date()
    wk_end = wk_start + dt.timedelta(days=6)
    wk_days = [(wk_start + dt.timedelta(days=i)).isoformat() for i in range(7)]
    week_close = dt.datetime.combine(wk_end, dt.time(23, 59), ET)

    # ---- schedule (ESPN), current week only
    events = []
    for day in wk_days:
        sb = soft(ESPN + "scoreboard?dates=" + day.replace("-", ""), {"events": []}, f"ESPN scoreboard {day}")
        for e in sb.get("events", []):
            comp = e["competitions"][0]
            state_, done_ = e["status"]["type"]["state"], e["status"]["type"]["completed"]
            if args.now:  # replays (PRD v10): each game as it stood at --now (assume about 2.5 h per game)
                t0_ = dt.datetime.strptime(e["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)
                done_ = t0_ + dt.timedelta(hours=2.5) <= now
                state_ = "post" if done_ else ("in" if t0_ <= now else "pre")
            events.append(dict(day=day, start=e["date"], state=state_, done=done_,
                               teams=[TEAMMAP.get(c["team"]["abbreviation"], c["team"]["abbreviation"]) for c in comp["competitors"]]))

    def tip(iso):
        return dt.datetime.strptime(iso, "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)

    future = collections.defaultdict(list)  # team -> games not finished (live first), in order
    live = set()
    for e in sorted(events, key=lambda e: e["start"]):
        if e["done"]:
            continue
        for t in e["teams"]:
            if e["state"] == "in" or tip(e["start"]) <= now:
                live.add(t)
            future[t].append(e)

    # before the first game of the US week (Monday-evening and Tuesday-morning NZ runs): week-ahead section and
    # week-start win mode (PRD v7). With no schedule data, assume the week has started (the safe side).
    week_started = not events or any(e["state"] != "pre" or e["done"] or tip(e["start"]) <= now for e in events)

    def nz(iso_or_dt):
        t = tip(iso_or_dt) if isinstance(iso_or_dt, str) else iso_or_dt
        return t.astimezone(NZ).strftime("%a %H:%M")

    # ---- game logs (Sleeper weekly stats; one call per week, keyed by Sleeper player id)
    glog = collections.defaultdict(list)
    done_pairs = {(t, e["day"]) for e in events if e["done"] for t in e["teams"]}
    wk_dates = collections.defaultdict(set)  # Sleeper week -> US dates in it (scheduled games included)
    for w in range(1, week + 2):
        rows = soft(SLEEPER2 + f"stats/nba/{season}/{w}?season_type=regular", [], f"Sleeper stats week {w}")
        for r in rows:
            if r.get("date"):
                wk_dates[w].add(r["date"])
            st = r.get("stats") or {}
            if not st or not r.get("date"):
                continue
            if args.now and not (r["date"] < now_et.date().isoformat() or (r.get("team"), r["date"]) in done_pairs):
                continue  # replays (PRD v10): no games after --now
            glog[r["player_id"]].append(dict(date=r["date"], min=st.get("min", 0) or 0, fp=round(fp(st), 2), team=r.get("team")))
    for pid in glog:
        glog[pid].sort(key=lambda g: g["date"])
    team_dates = collections.defaultdict(set)  # PRD v9: US dates each team has played (anyone with minutes)
    for gs in glog.values():
        for g in gs:
            if g["min"] > 0 and g.get("team"):
                team_dates[g["team"]].add(g["date"])
    # Sleeper's state week can lag the calendar for a few hours after the week closes (the Monday-evening NZ run):
    # if this US week's days belong to Sleeper's next week, use that week's matchups (PRD v7)
    # (Sleeper's stats feed has no rows for a week that hasn't started, so the test is: every game in Sleeper's
    # week was before this US week began. A merged All-Star week could trip this; the brief then warns.)
    if wk_dates[week] and max(wk_dates[week]) < wk_days[0]:
        week += 1
        matchups = soft(SLEEPER + f"league/{L}/matchups/{week}", [], f"Sleeper matchups week {week}")
        WARN.append(f"Sleeper still shows last week; using week {week} matchups (the new week hasn't started)")

    # ---- prior: last season's per-game FP, else this season's projection, else a flat baseline
    prior, last_fpg, last_min = {}, {}, {}  # last_fpg: real last-season FP/game only (never a projection), for display
    last = soft(SLEEPER2 + f"stats/nba/{int(season) - 1}?season_type=regular", [], "Sleeper last-season stats")
    for r in last:
        st = r.get("stats") or {}
        gp = st.get("gp") or 0
        if gp >= CFG["prior_min_gp"]:
            prior[r["player_id"]] = last_fpg[r["player_id"]] = fp(st) / gp
            if st.get("sp"):
                last_min[r["player_id"]] = st["sp"] / 60 / gp  # PRD v9 baseline minutes
    proj = soft(SLEEPER + f"projections/nba/regular/{season}", {}, "Sleeper projections")
    for pid, st in proj.items():
        if pid not in prior and st and st.get("pts"):
            prior[pid] = fp(st) / (st.get("gp") or 1)

    # ---- PRD v11: Sleeper's per-game projections for this US week, blended into model() ("week" and "ros")
    # Each player's Sleeper figure = average of his projections for this week's games still to come (else all of them).
    sproj = {}
    if CFG.get("sleeper_proj_weight", 0) > 0:
        rows_p = soft(SLEEPER2 + f"projections/nba/{season}/{week}?season_type=regular", [], "Sleeper game projections")
        by_ = collections.defaultdict(dict)
        for r in rows_p:
            st = r.get("stats") or {}
            if r.get("date") in wk_days and st and (st.get("gp") or 0) > 0:
                by_[r["player_id"]][r["date"]] = fp(st)
        today_s = now_et.date().isoformat()
        for pid_, d_ in by_.items():
            vals = [v for k_, v in d_.items() if k_ >= today_s] or list(d_.values())
            sproj[pid_] = sum(vals) / len(vals)
        if rows_p and not sproj:
            WARN.append("Sleeper game projections had no rows for this week: values use the brief's own model only")

    def model_raw(pid):
        xs = [g["fp"] for g in glog.get(pid, []) if g["min"] > 0]
        pm = prior.get(pid, CFG["baseline_fp"])
        k = CFG["prior_weight_games"]
        mu = (k * pm + sum(xs)) / (k + len(xs))
        sd0 = max(CFG["min_sd"], CFG["sd_ratio"] * pm)
        ss = k * sd0 ** 2 + sum((x - mu) ** 2 for x in xs)
        sd = max(CFG["min_sd"], math.sqrt(ss / (k + len(xs))))
        return mu, sd, len(xs), pm

    mins_cache = {}

    def mins_info(pid):
        """PRD v9: expected minutes for a player back from an absence (or with a manual "minutes" override).
        None when his value needs no minutes adjustment."""
        if pid in mins_cache:
            return mins_cache[pid]
        info = None
        gl_ = [g for g in glog.get(pid, []) if g["min"] > 0]
        o = OV.get(nm(pid)) or {}
        ov_min = o.get("minutes") if (o.get("minutes") and (not o.get("minutes_until") or now.isoformat() < o["minutes_until"])) else None
        team = P.get(pid, {}).get("team")
        back = games_back([g["date"] for g in gl_], team_dates.get(team, set()), CFG.get("minutes_absence_games", 3)) if gl_ else None
        before = [g["min"] for g in gl_ if not back or g["date"] < back[0]]
        base = last_min.get(pid) or (sum(before) / len(before) if before else None)
        if base:
            if ov_min:
                exp = min(base, float(ov_min))
                info = dict(exp=exp, base=base, recent=None, source="override", note=o.get("note", ""))
            elif back:
                mb = [g["min"] for g in gl_ if g["date"] in set(back)]
                exp = minutes_expected(mb, base, CFG.get("minutes_flag_ratio", 0.75), CFG.get("minutes_ramp", 3),
                                       CFG.get("minutes_max_games_back", 5))
                if exp is not None:
                    info = dict(exp=exp, base=base, recent=sum(mb[-3:]) / len(mb[-3:]), games_back=len(mb), source="flag")
        mins_cache[pid] = info
        return info

    def model(pid, mode="week"):
        """mode "week": this week's value (minutes-adjusted); "ros": rest of season (halfway back to normal minutes);
        "raw": unadjusted (the trade-bot replica, which must match the real bot).
        PRD v11: "week" and "ros" then blend in Sleeper's projection (the minutes adjustment applies to the brief's
        part only; "raw" never blends). "own" (PRD v15): "ros" before that blend, so trades can blend in Sleeper's
        projections for the weeks they're about instead of this week's."""
        mu, sd, n, pm = model_raw(pid)
        if mode == "raw":
            return mu, sd, n, pm
        mi = mins_info(pid)
        mu2, sd2 = mu, sd
        if mi:
            gl_ = [g for g in glog.get(pid, []) if g["min"] > 0]
            k = CFG["prior_weight_games"]
            fpm = (k * pm + sum(g["fp"] for g in gl_)) / (k * mi["base"] + sum(g["min"] for g in gl_))  # FP per minute, blended
            m = mi["exp"] if mode == "week" else (mi["exp"] + mi["base"]) / 2
            mu2 = fpm * m
            sd2 = max(CFG["min_sd"], sd * mu2 / mu) if mu > 0 else sd
        if mode == "own":
            return mu2, sd2, n, pm
        return blend_mu(mu2, sproj.get(pid), CFG.get("sleeper_proj_weight", 0)), sd2, n, pm

    # ---- injuries: ESPN feed + Sleeper status + manual overrides
    espn_raw = {}  # every note as ESPN has it (the trade bot's band uses these, as the bot does)
    for t in soft(ESPN + "injuries", {"injuries": []}, "ESPN injuries feed").get("injuries", []):
        for i in t.get("injuries", []):
            nm_ = (i.get("athlete") or {}).get("displayName")
            if nm_:
                iso = i.get("date") or ""
                try:
                    d_et = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET).date()
                except ValueError:
                    d_et = None
                espn_raw[norm(nm_)] = dict(status=i.get("status"), date=iso[:10], comment=i.get("shortComment") or "", d_et=d_et)
    today_d = now_et.date()
    team_done = collections.defaultdict(set)
    for e in events:
        if e["done"]:
            for t in e["teams"]:
                team_done[t].add(dt.date.fromisoformat(e["day"]))
    stale_notes = {}  # player name -> why his ESPN note no longer applies (or was decayed)

    def espn_note(name, team, played):
        """The ESPN note as it applies today (PRD v7): None once it has expired; marked decayed when old and open-ended."""
        e = espn_raw.get(norm(name))
        if not e or not e["d_et"]:
            return e
        eff, why = note_effect(e["comment"], e["d_et"], today_d, played, team_done.get(team, set()), e["status"])
        if eff == "apply":
            return e
        stale_notes[name] = f"ESPN note of {e['d_et'].strftime('%d %b')} {'ignored' if eff == 'expired' else 'downgraded to 60%'}: {why}"
        return None if eff == "expired" else dict(e, decayed=True)
    OV = json.load(open(os.path.join(HERE, "overrides.json"))) if os.path.exists(os.path.join(HERE, "overrides.json")) else {}
    D = CFG["dnp"]

    def nm(pid):
        p = P.get(pid, {})
        return f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()

    eff_cache = {}

    def espn_eff(pid):
        if pid not in eff_cache:
            played = [dt.date.fromisoformat(g["date"]) for g in glog.get(pid, []) if g["min"] > 0]
            eff_cache[pid] = espn_note(nm(pid), P.get(pid, {}).get("team"), played)
        return eff_cache[pid]

    def inj_info(pid):
        e = espn_eff(pid)
        return dict(sleeper=P.get(pid, {}).get("injury_status"), body=P.get(pid, {}).get("injury_body_part"),
                    espn=e, override=OV.get(nm(pid)))

    def dnp_list(pid, games):
        o = OV.get(nm(pid)) or {}
        e = espn_eff(pid)
        sl = P.get(pid, {}).get("injury_status")
        out = []
        for idx, g in enumerate(games):
            if o.get("out_until") and g["start"] < o["out_until"]:
                out.append(1.0)
                continue
            if "dnp" in o:
                out.append(o["dnp"])
                continue
            if e and e.get("decayed"):
                out.append(D["out_later"])
            elif e:
                st, c = (e["status"] or "").lower(), e["comment"].lower()
                if sl == "IR" or st == "out" and any(w in c for w in D["long_words"]):
                    out.append(D["out_long"])
                elif st == "out":
                    out.append(D["out_next"] if idx == 0 else D["out_later"])
                elif st in D["espn"]:
                    out.append(D["espn"][st] if idx == 0 else D["espn"][st] / 2)
                else:
                    out.append(D["default"])
            elif sl:
                v = D["sleeper"].get(sl, D["default"])
                out.append(v if idx == 0 or v >= 1 else max(D["default"], v / 2))
            else:
                out.append(D["default"])
        if MISS_ON and "dnp" not in o:  # PRD v10: his own miss rate is the floor under the injury chance
            out = [max(p, game_miss(pid, g)) for p, g in zip(out, games)]
        return out

    def ros_dnp(pid):
        """Long-run miss chance per game, for rest-of-season values (trades, stashes). Uses only notes that describe
        a long absence; a single-game Out or day-to-day tag counts as the default."""
        o = OV.get(nm(pid)) or {}
        if "dnp" in o:
            return o["dnp"]
        e = espn_eff(pid) or {}
        c = (e.get("comment") or "").lower() if not e.get("decayed") else ""
        sl = P.get(pid, {}).get("injury_status")
        if sl in ("IR", "Sus") or any(w in c for w in ("season", "surgery", "indefinitely", "extended", "expected to miss")):
            return D["out_long"]
        if "weeks" in c or "week" in c:
            return 0.5
        return ros_miss(pid) if MISS_ON else D["default"]

    # ---- missed games (PRD v10): his own miss rate outside injury absences, overall and on back-to-back second
    # nights, pulled towards the league rate. Only games before today (US) count, so --now replays don't look ahead.
    MISS_ON = bool(CFG.get("miss_model"))
    miss_k, miss_abs = CFG.get("miss_shrink_games", 4), CFG.get("miss_absence_games", 3)
    done_before = now_et.date().isoformat()
    team_sched = collections.defaultdict(set)  # team -> US dates with a game (played, or scheduled this week)
    for t_, ds_ in team_dates.items():
        team_sched[t_] |= {d for d in ds_ if d < done_before}
    for e in events:
        for t_ in e["teams"]:
            team_sched[t_].add(e["day"])
    prof_cache = {}

    def miss_prof(pid):
        """(other games, missed, second nights, missed) since he joined his current team, or None."""
        if pid not in prof_cache:
            team = P.get(pid, {}).get("team")
            gl_ = [g for g in glog.get(pid, []) if g["date"] < done_before and g["min"] > 0]
            joined = [g["date"] for g in gl_ if g.get("team") == team]
            if not team or not joined:
                prof_cache[pid] = None
            else:
                tds = [d for d in team_dates.get(team, ()) if min(joined) <= d < done_before]
                prof_cache[pid] = miss_profile(tds, {g["date"] for g in gl_}, miss_abs)
        return prof_cache[pid]

    lg_ = [0, 0, 0, 0]
    for pid_ in {p for r in rosters for p in (r["players"] or []) if p in P}:
        pr_ = miss_prof(pid_)
        if pr_:
            lg_ = [a + b for a, b in zip(lg_, pr_)]
    L_other = lg_[1] / lg_[0] if lg_[0] else D["default"]
    L_sn = lg_[3] / lg_[2] if lg_[2] else L_other
    L_share = lg_[2] / (lg_[0] + lg_[2]) if lg_[0] + lg_[2] else 0.0

    def miss_rates(pid):
        pr = miss_prof(pid)
        if not pr:
            return L_other, L_sn
        return shrink_rate(pr[1], pr[0], L_other, miss_k), shrink_rate(pr[3], pr[2], L_sn, miss_k)

    def second_night(team, day):
        return (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat() in team_sched.get(team, ())

    def game_miss(pid, g):
        o_, s_ = miss_rates(pid)
        return max(D["default"], s_ if second_night(P.get(pid, {}).get("team"), g["day"]) else o_)

    def ros_miss(pid):
        o_, s_ = miss_rates(pid)
        pr = miss_prof(pid)
        share = pr[2] / (pr[0] + pr[2]) if pr and pr[0] + pr[2] else L_share
        return max(D["default"], (1 - share) * o_ + share * s_)

    def miss_tag(pid, games):
        """Lock-table note when his own miss rate drives the next game's chance (15%+)."""
        if not MISS_ON or not games:
            return ""
        x = game_miss(pid, games[0])
        if x < 0.15:
            return ""
        return (f"2nd night, sits {x:.0%}" if second_night(P.get(pid, {}).get("team"), games[0]["day"])
                else f"misses {x:.0%} of games")

    # ---- per-player valuation
    def team_of(pid):
        return P.get(pid, {}).get("team")

    def player(pid, starter=False, check_slot=None):
        team = team_of(pid)
        games = [g for g in future.get(team, []) if g["day"] <= wk_end.isoformat()]
        mu, sd, n, pm = model(pid)
        dnps = dnp_list(pid, games)
        pv = pass_value(mu, sd, dnps) if games else 0.0
        wk = [g for g in glog.get(pid, []) if g["date"] in wk_days]
        lockable = wk[-1] if (starter and wk and team not in live) else None
        expired = None
        if lockable:  # PRD v12: his team has played since without him -> that game can no longer be locked
            sat = lock_window_closed(lockable["date"], [d for (t, d) in done_pairs if t == team and d in wk_days])
            if sat:
                lockable, expired = None, dict(wk[-1], sat=sat)
        slot_seen, bench_game = None, None
        if check_slot is None:
            check_slot = pid in (mine["players"] or [])  # snapshots only know my lineup
        if lockable and check_slot:
            slot_seen, why_seen = slot_status(pid, lockable)
            if slot_seen == "bench":
                lockable, bench_game = None, dict(wk[-1], why=why_seen)
        val = max(lockable["fp"], pv) if lockable else pv
        return dict(pid=pid, name=nm(pid), team=team, pos=P.get(pid, {}).get("fantasy_positions") or [],
                    mu=mu, sd=sd, gp=n, prior=pm, games=games, dnps=dnps, pass_value=pv, lock=lockable, val=val,
                    slot_seen=slot_seen, bench_game=bench_game, expired=expired, miss_tag=miss_tag(pid, games),
                    live=team in live, next_tip=nz(games[0]["start"]) if games else None,
                    next_utc=games[0]["start"] if games else "9999", inj=inj_info(pid))

    # ---- lineup snapshots: only a game played in a starting slot can be locked, and Sleeper keeps no slot history,
    # so every run records who was starting (and which teams were live). lineup.json lives in the Project.
    lj_path = os.path.join(HERE, "lineup.json")
    LJ = json.load(open(lj_path)) if os.path.exists(lj_path) else {}
    snaps = [s for s in LJ.get("snapshots", []) if dt.datetime.fromisoformat(s["t"]) > now - dt.timedelta(days=9)]
    answers = LJ.get("answers", {})  # Asher's answers: {"<name>": {"<US date>": "start" | "bench"}}

    def slot_status(pid, g):
        """'start', 'bench' or None (unknown) for the slot pid was in when he played game g, with a reason."""
        a = answers.get(nm(pid), {}).get(g["date"])
        if a in ("start", "bench"):
            return a, "you said so"
        ev = next((e for e in events if e["day"] == g["date"] and g.get("team") in e["teams"]), None)
        if not ev:
            return None, "game not found in the schedule"
        t0 = tip(ev["start"])
        seen = [(dt.datetime.fromisoformat(s["t"]), s) for s in snaps]
        during = [s for t, s in seen if t >= t0 and g.get("team") in s.get("live", [])]
        if during:  # slots can't change while his game is live, so this is certain
            return ("start" if pid in during[0]["starters"] else "bench"), "snapshot taken during the game"
        before = [s for t, s in seen if t < t0]
        after = [s for t, s in seen if t >= t0 + dt.timedelta(hours=2)]
        if before and after:
            b, a_ = pid in before[-1]["starters"], pid in after[0]["starters"]
            if b == a_:
                return ("start" if b else "bench"), "same slot before and after the game"
            return None, "moved between the snapshots before and after the game"
        return None, "no snapshot from before the game"

    # ---- my roster
    reserve = set(mine.get("reserve") or [])
    starters = list(mine["starters"])
    # missed-run check (PRD v7): the newest snapshot before this run; a normal gap is at most ~24 h
    prev_t = max((dt.datetime.fromisoformat(s["t"]) for s in LJ.get("snapshots", []) if dt.datetime.fromisoformat(s["t"]) <= now), default=None)
    gap_h = (now - prev_t).total_seconds() / 3600 if prev_t else None
    if not args.now:  # replays with --now must not add snapshots
        snaps.append(dict(t=now.isoformat(), starters=[p for p in starters if p != "0"], live=sorted(live)))
    me_ids = [p for p in mine["players"] if p not in reserve and p in P]
    me = {pid: player(pid, starter=pid in starters) for pid in me_ids}
    ir = [player(pid) for pid in reserve if pid in P]
    mm = next((m for m in matchups if m["roster_id"] == mine["roster_id"]), {})

    lp = os.path.join(HERE, "locks.json")
    ALL_LOCKS = json.load(open(lp)) if os.path.exists(lp) else {}
    canon = {norm(nm(p)): nm(p) for p in set(mine["players"] or []) | set(mm.get("starters") or []) if p in P}
    LOCKS = {canon.get(norm(k), k): v for k, v in ALL_LOCKS.get(wk_start.isoformat(), {}).items()}
    # PRD v10: a locked score follows Sleeper's stat corrections. Find the game each lock refers to ("game" date, else
    # the closest score this week) and bank its current score.
    by_norm = {}
    for p_ in set(mine["players"] or []) | set(mm.get("starters") or []):
        if p_ in P:
            by_norm.setdefault(norm(nm(p_)), p_)
    for n_, v in list(LOCKS.items()):
        pid_ = by_norm.get(norm(n_)) or next((p_ for p_ in P if norm(nm(p_)) == norm(n_)), None)
        wk_g = [g for g in glog.get(pid_, []) if g["date"] in wk_days and g["min"] > 0] if pid_ else []
        g_ = match_lock_game(v, wk_g)
        if g_ and abs(g_["fp"] - float(v["score"])) >= 0.25:
            WARN.append(f"{n_}: locked {float(v['score']):.1f}, Sleeper's stats for that game ({g_['date']} US) now give "
                        f"{g_['fp']:.1f} (stat correction); banked uses {g_['fp']:.1f}")
            LOCKS[n_] = dict(v, score=round(g_["fp"], 2), recorded=float(v["score"]))
    locked_pids = {pid for pid in starters if pid in me and me[pid]["name"] in LOCKS}
    # A lock stays with the roster after the player is traded or dropped (Sleeper shows the slot as "0").
    # Match those locks to their slot: Sleeper's matchup starters still name the player, else the slot in locks.json.
    m_starters = mm.get("starters") or []
    gone = {n: v for n, v in LOCKS.items() if n not in {me[p]["name"] for p in locked_pids}}
    lock_slot = {}
    for i, pid in enumerate(starters):
        if pid in me:
            continue
        ms = m_starters[i] if i < len(m_starters) else None
        hit = nm(ms) if ms and ms in P and nm(ms) in gone else None
        if hit is None:
            hit = next((n for n, v in gone.items() if v.get("slot") == slots[i] and n not in lock_slot.values()), None)
        if hit:
            lock_slot[i] = hit
    unmatched = [n for n in gone if n not in lock_slot.values()]
    banked = sum(float(v["score"]) for v in LOCKS.values())

    # Sleeper's rule for a starter left unlocked at week's end (Lock-In Mode Details, Sleeper HQ, Feb 2026): "Sleeper will take
    # the fantasy points scored in his team's final game of the week", 0 if he didn't play. "zero" is kept as an option.
    # The lock math is the same either way (the last game counts); only the warnings differ.
    AUTO_LAST = CFG.get("unlocked_rule", "last_game") == "last_game"

    # lock calls
    lock_rows, actions = [], []
    if gap_h is not None and gap_h > CFG.get("missed_run_hours", 30):
        actions.append(("0000", f"Last brief ran {prev_t.astimezone(NZ).strftime('%a %d %b %H:%M')} NZ ({gap_h:.0f} h ago): runs were missed. "
                                "Check the scheduled tasks; locks and lineup moves since then aren't in the snapshots"))
    # heartbeat (PRD v10): every scheduled run leaves a lineup snapshot; a missing one means that run never ran the brief,
    # whatever the task's status says
    snap_ts = [dt.datetime.fromisoformat(s["t"]) for s in LJ.get("snapshots", []) if dt.datetime.fromisoformat(s["t"]) <= now]
    no_show = missed_runs(snap_ts, now, CFG.get("scheduled_runs", []), lookback_h=CFG.get("heartbeat_lookback_h", 30))
    if no_show:
        actions.append(("0000", "Scheduled run" + ("s" if len(no_show) > 1 else "") + " left no brief: "
                        + ", ".join(f"{n} {t.astimezone(NZ).strftime('%a %d %b %H:%M')} NZ" for n, t in no_show)
                        + ". Lock calls in that window weren't checked; look at the task's run"))
    if unmatched:
        actions.append(("0000", f"Check locks.json: {', '.join(unmatched)} locked but not found in your lineup (score still counted in banked)"))
    for i, pid in enumerate(starters):
        if pid not in me:
            if i in lock_slot:
                n_ = lock_slot[i]
                lock_rows.append(dict(name=n_, score=float(LOCKS[n_]["score"]), date=None, left=0, next_tip=None, threshold=None,
                                      call="LOCKED", why="no longer on your roster; the lock still counts", avg=None))
            continue
        r = me[pid]
        if pid in locked_pids:
            lock_rows.append(dict(name=r["name"], score=float(LOCKS[r["name"]]["score"]), date=None, left=0, next_tip=None,
                                  threshold=None, call="LOCKED", why="slot frozen for the week", avg=r["mu"]))
            continue
        n_left = len(r["games"])
        lk = r["lock"]
        note = BENCH_NOTE if (lk and r["slot_seen"] is None) else ""
        if r["bench_game"] and not r["live"]:
            bg = r["bench_game"]
            lock_rows.append(dict(name=r["name"], score=bg["fp"], date=bg["date"], left=n_left, next_tip=r["next_tip"], threshold=None,
                                  call="CAN'T LOCK", why=f"played that game on the bench ({bg['why']})", avg=r["mu"]))
        if r.get("expired") and not r["live"]:
            ex = r["expired"]
            lock_rows.append(dict(name=r["name"], score=ex["fp"], date=ex["date"], left=n_left, next_tip=r["next_tip"], threshold=None,
                                  call="EXPIRED", why=f"his team played {ex['sat']} without him, so this game can't be locked any more"
                                  + (f"; lock or pass his next game ({r['next_tip']} NZ)" if n_left else "; 0 this week unless swapped"),
                                  avg=r["mu"]))
        if lk:
            s, pv = lk["fp"], r["pass_value"]
            if note:
                actions.append(("0001", f"Was {r['name']} in your starting lineup when he scored {s:.1f} ({lk['date']} US)? "
                                        f"Bench games can't be locked. Tell Claude so lineup.json records it"))
            if n_left == 0 and AUTO_LAST:
                call, why = "LOCK", "no games left: this game counts automatically"
            elif n_left == 0:
                call, why = "LOCK", "no games left: unlocked scores 0"
                actions.append((week_close.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ"),
                                f"LOCK {r['name']} ({s:.1f}) now: no games left, unlocked = 0 (week closes {nz(week_close)} NZ)"+note))
            elif s >= pv:
                call, why = "LOCK", f"beats value of passing ({pv:.1f})"
                actions.append((r["next_utc"], f"LOCK {r['name']} ({s:.1f}) before his next tip ({r['next_tip']} NZ): passing is worth {pv:.1f}"+note))
            else:
                call, why = "PASS", f"passing is worth {pv:.1f}"
                if pv - s < CFG["close_call_fp"]:
                    why += " (close call)"
            if r["miss_tag"] and n_left:
                why += f"; next game: {r['miss_tag']}"
            lock_rows.append(dict(name=r["name"], score=s, date=lk["date"], left=n_left, next_tip=r["next_tip"],
                                  threshold=pv, call=call, why=why + (" (slot unknown: only if he was starting)" if note else ""), avg=r["mu"]))
        elif n_left == 1 and not r["live"] and not AUTO_LAST:
            actions.append((r["next_utc"], f"{r['name']}: his {r['next_tip']} NZ game is his last this week; lock it once it finishes (unlocked = 0)"))
        elif n_left == 0 and not lk:
            actions.append(("0000", f"{r['name']} has no lockable game and no games left: 0 this week unless swapped (slot {slots[i]})"))

    # lineup: locked and live starters are frozen; live bench players can't come in
    frozen = {i for i, pid in enumerate(starters) if pid in locked_pids or i in lock_slot or (pid in me and me[pid]["live"])}
    open_slots = [i for i in range(len(slots)) if i not in frozen]
    cand = [pid for pid in me_ids if pid not in {starters[i] for i in frozen} and not (me[pid]["live"] and pid not in starters)]
    pool = [dict(pid=pid, pos=me[pid]["pos"], val=me[pid]["val"] if pid in starters else me[pid]["pass_value"]) for pid in cand]
    cur_total = sum(me[starters[i]]["val"] for i in open_slots if starters[i] in me)
    opt_total, opt = best_lineup([slots[i] for i in open_slots], pool)
    target = {open_slots[k]: pool[j]["pid"] for k, j in opt.items()}
    cur_open = {starters[i] for i in open_slots if starters[i] in me}
    tgt_set = set(target.values())
    ins = sorted(tgt_set - cur_open, key=lambda p: -me[p]["pass_value"])
    outs = sorted(cur_open - tgt_set, key=lambda p: me[p]["val"])
    changes = [dict(put=me[b]["name"], was=me[a]["name"], gain=me[b]["pass_value"] - me[a]["val"], tip=me[b]["next_tip"], utc=me[b]["next_utc"])
               for a, b in zip(outs, ins)]
    # empty open slots: nobody to swap out, so the zip above misses them
    empty = [i for i in open_slots if starters[i] not in me]
    for b in ins[len(outs):]:
        changes.append(dict(put=me[b]["name"], was="an empty slot", gain=me[b]["pass_value"], tip=me[b]["next_tip"], utc=me[b]["next_utc"]))
    for i in empty:
        fill = target.get(i)
        if fill and me[fill]["games"]:
            actions.append((me[fill]["next_utc"], f"{slots[i]} is EMPTY (scores 0): start {me[fill]['name']} there before his next tip ({me[fill]['next_tip']} NZ)"))
        elif not fill or not me[fill]["games"]:
            actions.append(("0000", f"{slots[i]} is EMPTY and nobody on your roster who fits has a game left: add a free agent with a game, or it scores 0"))
    moves = [f"{slots[i]} {me[target[i]]['name']}" for i in open_slots if target.get(i) and target[i] != starters[i]]
    swaps = [c for c in changes if c["was"] != "an empty slot"]  # empty slots already have their own action
    if opt_total - cur_total >= CFG["min_lineup_gain"] and swaps:
        first = min(c["utc"] for c in swaps)
        actions.append((first, "Start " + "; ".join(f"{c['put']} for {c['was']} (+{c['gain']:.1f})" for c in swaps)
                        + f" before {nz(first) if first != '9999' else 'next tip'} NZ"))

    # free agents
    today_et = now_et.date().isoformat()
    played_today = {t for e in events if e["day"] == today_et and (e["done"] or e["state"] == "in" or tip(e["start"]) <= now) for t in e["teams"]}

    def waiver_label(pid, team):
        """None if he's a free agent now, else why he's on waivers. Either rule applies: dropped under
        waiver_clear_days ago (Sleeper transactions), or his team's game today has started."""
        at = dropped_at.get(pid)
        if at and now - at < dt.timedelta(days=clear_days):
            return f"waiver (clears {nz(at + dt.timedelta(days=clear_days))} NZ, approx.)"
        if team in played_today:
            return "waiver (team played today)"
        return None

    fa = []
    for pid, p in P.items():
        if pid in rostered or not p.get("team") or not p.get("active"):
            continue
        gl = [g for g in glog.get(pid, []) if g["min"] > 0]
        if not ((len(gl) >= CFG["min_games_fa"] and sum(g["min"] for g in gl) / len(gl) >= CFG["min_avg_minutes_fa"]) or prior.get(pid, 0) >= CFG["fa_prior_floor"]):
            continue
        if p.get("injury_status") in ("Out", "IR"):
            continue
        fa.append(player(pid))
    def ros(pid):
        """Rest-of-season value per game: blended mean x chance he plays (injury notes and overrides)."""
        return model(pid, "ros")[0] * (1 - ros_dnp(pid))

    fa.sort(key=lambda r: -r["pass_value"])
    cand_fa = fa[:20] + [r for r in sorted(fa, key=lambda r: -ros(r["pid"]))[:10] if r not in fa[:20]]
    droppable = sorted([x for x in pool if x["pid"] not in starters], key=lambda x: x["val"])[:4]
    ups = []
    for r in cand_fa:
        best = None
        for d_ in droppable:
            tp = [x for x in pool if x["pid"] != d_["pid"]] + [dict(pid=r["pid"], pos=r["pos"], val=r["pass_value"])]
            g = best_lineup([slots[i] for i in open_slots], tp)[0] - opt_total
            if best is None or g > best[0]:
                best = (g, d_["pid"])
        if best:  # always kept: the brief shows the top 5 even in a slow week
            at_ = dropped_at.get(r["pid"])
            clear_at = at_ + dt.timedelta(days=clear_days) if at_ and now - at_ < dt.timedelta(days=clear_days) else None
            ups.append(dict(add=r["name"], team=r["team"], pos="/".join(r["pos"]), val=r["pass_value"], left=len(r["games"]),
                            drop=me[best[1]]["name"], gain=best[0], mu=r["mu"], ros=ros(r["pid"]), pid=r["pid"],
                            wlabel=waiver_label(r["pid"], r["team"]),
                            left_after_clear=len([g for g in r["games"] if clear_at is None or tip(g["start"]) > clear_at])))
            ups[-1]["waiver"] = ups[-1]["wlabel"] is not None
    ups.sort(key=lambda x: (x["waiver"], -x["gain"]))
    # rest of season (PRD v6): does he improve my best 9-man lineup on rest-of-season values? He replaces whichever
    # long-run bench player (outside that best 9) costs least; "over weakest bench" stays as a tie-breaker.
    ros_pool = [dict(pid=p, pos=me[p]["pos"], val=ros(p)) for p in me_ids if me[p]["pos"]]
    ros_base, ros_opt = best_lineup(slots, ros_pool)
    ros_bench = [x for j, x in enumerate(ros_pool) if j not in set(ros_opt.values())]
    weakest = min((x["val"] for x in ros_bench), default=0.0)
    for u in ups:
        u["ros_gain"] = u["ros"] - weakest
        cand_x = dict(pid=u["pid"], pos=u["pos"].split("/") if u["pos"] else [], val=u["ros"])
        best_r = None
        for d_ in ros_bench or [None]:
            tp = [x for x in ros_pool if d_ is None or x["pid"] != d_["pid"]] + [cand_x]
            tot, asg = best_lineup(slots, tp)
            if best_r is None or tot > best_r[0]:
                best_r = (tot, len(tp) - 1 in asg.values(), d_)
        u["ros_lineup"] = best_r[0] - ros_base
        u["starts"] = best_r[1]
        if not best_r[1] and ros_bench:  # bench-only add: replaces the weakest season-long bench player (PRD v14)
            best_r = (best_r[0], best_r[1], min(ros_bench, key=lambda x: x["val"]))
        u["ros_drop"] = nm(best_r[2]["pid"]) if best_r[2] else None
        lf = last_fpg.get(u["pid"])
        xs = [g["fp"] for g in glog.get(u["pid"], []) if g["min"] > 0]
        u["this_fpg"], u["this_gp"], u["last_fpg"] = (sum(xs) / len(xs) if xs else None), len(xs), lf

    # IR: free slots, players who qualify (Out, Sus, DNR), and injured free agents worth stashing
    ir_slots = (league.get("settings") or {}).get("reserve_slots") or league["roster_positions"].count("IR")
    ir_free = max(0, ir_slots - len(reserve))
    IR_OK = {"Out", "IR", "Sus", "DNR"}
    ir_now = [me[p]["name"] for p in me_ids if P[p].get("injury_status") in IR_OK and p not in locked_pids
              and not (p in starters and me[p]["lock"])]
    # PRD v14: IR players whose Sleeper status no longer qualifies make the roster illegal (adds/claims held)
    ir_bad = [nm(p) for p in reserve if p in P and P[p].get("injury_status") not in IR_OK]
    ros_best9 = {ros_pool[j]["pid"] for j in ros_opt.values()}
    active_cap = len([s_ for s_ in league["roster_positions"] if s_ != "IR"])
    ir_fixes = ir_fix(ir_bad, ir_now, [(me[x["pid"]]["name"], x["val"]) for x in ros_pool if x["pid"] not in ros_best9],
                      open_spots=max(0, active_cap - len(me_ids)))
    for b, how, other in ir_fixes:
        st_ = next((P[p].get("injury_status") or "healthy" for p in reserve if p in P and nm(p) == b), "healthy")
        if how == "open":
            txt = f"Move {b} from IR to the bench (you have an open bench spot, no drop needed)"
        elif how == "swap":
            txt = f"Swap IR: move {other} to IR and {b} to the bench"
        elif how == "drop":
            txt = f"Drop {other}, then move {b} from IR to the bench"
        else:
            txt = f"Move {b} off IR (needs a roster spot: no clear drop)"
        actions.append(("0001", f"{b} no longer qualifies for IR (Sleeper: {st_}). {txt}. Adds and claims are held until then"
                        " (check the app if he's been ruled Out again)"))
    stash = []
    if ir_free:
        for pid, p in P.items():
            if pid in rostered or not p.get("team") or not p.get("active") or p.get("injury_status") not in IR_OK:
                continue
            mu_ = model(pid)[0]
            if mu_ >= CFG["fa_prior_floor"]:
                i_ = inj_info(pid)
                stash.append(dict(name=nm(pid), team=p.get("team"), pos="/".join(p.get("fantasy_positions") or []), mu=mu_,
                                  note=(i_["espn"] or {}).get("comment", "") or (p.get("injury_body_part") or ""),
                                  wlabel=waiver_label(pid, p.get("team"))))
        stash.sort(key=lambda s: -s["mu"])
    wpos_s = f"your waiver priority {my_wpos} of {len(rosters)}" if my_wpos else "check your waiver priority"
    claim = lambda u: f" (waiver claim: {u['wlabel'][len('waiver ('):-1]}; {wpos_s})" if u["waiver"] else ""
    fa_acts = []  # (key, gain, action): added to Do now after the repeat check (PRD v7)
    for u in sorted(ups, key=lambda u: -u["gain"])[:1]:
        if u["gain"] >= CFG["min_fa_gain"]:
            fa_acts.append((f"add:{u['add']}", u["gain"], ("9998", f"Consider adding {u['add']} ({u['pos']}, {u['team']}) for {u['drop']}: "
                                                                   f"+{u['gain']:.1f} this week" + claim(u))))
    for u in sorted([u for u in ups if u["starts"] and u["ros_lineup"] >= CFG["min_fa_gain"] and u["gain"] < CFG["min_fa_gain"]],
                    key=lambda u: (-u["ros_lineup"], -u["ros_gain"]))[:1]:
        fa_acts.append((f"ros:{u['add']}", u["ros_lineup"], ("9998", f"Rest of season: {u['add']} ({u['pos']}, {u['team']}) would start for you: "
                                                                     f"+{u['ros_lineup']:.1f}/game to your best lineup (drop {u['ros_drop']})" + claim(u))))
    # PRD v15: a move to IR only helps when somebody worth adding needs the spot. Players flip back to day-to-day within
    # hours, and then sit on IR illegally with every add blocked (Stephen Curry, 30 Dec - 1 Jan).
    ir_move = ir_now[:min(ir_free, len(fa_acts))] if not ir_fixes else []
    if ir_move:
        who = " and ".join(k.split(":", 1)[1] for k, _, _ in fa_acts[:len(ir_move)])
        actions.append(("0002", f"Move {', '.join(ir_move)} to IR ({ir_free} IR slot{'s' if ir_free > 1 else ''} free): opens a spot to add {who}"))
    # ---- win probability against this week's opponent
    wp = None
    opp_m = next((m for m in matchups if mm and m["matchup_id"] == mm.get("matchup_id") and m["roster_id"] != mine["roster_id"]), None)
    ov_total = (CFG.get("opponent_total") or {}).get(wk_start.isoformat())
    auto_open, wp_source = None, "settings.json"
    if opp_m and ov_total is None and not week_started:
        # before his first game of the week nothing can be banked, so 0 and all his starters open is a fact, not a guess
        ov_total, wp_source = 0.0, "week start: nothing banked yet"
        auto_open = [nm(p) for p in (opp_m.get("starters") or []) if p in P]
    if opp_m and ov_total is None:
        # Sleeper's public matchup points don't show locks reliably (13 Dec audit), so they can't stand in for his total
        wp = dict(opp=owner[opp_m["roster_id"]], missing=True)
        actions.append(("0000", f"Win mode is off: what is {wp['opp']}'s locked total right now, and which of his starters are still unlocked? "
                                f"They go in settings.json as \"opponent_total\": {{\"{wk_start}\": <total>}} and \"opponent_open\": {{\"{wk_start}\": [<names>]}} "
                                "(Sleeper's public matchup points don't show his locks)"))
    elif opp_m:
        opp_name = owner[opp_m["roster_id"]]
        opp_total = float(ov_total)
        # his unlocked starters: Asher lists them (settings.json opponent_open); each is simulated like mine
        opp_open = auto_open if auto_open is not None else (CFG.get("opponent_open") or {}).get(wk_start.isoformat())
        opp_entries, opp_unknown, opp_named = [], [], []
        # PRD v10: how fresh is his total? When it was given (settings.json opponent_asof) and his lineup now
        opp_r = next(r for r in rosters if r["roster_id"] == opp_m["roster_id"])
        his_starters = [p for p in (opp_r.get("starters") or []) if p in P]
        st_norm = {norm(nm(p)) for p in his_starters}
        on_roster = {norm(nm(p)) for p in (opp_r["players"] or []) if p in P}
        asof_s = (CFG.get("opponent_asof") or {}).get(wk_start.isoformat())
        try:
            opp_asof = dt.datetime.fromisoformat(asof_s.replace("Z", "+00:00")) if asof_s else None
        except ValueError:
            opp_asof = None
        given = auto_open is None and opp_open is not None
        benched = [n for n in opp_open if norm(n) in on_roster and norm(n) not in st_norm] if given else []
        listed = {norm(n) for n in (opp_open or [])}
        unlisted = [nm(p) for p in his_starters if norm(nm(p)) not in listed] if given else []
        his_teams = {P[p].get("team") for p in his_starters}
        played_since = bool(opp_asof) and any((e["done"] or e["state"] == "in") and tip(e["start"]) >= opp_asof
                                              and set(e["teams"]) & his_teams for e in events)
        opp_stale = None if auto_open is not None else opp_staleness(opp_asof, now, CFG.get("opponent_stale_hours", 12),
                                                                      played_since, benched)
        if opp_stale:
            when_ = opp_asof.astimezone(NZ).strftime("%a %d %b %H:%M") + " NZ" if opp_asof else "an unknown time"
            actions.append(("0000", f"{opp_name}'s total ({opp_total:.1f}, given {when_}) is out of date: {opp_stale}. Send his locked "
                                    "total and his unlocked starters to turn win mode back on; until then lock calls use the points rule"))
        if opp_open is None:
            actions.append(("0000", f"Which of {opp_name}'s starters are still unlocked? Add \"opponent_open\": {{\"{wk_start}\": [<names>]}} "
                                    f"to settings.json ([] if he's fully locked). Until then his {opp_total:.1f} is treated as final, "
                                    "so the win chance is too high if he still has open starters"))
        else:
            opp_r = next(r for r in rosters if r["roster_id"] == opp_m["roster_id"])
            by_name = {norm(nm(p)): p for p in (opp_r["players"] or []) if p in P}
            for name_ in opp_open:
                pid = by_name.get(norm(name_))
                if not pid:
                    opp_unknown.append(name_)
                    continue
                if auto_open is None and pid not in his_starters:
                    continue  # on his bench now: can't score for him (flagged as benched)
                r = player(pid, starter=True, check_slot=False)
                opp_named.append(r["name"])
                if r["games"] or r["lock"]:
                    opp_entries.append(dict(name=r["name"], s0=r["lock"]["fp"] if r["lock"] else None, mu=r["mu"], sd=r["sd"], dnps=r["dnps"]))
            if opp_unknown:
                actions.append(("0000", f"opponent_open lists {', '.join(opp_unknown)}, not found on {opp_name}'s roster: check the spelling"))
        def week_setup(lineup):
            """Banked points and open entries for a lineup (one pid per slot). Every lock in locks.json counts,
            even for players since traded or dropped; a player moved in from the bench has no lockable game."""
            fixed_, entries_ = banked, []
            for pid in lineup:
                if pid not in me or pid in locked_pids:
                    continue
                r = me[pid]
                lk = r["lock"] if pid in starters else None
                n_left = len(r["games"])
                if lk and n_left == 0:
                    fixed_ += lk["fp"]
                elif n_left:
                    entries_.append(dict(name=r["name"], s0=lk["fp"] if lk else None, mu=r["mu"], sd=r["sd"], dnps=r["dnps"],
                                         ev_lock=bool(lk and lk["fp"] >= r["pass_value"]), next_utc=r["next_utc"], next_tip=r["next_tip"]))
            return fixed_, entries_

        fixed, entries = week_setup(starters)
        wp = win_probability(entries, fixed, opp_total, n=CFG["winprob_sims"], min_gain=CFG["winprob_min_gain"],
                             max_open=CFG["winprob_max_open"], opp_entries=opp_entries)
        # the same week on the suggested lineup (open slots filled as the lineup section recommends)
        best_lu = [target.get(i, starters[i]) if i in open_slots else starters[i] for i in range(len(slots))]
        wp_lineup = None
        if best_lu != starters:
            f2, e2 = week_setup(best_lu)
            wl = win_probability(e2, f2, opp_total, n=CFG["winprob_sims"], min_gain=CFG["winprob_min_gain"], max_open=CFG["winprob_max_open"],
                                 opp_entries=opp_entries)
            wp_lineup = dict(p=wl["p_best"], moves=moves)
        wp.update(opp=opp_name, opp_total=opp_total, source=wp_source, fixed=fixed, lineup=wp_lineup,
                  opp_open=opp_open, opp_named=opp_named, stale=opp_stale, asof=opp_asof, benched=benched, unlisted=unlisted)
        win_mode = CFG.get("objective") == "win" and not opp_stale  # PRD v10: stale data never overrides the points rule
        cur_p = max(wp["p_best"], wp["p_ev"])
        if (win_mode and wp_lineup and wp_lineup["p"] < max(wp["p_best"], wp["p_ev"]) - CFG["winprob_min_gain"]
                and any(t.startswith("Start ") for _, t in actions)):
            actions[:] = [x for x in actions if not x[1].startswith("Start ")]
            actions.append(("0000", f"Keep your lineup: the points swap ({', '.join(wp_lineup['moves'])}) lowers win chance vs {opp_name} "
                                    f"from {max(wp['p_best'], wp['p_ev']):.0%} to {wp_lineup['p']:.0%}"))
        if (win_mode and wp_lineup and wp_lineup["p"] - cur_p >= CFG["winprob_min_gain"]
                and round(wp_lineup["p"] * 100) > round(cur_p * 100)  # PRD v10: no "89% to 89%" lines
                and not any(t.startswith("Start ") for _, t in actions)):
            actions.append((min(c["utc"] for c in changes) if changes else "0000",
                            f"Lineup swap lifts win chance vs {opp_name} from {max(wp['p_best'], wp['p_ev']):.0%} to {wp_lineup['p']:.0%}: "
                            + ", ".join(wp_lineup["moves"])))
        if win_mode:
            for row in lock_rows:
                c = wp["calls"].get(row["name"])
                if c is None or c == (row["call"] == "LOCK"):
                    continue
                row["call"] = "LOCK" if c else "PASS"
                row["why"] = f"win mode: {wp['p_ev']:.0%} to {wp['p_best']:.0%} win chance (points rule said {'lock' if c is False else 'pass'})"
                actions[:] = [a for a in actions if not a[1].startswith(f"LOCK {row['name']} (")]
                if c:
                    nxt = next(e for e in entries if e["name"] == row["name"])
                    actions.append((nxt["next_utc"], f"LOCK {row['name']} ({row['score']:.1f}) before his next tip ({nxt['next_tip']} NZ): "
                                                     f"win mode, lifts win chance vs {opp_name} from {wp['p_ev']:.0%} to {wp['p_best']:.0%}"))
    actions.sort(key=lambda x: x[0])

    rec = {r["roster_id"]: (r["settings"]["wins"], r["settings"]["losses"]) for r in rosters}

    # ---- trade search (every run): the trade bot's fairness check + best 9-man lineup gain for both sides
    import itertools
    tvc = {}

    def tv(pid):
        """Lineup value per game: blended mean x chance he plays."""
        if pid not in tvc:
            tvc[pid] = model(pid, "ros")[0] * (1 - ros_dnp(pid))
        return tvc[pid]

    def band(pid):
        """Trade bot injury band, matching jackalbot evaluator.injury_band_value at a672620 (CHANGE-2026-12-13):
        ESPN's status, note and date over Sleeper's (Sleeper's notes are one word and undated). A player Sleeper doesn't
        list as out whose note says day-to-day / cleared / questionable / probable counts 0.9. Then: Sleeper IR 0.1,
        long-term words 0.1, a note he has played since 1.0, weeks/months 0.45, one game (named day, "tonight", body
        part Rest) 0.9, other Out/Sus/DNR 0.45; day-to-day statuses or notes 0.9; else 1.0."""
        p_ = P.get(pid, {})
        e = espn_raw.get(norm(nm(pid))) or {}
        sl = (p_.get("injury_status") or "").upper()
        st = (e.get("status") or "").upper() if e else sl
        c = (e.get("comment") or "").lower() if e else (p_.get("injury_notes") or "").lower()
        note_d = e.get("d_et") if e else None
        part = (p_.get("injury_body_part") or "").lower()
        out_like = ("OUT", "IR", "SUS", "DNR")
        if sl not in out_like and any(w in c for w in ("day-to-day", "cleared", "questionable", "probable")):
            return 0.9
        if st == "OUT" or sl in out_like:
            if sl == "IR" or any(w in c for w in ("season", "surgery", "indefinitely", "extended", "expected to miss")):
                return 0.1
            played = [dt.date.fromisoformat(g["date"]) for g in glog.get(pid, []) if g["min"] > 0]
            if note_d and played and max(played) > note_d:
                return 1.0  # the note is spent: he has played since
            if "week" in c or "month" in c:
                return 0.45
            one_game = (st == "OUT" and c and not any(w in c for w in ("season", "surgery", "indefinitely", "extended",
                                                                         "expected to miss", "week", "month"))
                        and any(d in c for d in DAYS + ["tonight"])
                        and not any(w in c for w in ("not return", "won\u2019t return", "won't return", "exited", "left the game")))
            if one_game or part == "rest":
                return 0.9
            return 0.45
        if st in ("DTD", "GTD", "QUESTIONABLE", "DOUBTFUL", "DAY-TO-DAY") or sl in ("DTD", "GTD", "QUESTIONABLE", "DOUBTFUL"):
            return 0.9
        if c and any(w in c for w in ("day-to-day", "day to day", "questionable", "dtd", "gtd", "doubtful")):
            return 0.9
        return 1.0

    all_rostered = [p for p in rostered if p in P and P[p].get("fantasy_positions")]
    n_start = len(rosters) * len(slots)
    ranked = sorted((model(p, "raw")[0] for p in all_rostered), reverse=True)  # bot replica: unadjusted (PRD v9)
    BOT_R = ranked[n_start - 1] if len(ranked) >= n_start else (ranked[-1] if ranked else 19.0)
    BOT = CFG.get("trade_bot", {})
    bot_pass, bot_margin = BOT.get("pass_score", 70), BOT.get("safety_margin_ppg", 1.5)
    bot_cap = BOT.get("max_gap_ppg")  # CHANGE-2026-12-13: sides further apart than this FAIL whatever the score

    def bot_value(pid):
        return max(0.0, model(pid, "raw")[0] - BOT_R) * band(pid)

    def bot_check(give, get):
        a, b = sum(bot_value(p) for p in give), sum(bot_value(p) for p in get)
        score = 100 * min(a, b) / max(a, b) if max(a, b) > 0 else 100.0
        if abs(a - b) < bot_margin:  # the bot's order: safety margin, then the cap, then the score
            return True, score, score < bot_pass
        if bot_cap is not None and abs(a - b) > bot_cap:
            return False, score, False
        return score >= bot_pass, score, False

    if args.bot_check:  # side-by-side with /trade (CHANGE-2026-12-13)
        by_n = {norm(nm(p)): p for p in rostered if p in P}
        sides = []
        for side in args.bot_check:
            ids = []
            for n_ in side.split("+"):
                pid = by_n.get(norm(n_))
                if not pid:
                    print(f"not found on any roster: {n_.strip()}")
                    return
                ids.append(pid)
            sides.append(ids)
        a_, b_ = (sum(bot_value(p) for p in s_) for s_ in sides)
        ok, score, margin = bot_check(*sides)
        for s_ in sides:
            for p in s_:
                print(f"{nm(p)}: {model(p, 'raw')[0]:.2f} ppg - R {BOT_R:.2f}, x{band(p):.0%} = {bot_value(p):.2f}")
        gap = abs(a_ - b_)
        why = ("inside the safety margin" if gap < bot_margin else
               f"over the {bot_cap:.1f} cap" if bot_cap is not None and gap > bot_cap else f"score vs {bot_pass}")
        print(f"Sides {a_:.2f} vs {b_:.2f}: {gap:.1f} apart, score {score:.1f}: {'PASS' if ok else 'FAIL'} ({why})")
        return

    # PRD v15: trades are ranked on what they add in the playoff weeks, with the next few weeks shown beside it.
    # One Sleeper feed gives the whole season's schedule, Sleeper's week numbers and every team's record.
    TR = CFG["trades"]
    lset = league.get("settings") or {}
    review_days = lset.get("trade_review_days") or 0
    po_start = lset.get("playoff_week_start") or 22
    dl_week = lset.get("trade_deadline") or 99
    tdays, trec, wk18 = collections.defaultdict(set), {}, []
    no_trades = None  # why there are no trade ideas at all
    for g in soft(SLEEPER2 + f"schedule/nba/regular/{season}", [], "NBA season schedule"):
        for side in ("home", "away"):
            t_ = (g.get(side) or {}).get("team")
            if not t_ or not g.get("date"):
                continue
            tdays[t_].add(g["date"])
            try:
                w_, l_ = (int(x) for x in g[side]["record"].split("-"))
                if w_ + l_ >= sum(trec.get(t_, (0, 0))):
                    trec[t_] = (w_, l_)
            except (KeyError, AttributeError, ValueError):
                pass
        if g.get("week") == dl_week and g.get("date"):
            wk18.append(g["date"])
    if len(tdays) < 30 or len(trec) < 30:
        no_trades = "the NBA schedule feed is down, so playoff weeks can't be valued. Try the next run"
    elif week > dl_week or (week == dl_week and wk18 and now_et.date().isoformat() > max(wk18)):
        no_trades = "trading has closed for the season"
    bottom = set(sorted(trec, key=lambda t: trec[t][0] / max(1, sum(trec[t])))[:TR["shutdown_teams"]]) if trec else set()
    today_iso = now_et.date().isoformat()

    def monday_of(w):
        return wk_start + dt.timedelta(days=7 * (w - week))

    first_mon = now_et.date() + dt.timedelta(days=review_days)  # a trade agreed today goes through then
    first_mon += dt.timedelta(days=-first_mon.weekday() % 7)
    now_mons = [m for m in (first_mon + dt.timedelta(days=7 * i) for i in range(TR["now_weeks"])) if m < monday_of(po_start)]
    po_mons = [(monday_of(po_start + i), x) for i, x in enumerate(TR["playoff_weights"])]

    # Sleeper projects every week of the season. This week's figure swings with who is hurt right now (1 Jan: Kel'el Ware
    # 24.9 this week, 19.5 by week 22), so each value blends in the projections for its own weeks.
    def week_proj(mons):
        got = collections.defaultdict(list)
        for m_ in mons if CFG.get("sleeper_proj_weight", 0) > 0 and not no_trades else []:
            w_ = week + (m_ - wk_start).days // 7
            for row in soft(SLEEPER2 + f"projections/nba/{season}/{w_}?season_type=regular", [], f"Sleeper projections week {w_}"):
                st = row.get("stats") or {}
                if row.get("date") and (st.get("gp") or 0) > 0:
                    got[row["player_id"]].append(fp(st))
        return {p: sum(v) / len(v) for p, v in got.items()}

    proj_po = week_proj([m for m, _ in po_mons])
    proj_now = week_proj(sorted({m for m in now_mons[:1] + now_mons[-1:]}))

    def mean_for(pid, playoffs):
        a_, b_ = (proj_po, proj_now) if playoffs else (proj_now, proj_po)
        return blend_mu(model(pid, "own")[0], a_.get(pid, b_.get(pid, sproj.get(pid))), CFG.get("sleeper_proj_weight", 0))

    bk_cache = {}

    def back_info(pid):
        """Is he available, and if not, when is he back? ("in" | "back" | "unknown" | "gone", ISO date or None, words).
        A return date comes from overrides.json "back" or ESPN's note; no date means he is never offered."""
        if pid in bk_cache:
            return bk_cache[pid]
        o = OV.get(nm(pid)) or {}
        sl = P.get(pid, {}).get("injury_status")
        raw_, e = espn_raw.get(norm(nm(pid))) or {}, espn_eff(pid) or {}
        out_ = sl in IR_OK_TAGS or (e.get("status") or "").lower() == "out"
        last = max((g["date"] for g in glog.get(pid, []) if g["min"] > 0), default=None)
        since = [d for d in team_dates.get(P.get(pid, {}).get("team"), ()) if last is None or d > last]
        day = lambda iso: dt.date.fromisoformat(iso).strftime("%a %d %b")
        res = ("in", None, "")
        if o.get("back"):
            if o["back"] > today_iso:
                res = ("back", o["back"], f"due back {day(o['back'])} (overrides.json)")
            elif out_:
                res = ("unknown", None, "past his return date and still out")
        elif o.get("dnp", 0) >= D["out_long"]:
            res = ("gone", None, "")
        elif out_:
            d_, kind = return_date(raw_.get("comment"), raw_.get("d_et"), TR["recheck_extra_days"])
            if d_ and d_.isoformat() > today_iso:
                res = ("back", d_.isoformat(), (f"due back by {day(d_.isoformat())}" if kind == "date" else
                                                f"re-check about {day((d_ - dt.timedelta(days=TR['recheck_extra_days'])).isoformat())}, "
                                                f"best guess back {day(d_.isoformat())}"))
            elif d_:
                res = ("unknown", None, "past his return date and still out")
            elif ros_dnp(pid) >= D["out_long"]:
                res = ("gone", None, "")
            elif last is None or len(since) > TR["short_absence_games"]:
                res = ("unknown", None, "no return date")
        bk_cache[pid] = res
        return res

    val_cache = {}

    def week_vals(pid):
        """(playoff value, next-weeks value): expected locked score per fantasy week (PRD v15)."""
        if pid not in val_cache:
            t_, (st_, bd, _) = team_of(pid), back_info(pid)
            mu_po, mu_now, sd = mean_for(pid, True), mean_for(pid, False), model(pid, "own")[1]
            m1, m2 = miss_rates(pid) if MISS_ON else (D["default"], D["default"])
            m1, m2 = max(D["default"], m1), max(D["default"], m2)
            if st_ == "back":  # comes back a little lower and sits second nights
                mu_po, mu_now, m2 = mu_po - TR["return_mu_cut"], mu_now - TR["return_mu_cut"], max(m2, TR["return_second_night"])

            def one(mon, mu):
                a_, z_ = mon.isoformat(), (mon + dt.timedelta(days=6)).isoformat()
                return week_value(mu, sd, [d for d in tdays.get(t_, ()) if a_ <= d <= z_], tdays.get(t_, ()), m1, m2,
                                  back=bd, extra=TR["absence_rate"])
            po = sum(w_ * one(m_, mu_po) for m_, w_ in po_mons) / sum(w_ for _, w_ in po_mons)
            po *= {"gone": 0.0, "unknown": 0.5}.get(st_, 1.0) * (1 - TR["shutdown_cut"] if t_ in bottom else 1.0)
            nw = 0.0 if st_ in ("gone", "unknown") or not now_mons else sum(one(m_, mu_now) for m_ in now_mons) / len(now_mons)
            val_cache[pid] = (po, nw)
        return val_cache[pid]

    po_val = lambda p: week_vals(p)[0]
    now_val = lambda p: week_vals(p)[1]

    def plist(ids, val):
        return [dict(pid=p, pos=P[p].get("fantasy_positions") or [], val=val(p)) for p in ids if P.get(p, {}).get("fantasy_positions")]

    tot_cache = {}

    def total(ids, val, depth=False):
        """Best nine a week, plus a share of the next few players when depth is on (they cover injuries)."""
        k_ = (frozenset(ids), val is po_val, depth)
        if k_ not in tot_cache:
            pl = plist(ids, val)
            t_, asg = best_lineup(slots, pl)
            if depth:
                rest = sorted((x["val"] for j, x in enumerate(pl) if j not in set(asg.values())), reverse=True)
                t_ += TR["depth_share"] * sum(rest[:TR["depth_players"]])
            tot_cache[k_] = t_
        return tot_cache[k_]

    def lineup_of(ids):
        """{slot index: pid} for the best 9-man lineup of ids over the next few weeks."""
        pl = plist(ids, now_val)
        return {i: pl[j]["pid"] for i, j in best_lineup(slots, pl)[1].items()}

    def my_roster_after(give, get):
        """(everyone I'd hold, who I'd have to drop). A newly traded-for Out player uses a free IR slot first."""
        act = [p for p in mine_ids if p not in give] + list(get)
        to_ir = [p for p in get if P[p].get("injury_status") in IR_OK_TAGS][:ir_free]
        over = len(act) - len(to_ir) - roster_cap
        drop = sorted([p for p in act if p not in get], key=tv)[:over] if over > 0 else []
        return [p for p in my_all if p not in give and p not in drop] + list(get), drop

    # PRD v8: realistic bar on top of the bot's own PASS rules; untouchables (settings.json) are never asked for
    real_bot, real_them = CFG.get("realistic_bot_score", 85), CFG.get("realistic_their_gain", 1.0)
    UNTOUCH = {o: {norm(n) for n in ns} for o, ns in (CFG.get("untouchable") or {}).items()}
    roster_cap = len(slots) + league["roster_positions"].count("BN")
    painful_fpg = CFG.get("painful_drop_fpg", 18.0)
    OUT_TAGS = ("Out", "IR", "Sus")

    def is_out(pid):
        e = espn_eff(pid) or {}
        return P.get(pid, {}).get("injury_status") in OUT_TAGS or (e.get("status") or "").lower() == "out"

    def drops_for(after_ids, n_extra):
        """Lowest-value players a roster would cut to get back under the cap (PRD v8)."""
        if n_extra <= 0:
            return []
        best9 = set(lineup_of(after_ids).values())
        return [drop_row(p, best9) for p in sorted(after_ids, key=tv)[:n_extra]]

    def drop_row(p, best9=()):
        return dict(name=nm(p), fpg=tv(p), painful=p in best9 or tv(p) >= painful_fpg)

    def their_side(r, give, get):
        """Slot changes, drop and a reason line from the other team's side (PRD v8)."""
        their = [p for p in r["players"] if p not in (r.get("reserve") or []) and p in P]
        everyone = [p for p in r["players"] if p in P]
        after = [p for p in their if p not in get] + list(give)
        b, a = lineup_of(everyone), lineup_of([p for p in everyone if p not in get] + list(give))
        # the slots the outgoing players held, and who fills them; then who enters/leaves the best 9 overall
        changes = [f"{slots[i]}: {nm(b[i])} → {nm(a[i]) if i in a else 'empty'}" for i in range(len(slots)) if b.get(i) in get]
        ins_ = [nm(p) for p in a.values() if p not in b.values()]
        outs_ = [nm(p) for p in b.values() if p not in a.values() and p not in get]
        if ins_:
            changes.append("starting: " + ", ".join(ins_) + (" in, " + ", ".join(outs_) + " to bench" if outs_ else " in"))
        drop = drops_for(after, len(after) - roster_cap)
        my_drop = [drop_row(p) for p in my_roster_after(give, get)[1]]
        why = []
        for p in get:  # Asher tells them this himself: the bot counts any Out player at 45% whatever his return date
            if back_info(p)[0] == "back":
                why.append(f"{nm(p)} is Out ({back_info(p)[2]}): tell them")
        hurt = [p for p in (r.get("starters") or []) if p in P and p in their and is_out(p) and p not in a.values()]
        incoming_start = [p for p in give if p in a.values()]
        if hurt and incoming_start:
            why.append(f"healthy starter{'s' if len(incoming_start) > 1 else ''} while {', '.join(nm(p) for p in hurt[:2])} {'is' if len(hurt) == 1 else 'are'} out")
        for p in get:
            for pos in P[p].get("fantasy_positions") or []:
                n_ = sum(1 for q in their if q not in get and pos in (P[q].get("fantasy_positions") or []))
                if n_ >= 3:
                    why.append(f"has depth at {pos} ({n_} others) to cover {nm(p)}")
                    break
        if len(give) > len(get):
            why.append(f"{len(give)} players for {len(get)}: more depth")
        return dict(changes=changes, drop=drop, my_drop=my_drop, why=why)

    def pitch(f):
        """One line from their side."""
        parts = list(f["side"]["why"])
        if f["side"]["changes"]:
            parts.append("lineup " + "; ".join(f["side"]["changes"]))
        d = f["side"]["drop"]
        parts.append(("drop " + ", ".join(f"{x['name']} ({x['fpg']:.1f}{', PAINFUL' if x['painful'] else ''})" for x in d)) if d else "no drop needed")
        parts.append(f"+{f['them']:.1f} a week over the next {len(now_mons)} weeks for a {f['rec']} team")
        return "; ".join(parts)

    mine_ids = [p for p in mine["players"] if p not in reserve and p in P]
    my_all = [p for p in mine["players"] if p in P]  # my IR players count from the day they're back
    tradable = [p for p in mine_ids if back_info(p)[0] == "in"]  # a lock stays with your roster after a trade, so locked players can be offered
    offers = []
    base_po, base_now = (0.0, 0.0) if no_trades else (total(my_all, po_val, True), total(my_all, now_val, True))
    for r in rosters:
        if no_trades or r["roster_id"] == mine["roster_id"]:
            continue
        their = [p for p in r["players"] if p in P]  # their IR too (PRD v15): a hurt star is cheapest before he's back
        tb = total(their, now_val)
        no_ask = UNTOUCH.get(owner[r["roster_id"]], set())
        can_ask = [p for p in their if norm(nm(p)) not in no_ask and
                   (back_info(p)[0] == "in" or (back_info(p)[0] == "back" and back_info(p)[1] <= TR["return_by"]))]
        top = sorted(can_ask, key=lambda p: -po_val(p))[:6]
        shapes = [((g,), (x,)) for x in top for g in tradable]
        shapes += [(g, (x,)) for x in top for g in itertools.combinations(tradable, 2)]
        shapes += [((g,), xs) for xs in itertools.combinations(top, 2) for g in tradable]
        shapes += [(g, xs) for xs in itertools.combinations(top, 2) for g in itertools.combinations(tradable, 2)]  # PRD v8: 2-for-2
        for give, get in shapes:
            ok, score, by_margin = bot_check(give, get)  # cheapest test first
            if not ok:
                continue
            hold, _ = my_roster_after(give, get)
            gm = total(hold, po_val, True) - base_po
            if gm < TR["min_playoff_gain"]:
                continue
            gn = total(hold, now_val, True) - base_now
            if gn < -TR["max_now_loss"]:
                continue
            gt = total([p for p in their if p not in get] + list(give), now_val) - tb
            if gt < CFG.get("min_trade_their_gain", 0.5):  # they need a reason to say yes
                continue
            offers.append(dict(owner=owner[r["roster_id"]], rec="%d-%d" % rec[r["roster_id"]], give=[nm(p) for p in give],
                               get=[nm(p) for p in get], me=gm, me_now=gn, them=gt,
                               them_po=total([p for p in their if p not in get] + list(give), po_val) - total(their, po_val), score=score, margin=by_margin,
                               realistic=(by_margin or score >= real_bot) and gt >= real_them, _r=r, _give=give, _get=get))
    offers.sort(key=lambda f: (not f["realistic"], -f["me"]))
    best_offers, stretch, seen = [], [], set()
    for f in offers:  # one row per player I'd get, best realistic version first
        if seen & set(f["get"]):
            continue
        seen |= set(f["get"])
        (best_offers if f["realistic"] else stretch).append(f)
    for f in best_offers[:10] + stretch[:5]:
        f["side"] = their_side(f.pop("_r"), f.pop("_give"), f.pop("_get"))
        f["pitch"] = pitch(f)
    for f in best_offers + stretch:
        for k_ in ("_r", "_give", "_get"):
            f.pop(k_, None)

    def fair_s(f):
        return "PASS (margin)" if f["margin"] else f"{f['score']:.0f}"

    def my_drop_s(f):
        d = f.get("side", {}).get("my_drop") or []
        return (" (you drop " + ", ".join(x["name"] for x in d) + ")") if d else ""

    # trade deadline line (PRD v15): trading closes when the deadline week's last NBA game ends
    deadline_s = None
    if wk18 and not no_trades and 0 <= (dt.date.fromisoformat(max(wk18)) - now_et.date()).days <= TR["deadline_notice_days"]:
        sb_ = soft(ESPN + "scoreboard?dates=" + max(wk18).replace("-", ""), {"events": []}, "ESPN deadline-day games")
        tips = [tip(e["date"]) for e in sb_.get("events", [])]
        close_ = max(tips) if tips else dt.datetime.combine(dt.date.fromisoformat(max(wk18)), dt.time(19, 0), ET)
        safe = close_.astimezone(NZ).replace(hour=20, minute=0) - dt.timedelta(days=1)
        deadline_s = (f"Trade deadline: trading closes when the last game of week {dl_week} ends (it tips {close_.astimezone(NZ).strftime('%a %d %b %H:%M')} NZ). "
                      f"Agree any trade by {safe.strftime('%a %d %b %H:%M')} NZ: {max(0, (safe.date() - now.astimezone(NZ).date()).days)} days left")
    po_label = f"wk {po_start}-{po_start + len(po_mons) - 1}"
    trade_head = [f"| Give | Get | From (record) | You, playoffs ({po_label}) | You, next {len(now_mons)} weeks | Them, next {len(now_mons)} weeks | Them, playoffs | Bot | Their side | |",
                  "|---|---|---|---|---|---|---|---|---|---|"]

    def trade_row(f, tag=""):
        return (f"| {' + '.join(f['give'])} | {' + '.join(f['get'])} | {f['owner']} ({f['rec']}) | {f['me']:+.1f}{my_drop_s(f)} | {f['me_now']:+.1f} | "
                f"{f['them']:+.1f} | {f['them_po']:+.1f} | {fair_s(f)} | {f.get('pitch', '')} | {tag} |")

    if args.trades:
        print(f"Trade bot bench level {BOT_R:.1f}; PASS at {bot_pass}+ or within {bot_margin} ppg, FAIL over {bot_cap} apart. "
              f"Shown: +{TR['min_playoff_gain']:.1f} a week or more for me in the playoffs, bot {real_bot}+ (or margin), them +{real_them:.1f} a week or more. All gains are points a week.")
        if no_trades:
            print(f"\nNo trade ideas: {no_trades}.")
            return
        if deadline_s:
            print("\n" + deadline_s)
        print("\n## Realistic\n" + "\n".join(trade_head + [trade_row(f) for f in best_offers[:10]]))
        print("\n## Stretch (bot passes, unlikely accepted)\n" + "\n".join(trade_head + [trade_row(f) for f in stretch[:5]]))
        return

    # new since the last scheduled run (scan.json in the Project)
    sp_ = os.path.join(HERE, "scan.json")
    SCAN = json.load(open(sp_)) if os.path.exists(sp_) else {}
    prev_t, prev_a = set(SCAN.get("trades", [])), set(SCAN.get("adds", []))
    tkey = lambda f: f"{f['owner']}|{'+'.join(f['give'])}|{'+'.join(f['get'])}"
    for f in best_offers:
        f["new"] = tkey(f) not in prev_t
    for u in ups:
        u["new"] = u["add"] not in prev_a
    # repeats (PRD v7): an idea stays in Do now (and so the push) for repeat_days after it first appears, or again
    # when its gain moves by 1.0+; it always stays in the tables below, marked "since <date>"
    first_seen, base_t = SCAN.get("first_seen", {}), SCAN.get("t")
    new_first, quiet = {}, []
    rep_days = CFG.get("repeat_days", 2)

    def fresh(key, gain, legacy, days=None):
        f = first_seen.get(key) or ({"t": base_t, "gain": round(gain, 1)} if legacy and base_t else None)
        if f is None or abs(gain - f["gain"]) >= 1.0:
            f = {"t": now.isoformat(timespec="minutes"), "gain": round(gain, 1)}
        new_first[key] = f
        since = dt.datetime.fromisoformat(f["t"])
        return (now - since).total_seconds() / 86400 < (rep_days if days is None else days), since

    for f in best_offers[:10]:
        f["fresh"], f["since"] = fresh("trade:" + tkey(f), f["me"], False, TR["repeat_hours"] / 24)
    for f in [f for f in best_offers[:3] if f["fresh"]][:1]:  # PRD v15: one a day at most, only when new or its gain moved 1.0+
        actions.append(("9997", f"{'NEW ' if f['new'] else ''}trade idea: {' + '.join(f['give'])} to {f['owner']} for {' + '.join(f['get'])}: "
                                f"{f['me']:+.1f} a week for you in the playoffs{my_drop_s(f)}, {f['me_now']:+.1f} over the next {len(now_mons)} weeks / "
                                f"{f['them']:+.1f} them, bot {fair_s(f)}. Their side: {f.get('pitch', '')}"))
    if deadline_s:
        actions.append(("9996", deadline_s))
    for key, gain, act in fa_acts:
        ok_, _ = fresh(key, gain, key.split(":", 1)[1] in prev_a)
        if ok_:
            actions.append(act)
        else:
            quiet.append(act[1])
    actions.sort(key=lambda x: x[0])

    # ---- weekly scorecard: what was locked vs the best game of the week, and what the brief said at the time
    if args.review:
        cp_ = os.path.join(HERE, "calls.json")
        CALLS = json.load(open(cp_)) if os.path.exists(cp_) else {}
        rw = (wk_start - dt.timedelta(days=7)) if args.review == "last" else dt.date.fromisoformat(args.review)
        rdays = [(rw + dt.timedelta(days=i)).isoformat() for i in range(7)]
        rl = {canon.get(norm(k), k): v for k, v in ALL_LOCKS.get(rw.isoformat(), {}).items()}
        by_name = {nm(p): p for p in set(mine["players"] or []) | {p for r in rosters for p in (r["players"] or [])} if p in P}
        hp_ = os.path.join(HERE, "history", f"calls-{rw.isoformat()}.json")
        runs = CALLS.get(rw.isoformat()) or (json.load(open(hp_)).get(rw.isoformat()) if os.path.exists(hp_) else None) or []
        print(f"# Scorecard: week of Mon {rw} US\n")
        if not rl:
            print("No locks recorded in locks.json for this week, so there is nothing to score.")
        else:
            print("| Player | Locked | His games that week | Best game | Left on table | Brief said |\n|---|---|---|---|---|---|")
            tot_l = tot_b = 0.0
            for name_, v in sorted(rl.items(), key=lambda x: -float(x[1]["score"])):
                pid = by_name.get(name_)
                gl = [g for g in glog.get(pid, []) if g["date"] in rdays] if pid else []
                best = max([g["fp"] for g in gl] + [float(v["score"])])
                # the advice on the score he locked, from the last run before it showed as LOCKED
                said = [c["call"] for r_ in runs for c in r_["calls"]
                        if c["name"] == name_ and c.get("score") == float(v["score"]) and c["call"] != "LOCKED"]
                tot_l += float(v["score"]); tot_b += best
                games_s = ", ".join("%.1f" % g["fp"] for g in gl) or "-"
                print(f"| {name_} | {float(v['score']):.1f} | {games_s} | {best:.1f} | "
                      f"{best - float(v['score']):.1f} | {said[-1] if said else 'not logged (locked before a run saw it)'} |")
            print(f"\nLocked {tot_l:.1f} of a hindsight best {tot_b:.1f} ({tot_l / tot_b:.0%}). Hindsight best uses every game, "
                  "including bench games that couldn't be locked, so it overstates what was possible.")
            ot = (CFG.get("opponent_total") or {}).get(rw.isoformat())
            if ot is not None:
                print(f"vs {float(ot):.1f} for the opponent (settings.json, as last given).")
        if runs:
            ps = [r_["win"] for r_ in runs if r_.get("win") is not None]
            if ps:
                print(f"\nWin chance the brief gave: first {ps[0]:.0%}, last {ps[-1]:.0%} ({len(runs)} runs logged).")
        st_ = mine["settings"]
        f_ = st_.get("fpts", 0) + st_.get("fpts_decimal", 0) / 100
        pp_ = st_.get("ppts", 0) + st_.get("ppts_decimal", 0) / 100
        if pp_:
            print(f"\nSeason so far (Sleeper): {f_:.1f} scored of {pp_:.1f} possible ({f_ / pp_:.0%}). "
                  f"Record {st_.get('wins', 0)}-{st_.get('losses', 0)}; waiver position {st_.get('waiver_position', '?')}.")
        return

    # ---- league comparison
    if args.league:
        rows = []
        for r in rosters:
            ids = [p for p in r["players"] if p not in (r.get("reserve") or []) and p in P]
            st = set(r["starters"])
            wp, tp_ = [], []
            for pid in ids:
                i = player(pid, starter=pid in st)
                if i["pos"]:
                    wp.append(dict(pid=pid, pos=i["pos"], val=i["val"] if pid in st else i["pass_value"]))
                    tp_.append(dict(pid=pid, pos=i["pos"], val=i["mu"]))
            s = r["settings"]
            rows.append(dict(owner=owner[r["roster_id"]], rec=f"{s['wins']}-{s['losses']}", pf=s.get("fpts", 0),
                             week=best_lineup(slots, wp)[0], talent=best_lineup(slots, tp_)[0], me=r["roster_id"] == mine["roster_id"]))
        for key in ("week", "talent"):
            for i, x in enumerate(sorted(rows, key=lambda x: -x[key])):
                x[key + "_rank"] = i + 1
        print(f"| Owner | Record | Pts so far | Week {week} expected (rank) | Per-game talent (rank) |\n|---|---|---|---|---|")
        for x in sorted(rows, key=lambda x: x["talent_rank"]):
            o = f"**{x['owner']}**" if x["me"] else x["owner"]
            print(f"| {o} | {x['rec']} | {x['pf']} | {x['week']:.0f} ({x['week_rank']}) | {x['talent']:.0f} ({x['talent_rank']}) |")
        return

    # trade targets (top expected week elsewhere)
    trade = []
    for pid, rid in rostered.items():
        if rid == mine["roster_id"] or not team_of(pid) or P.get(pid, {}).get("injury_status") in ("Out", "IR"):
            continue
        r = player(pid)
        trade.append(dict(name=r["name"], team=r["team"], pos="/".join(r["pos"]), val=r["pass_value"], mu=r["mu"], owner=owner[rid], rec="%d-%d" % rec[rid]))
    trade.sort(key=lambda x: -x["mu"])


    # injury rows (my roster + IR)
    inj_rows = []
    for r in list(me.values()) + ir:
        i = r["inj"]
        if r["name"] in stale_notes:
            WARN.append(f"{r['name']}: {stale_notes[r['name']]}" + (f" (Sleeper still lists him {i['sleeper']}: check the news)"
                                                                     if i["sleeper"] in ("Out", "Doubtful") else ""))
        if i["sleeper"] or i["espn"] or i["override"]:
            e = i["espn"]
            inj_rows.append(dict(name=r["name"], team=r["team"], where="starter" if r["pid"] in starters else ("IR" if r in ir else "bench"),
                                 sleeper=f"{i['sleeper'] or '-'}{' (' + i['body'] + ')' if i['body'] else ''}",
                                 espn=f"{e['status']} {e['date']}: {e['comment']}" if e else "not in ESPN feed",
                                 override=(i["override"] or {}).get("note"), next_tip=r["next_tip"], left=len(r["games"]),
                                 dnp_next=r["dnps"][0] if r["dnps"] else None))


    # ---- week ahead (PRD v7): only before the first game of the US week
    ahead = []
    if not week_started:
        mine_g = sorted(((me[p]["name"], len(me[p]["games"]), p in target.values()) for p in me_ids), key=lambda x: (-x[1], x[0]))
        ahead.append("Games this week: " + ", ".join(f"{'**' if n_ >= 4 else ''}{nme} {n_}{'**' if n_ >= 4 else ''}"
                                                       + ("" if st_ else " (bench)") for nme, n_, st_ in mine_g)
                     + ". **Bold** = 4 games (more chances to lock a big one).")
        my_lineup_games = sum(len(me[p]["games"]) for p in target.values())
        line = f"Your best lineup: {my_lineup_games} games, expected {opt_total:.0f} pts."
        if opp_m:
            opp_r_ = next(r for r in rosters if r["roster_id"] == opp_m["roster_id"])
            opp_pl = [player(p, starter=False, check_slot=False) for p in (opp_r_["players"] or [])
                      if p not in (opp_r_.get("reserve") or []) and p in P]
            opp_tot, opp_asg = best_lineup(slots, [dict(pid=x["pid"], pos=x["pos"], val=x["pass_value"]) for x in opp_pl if x["pos"]])
            opp_pos = [x for x in opp_pl if x["pos"]]
            opp_games = sum(len(opp_pos[j]["games"]) for j in opp_asg.values())
            line += f" {owner[opp_m['roster_id']]}'s best lineup: {opp_games} games, expected {opp_tot:.0f} pts."
        if wp and not wp.get("missing"):
            line += f" Win chance from the start: {max(wp['p_best'], wp['p_ev']):.0%}."
        ahead.append(line)
        wk_fa = sorted(ups, key=lambda u: -u["gain"])[:5]
        if wk_fa:
            ahead.append("Best adds for this week (" + wpos_s + "): " + "; ".join(
                f"{u['add']} ({u['pos']}, {u['left']} games, {u['gain']:+.1f}"
                + (f", {u['wlabel']}, {u['left_after_clear']} games after he clears" if u["waiver"] else ", free now") + ")" for u in wk_fa))

    # ---- minutes flags and the Sleeper projection alarm (PRD v9)
    def min_tag(pid):
        mi = mins_info(pid)
        if not mi:
            return ""
        return f"min {mi['exp']:.0f} (override)" if mi["source"] == "override" else f"min {mi['recent']:.1f} vs {mi['base']:.1f}"

    by_nm = {nm(p): p for p in rostered if p in P}
    in_trades = {by_nm[n_] for f in best_offers[:3] for n_ in f["give"] + f["get"] if n_ in by_nm}
    minutes_flags = []
    for pid in list(dict.fromkeys(me_ids + sorted(in_trades))):
        mi = mins_info(pid)
        if not mi:
            continue
        raw, wk_, ros_ = model(pid, "raw")[0], model(pid)[0], model(pid, "ros")[0]
        why = (f"minutes override {mi['exp']:.0f} ({mi.get('note') or 'overrides.json'})" if mi["source"] == "override" else
               f"back from an absence on {mi['recent']:.1f} min vs {mi['base']:.1f} usual ({mi['games_back']} game{'s' if mi['games_back'] > 1 else ''} back)")
        minutes_flags.append(dict(name=nm(pid), raw=raw, week=wk_, ros=ros_, exp=mi["exp"], base=mi["base"], source=mi["source"]))
        WARN.append(f"{nm(pid)}: {why}: valued {wk_:.1f}/game this week (unadjusted {raw:.1f}), {ros_:.1f} rest of season"
                    + ("" if pid in me_ids else " (in a trade idea)"))
    proj_alarms = []
    pj_rows = soft(SLEEPER2 + f"projections/nba/{season}/{week}?season_type=regular", [], "Sleeper per-game projections")
    pj = {(r["player_id"], r["date"]): fp(r["stats"]) for r in pj_rows or [] if r.get("stats") and r.get("date")}
    a_ratio = CFG.get("proj_alarm_ratio", 0.30)
    recs = {r["pid"]: r for r in list(me.values()) + fa}
    fs_ids = [u["pid"] for u in sorted(ups, key=lambda u: (not (u["starts"] or u["gain"] >= CFG["min_fa_gain"]),
                                                          -max(u["gain"], u["ros_lineup"]), -u["ros_gain"]))[:5]]  # = fshow below
    for pid in list(dict.fromkeys(me_ids + fs_ids)):
        r = recs.get(pid)
        if not r or not r["games"]:
            continue
        g0 = r["games"][0]
        x = pj.get((pid, g0["day"]))
        if x is not None and x < (1 - a_ratio) * r["mu"]:
            proj_alarms.append(dict(name=r["name"], proj=x, mu=r["mu"], tip=r["next_tip"], starter=pid in starters))
            WARN.append(f"{r['name']}: Sleeper projects {x:.1f} for his {r['next_tip']} NZ game, the brief uses {r['mu']:.1f}: "
                        f"check minutes/news{' (starter)' if pid in starters else ''}")

    # ---- write outputs
    now_nz = now.astimezone(NZ)
    o = []
    o.append(f"# Jackal League brief: {now_nz.strftime('%a %d %b, %H:%M')} NZ (week {week}, Mon {wk_start} - Sun {wk_end} US; week closes {nz(week_close)} NZ)")
    o += ["", "## Do now"]
    o += [f"1. {t}" for _, t in actions[:8]] or ["Nothing urgent."]
    if quiet:
        o.append(f"Still open, shown for {rep_days}+ days so left out of the push: " + "; ".join(quiet))
    if ahead:
        o += ["", "## Week ahead (before the first game)"] + [f"- {a}" for a in ahead]
    o += ["", "## Lock or pass (starters; only locks.json counts as locked)"]
    if lock_rows:
        o += ["| Player | Latest game | Per-game avg | Games left | Next tip (NZ) | Lock if at least | Call |", "|---|---|---|---|---|---|---|"]
        for r in lock_rows:
            th = f"{r['threshold']:.1f}" if r["threshold"] is not None else "-"
            gd = f" ({dt.date.fromisoformat(r['date']).strftime('%a %d %b')} US)" if r.get("date") else ""
            o.append(f"| {r['name']} | {r['score']:.1f}{gd} | {'-' if r['avg'] is None else format(r['avg'], '.1f')} | {r['left']} | {r['next_tip'] or '-'} | {th} | **{r['call']}** ({r['why']}) |")
    else:
        o.append("No starter has a lockable game right now.")
    o += ["", f"## Lineup (open slots now worth {cur_total:.1f}; best {opt_total:.1f})",
          "| Slot | Player | Status | Games left | Value | Frozen |", "|---|---|---|---|---|---|"]
    for i, (s, pid) in enumerate(zip(slots, starters)):
        r = me.get(pid)
        if not r:
            if i in lock_slot:
                o.append(f"| {s} | {lock_slot[i]} (traded/dropped) | | - | {float(LOCKS[lock_slot[i]]['score']):.1f} | locked |")
            else:
                o.append(f"| {s} | **EMPTY** | | 0 | 0 | |")
            continue
        v = LOCKS[r["name"]]["score"] if pid in locked_pids else r["val"]
        o.append(f"| {s} | {r['name']} | {' '.join(x for x in (r['inj']['sleeper'] or '', min_tag(pid)) if x)} | {'-' if pid in locked_pids else len(r['games'])} | {v:.1f} | {'locked' if pid in locked_pids else ('live' if r['live'] else '')} |")
    if changes:
        tag = "Suggested" if opt_total - cur_total >= CFG["min_lineup_gain"] else f"Marginal (under {CFG['min_lineup_gain']:.0f} pts, optional)"
        if wp and not wp.get("stale") and wp.get("lineup") and wp["lineup"]["p"] < max(wp["p_best"], wp["p_ev"]) - CFG["winprob_min_gain"]:
            tag += f" but it lowers your win chance ({max(wp['p_best'], wp['p_ev']):.0%} to {wp['lineup']['p']:.0%}), so keep the current lineup"
        o += ["", f"{tag}: " + "; ".join(f"start {c['put']} for {c['was']} (+{c['gain']:.1f})" for c in changes)]
        o.append("Slot layout after: " + ", ".join(moves))
    bench = [me[p] for p in me_ids if p not in starters]
    if bench:
        o += ["", "Bench: " + ", ".join(f"{b['name']} ({len(b['games'])} left, {b['pass_value']:.1f}{', ' + min_tag(b['pid']) if min_tag(b['pid']) else ''})"
                                         for b in sorted(bench, key=lambda b: -b["pass_value"]))]
    o += ["", f"## Trade ideas (top 3 on what they add in {po_label}; points a week)"]
    if no_trades:
        o.append(f"No trade ideas: {no_trades}.")
    else:
        if deadline_s:
            o.append(deadline_s + ".")
        if best_offers:
            o += [f"Shown when it adds {TR['min_playoff_gain']:.1f}+ a week for you in the playoffs (best nine plus bench cover), {real_them:.1f}+ a week for them over the next {len(now_mons)} weeks, and the bot is at {real_bot}+ or inside its margin. "
                  f"Bot bench level {BOT_R:.1f}; PASS at {bot_pass}+ or within {bot_margin} ppg, FAIL over {bot_cap} apart. Injured players appear only with a return date by {dt.date.fromisoformat(TR['return_by']).strftime('%d %b')}. "
                  f"Trades take {review_days} days to go through; points before then stay with the old team, and a player you locked keeps that lock for you."]
            o += trade_head + [trade_row(f, "NEW" if f["new"] else "since " + f["since"].astimezone(NZ).strftime("%d %b")) for f in best_offers[:3]]
        else:
            o.append("No trade worth offering right now.")
        if stretch:
            o.append("Stretch (bot passes, unlikely accepted; never in the push): " + "; ".join(
                f"{' + '.join(f['give'])} for {' + '.join(f['get'])} ({f['owner']}, {f['me']:+.1f} you in the playoffs / {f['them']:+.1f} them now, bot {fair_s(f)})" for f in stretch[:3]))
    o += ["", f"## Free agents (top 5, always shown; {wpos_s})"]
    # players who'd start for you (rest of season) or add 2+ this week come first; the rest are injury cover
    fshow = sorted(ups, key=lambda u: (not (u["starts"] or u["gain"] >= CFG["min_fa_gain"]),
                                       -max(u["gain"], u["ros_lineup"]), -u["ros_gain"]))[:5]
    if fshow:
        def fpg(u):
            t = f"{u['this_fpg']:.1f} ({u['this_gp']}g)" if u["this_fpg"] is not None else "- (0g)"
            return f"{u['mu']:.1f} · {t} / {u['last_fpg']:.1f}" if u["last_fpg"] is not None else f"{u['mu']:.1f} · {t} / -"

        def rs(u):
            if not u["starts"]:
                return f"bench only ({u['ros_gain']:+.1f}/game vs your weakest bench)"
            s = f"starts: {u['ros_lineup']:+.1f}/game"
            return s

        def drop_cell(u):  # PRD v14: name the season-long drop too when it differs from this week's
            return u["drop"] + (" (season: " + u["ros_drop"] + ")" if u["ros_drop"] and u["ros_drop"] != u["drop"] else "")

        o += ["| Add | Pos | Team | Games left | Per game: blend · this yr / last yr | This week | Rest of season | Drop | Claim | |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for u in fshow:
            o.append(f"| {u['add']} | {u['pos']} | {u['team']} | {u['left']} | {fpg(u)} | {u['gain']:+.1f} | {rs(u)} | {drop_cell(u)} | "
                     f"{u['wlabel'] or 'free'} | {'NEW' if u['new'] else ''} |")
        o.append("Per game: the blend the brief ranks on (last season counts as 5 games); last yr shows - under 10 games played. "
                 "This week = gain to your best lineup this week. Rest of season = gain to your best 9-man lineup over the season "
                 "(starts = he'd be in it, bench = injury cover only).")
    else:
        o.append("No healthy free agents pass the minutes filter.")
    o += ["", f"## IR ({ir_free} of {ir_slots} slots free)"]
    for b, how, other in ir_fixes:
        o.append(f"- No longer qualifies: {b}" + (" (open bench spot: just move him)" if how == "open" else f" (swap with {other})" if how == "swap" else f" (drop {other})" if how == "drop" else ""))
    if ir_now:
        o.append(f"- Qualify now (Out/Sus/DNR): {', '.join(ir_now)}" + ("" if ir_move or ir_fixes else ". Leave them where they are: nobody worth +2 needs the spot"))
    if stash:
        o.append("- Injured free agents worth stashing: " + "; ".join(f"{x['name']} ({x['pos']}, {x['team']}, {x['mu']:.1f}/game{': ' + x['note'] if x['note'] else ''})"
                                                                     + (f" [{x['wlabel']}]" if x["wlabel"] else "") for x in stash[:3]))
    if not ir_now and not stash and not ir_fixes:
        o.append("- Nothing to do.")
    o += ["", "## Injuries (my roster)"]
    for r in inj_rows or []:
        dn = f"; miss chance next game {r['dnp_next']:.0%}" if r["dnp_next"] is not None else ""
        ov = f"; override: {r['override']}" if r["override"] else ""
        o.append(f"- {r['name']} ({r['team']}, {r['where']}): Sleeper {r['sleeper']}; ESPN {r['espn']}{dn}; next tip {r['next_tip'] or '-'} NZ, {r['left']} left{ov}")
    if not inj_rows:
        o.append("- None flagged.")
    if wp and wp.get("missing"):
        o += ["", f"## Win probability vs {wp['opp']}: off this week",
              f"Needs {wp['opp']}'s locked total. Sleeper's public matchup points don't show his locks, so they can't be used.",
              f"Add `\"opponent_total\": {{\"{wk_start}\": <his total>}}` to settings.json; until then the lock calls use the points rule."]
    elif wp:
        age_s = (f", given {wp['asof'].astimezone(NZ).strftime('%a %d %b %H:%M')} NZ, {(now - wp['asof']).total_seconds() / 3600:.0f} h ago"
                 if wp.get("asof") else "")
        o += ["", f"## Win probability vs {wp['opp']} (to beat {wp['opp_total']:.1f}; source: {wp['source']}{age_s})"]
        if wp.get("stale"):
            o.append(f"**Out of date** ({wp['stale']}): shown for information only; lock calls and lineup use the points rule.")
        if wp.get("benched"):
            o.append(f"Listed as open but now on his bench (left out): {', '.join(wp['benched'])}.")
        if wp.get("unlisted"):
            o.append(f"Starting now but not in the open list (locked, or moved in since?): {', '.join(wp['unlisted'])}.")
        o += [
              f"Banked {wp['fixed']:.1f} in locked slots; {len(wp['calls']) + wp['skipped']} open starters simulated, {wp['n']} weeks.",
              (f"{wp['opp']}: {wp['opp_total']:.1f} banked + {len(wp['opp_named'])} open starter(s) simulated ({', '.join(wp['opp_named'])}); "
               f"expected final {wp['opp_mean']:.1f}." if wp["opp_named"] else
               f"{wp['opp']}: {wp['opp_total']:.1f}, treated as final"
               + (" (fully locked)." if wp["opp_open"] == [] else " (open starters not given: win chance may be too high).")),
              f"- Points rule calls: {wp['p_ev']:.1%}",
              f"- Best calls ({'not used: data out of date' if wp.get('stale') else 'in use' if CFG.get('objective') == 'win' else 'shown only; objective is points'}): {wp['p_best']:.1%}",
              f"- Lock everything lockable now: {wp['p_all']:.1%}"]
        if wp.get("opp_can_chase") and wp["p_rule"] - wp["p_best"] >= 0.005:
            o.append(f"- These assume {wp['opp']} chases (passes on scores he'd normally lock because he's behind). If he doesn't, it's {wp['p_rule']:.1%}.")
        if wp["calls"]:
            o += ["", "| Player | Points rule | Win-chance call |", "|---|---|---|"]
            for n_, c in wp["calls"].items():
                o.append(f"| {n_} | {'LOCK' if wp['ev'][n_] else 'PASS'} | **{'LOCK' if c else 'PASS'}**{'' if c == wp['ev'][n_] else ' (differs)'} |")
        if wp.get("lineup"):
            cur_p = max(wp["p_best"], wp["p_ev"])
            verdict = (" Keep your current lineup: the swap adds expected points but lowers the chance of winning."
                       if wp["lineup"]["p"] < cur_p - CFG["winprob_min_gain"] and not wp.get("stale") else "")
            o.append(f"- Suggested lineup ({', '.join(wp['lineup']['moves'])}): {wp['lineup']['p']:.1%} vs {cur_p:.1%} now.{verdict}")
        else:
            o.append("- Your current lineup is already the suggested one.")
        unk = [r["name"] for r in me.values() if r["lock"] and r["slot_seen"] is None and r["pid"] in starters and r["pid"] not in locked_pids]
        if unk:
            o.append(f"- Assumes {', '.join(unk)} played his latest game in a starting slot (not known yet). If it was a bench game, this win chance is too high.")
    if WARN:
        o += ["", "## Data warnings"] + [f"- {w}" for w in WARN]
    o += ["", f"_Model: per-game mean blends last season's FP/game (weight {CFG['prior_weight_games']} games) with this season's games"
               + (f", then {CFG.get('sleeper_proj_weight', 0):.0%} Sleeper's game projection ({len(sproj)} players)" if sproj else "")
               + "; lock threshold = value of passing under optimal stopping, with each game's miss chance; "
               + ("an unlocked starter's last game counts at week's end. " if AUTO_LAST else "an unlocked starter scores 0 at week's end. ") + "Scoring read from the league._"]
    text = "\n".join(o)
    open(os.path.join(args.out, "brief.md"), "w").write(text)
    filed = []
    if not args.now:
        # calls.json: every run's lock calls and win chance, for the weekly scorecard (--review)
        cp_ = os.path.join(HERE, "calls.json")
        CALLS = json.load(open(cp_)) if os.path.exists(cp_) else {}
        CALLS, done_weeks = split_calls(CALLS, wk_start)
        for k_, v_ in done_weeks.items():  # PRD v15: finished weeks are filed, not deleted
            os.makedirs(os.path.join(HERE, "history"), exist_ok=True)
            json.dump({k_: v_}, open(os.path.join(HERE, "history", f"calls-{k_}.json"), "w"), indent=1)
            filed.append(f"history/calls-{k_}.json")
        CALLS.setdefault(wk_start.isoformat(), []).append(dict(
            t=now.isoformat(timespec="minutes"),
            calls=[dict(name=r["name"], score=r["score"], date=r.get("date"), call=r["call"], threshold=r["threshold"], left=r["left"]) for r in lock_rows],
            win=(max(wp["p_best"], wp["p_ev"]) if wp and not wp.get("missing") else None),
            win_stale=bool(wp and wp.get("stale")),
            actions=[a for _, a in actions[:8]]))
        json.dump(CALLS, open(cp_, "w"), indent=1)
        json.dump(dict(t=now.isoformat(timespec="minutes"), trades=[tkey(f) for f in best_offers[:10]], adds=[u["add"] for u in fshow],
                       first_seen=new_first), open(sp_, "w"), indent=1)
        LJ["snapshots"] = snaps[-200:]
        LJ.setdefault("answers", answers)
        json.dump(LJ, open(lj_path, "w"), indent=1)
    json.dump(dict(week=week, now=now.isoformat(), actions=[a for _, a in actions], lock=lock_rows, changes=changes,
                   upgrades=fshow, free_agents_checked=[dict(add=u["add"], gain=round(u["gain"], 1), ros_lineup=round(u["ros_lineup"], 1),
                                                             starts=u["starts"], claim=u["wlabel"] or "free") for u in ups],
                   waiver_priority=my_wpos, minutes_flags=minutes_flags, proj_alarms=proj_alarms, week_ahead=ahead, quiet=quiet, missed_run_gap_h=gap_h, stale_notes=stale_notes, trade_ideas=best_offers[:5], stretch=stretch[:3], stash=stash[:3], ir_now=ir_now, ir_bad=ir_fixes, trade=trade[:10], injuries=inj_rows, warnings=WARN),
              open(os.path.join(args.out, "brief.json"), "w"), indent=1, default=str)
    print(text)
    if filed:
        print("\nHISTORY FILES: save these to the Project BEFORE calls.json: " + ", ".join(filed))


if __name__ == "__main__":
    main()
