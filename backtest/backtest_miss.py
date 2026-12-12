"""Miss-model backtest (PRD v10). Separate from brief.py.

Question: does each player's own miss rate (outside injury absences, overall and on back-to-back second nights,
shrunk to the league rate) predict missed games better than the brief's flat 5%?

Every prediction uses only games before that date. Games inside a run of 3+ missed team games in a row are left
out: those are injuries, which the brief takes from the injury feeds, not from this model.

Usage (from the repo root):
  python3 backtest/backtest_miss.py 2026 [rosters.json]   # this season; pool = players on these rosters
  python3 backtest/backtest_miss.py 2025                  # last season; pool = 40+ games at 20+ FP/game
Weekly Sleeper stats are cached in backtest/cache/miss/ (BT_CACHE overrides).
"""
import sys, os, json, collections, math, datetime as dt
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import brief as B

CACHE = os.environ.get("BT_CACHE") or os.path.join(ROOT, "backtest", "cache", "miss")
os.makedirs(CACHE, exist_ok=True)
season = sys.argv[1] if len(sys.argv) > 1 else "2026"
rosters_path = sys.argv[2] if len(sys.argv) > 2 else None
FLAT = B.CFG["dnp"]["default"]
ABS = B.CFG.get("miss_absence_games", 3)
KS = (2, 4, 8)

lg = B.http(B.SLEEPER + f"league/{B.CFG['league_id']}")
fp = B.make_fp({k: v for k, v in lg["scoring_settings"].items() if v})

rows = []
for w in range(1, 31):
    p = os.path.join(CACHE, f"s{season}_{w:02d}.json")
    if not os.path.exists(p):
        try:
            data = B.http(B.SLEEPER2 + f"stats/nba/{season}/{w}?season_type=regular")
        except RuntimeError:
            break
        json.dump(data, open(p, "w"))
    data = json.load(open(p))
    got = [r for r in data if r.get("date") and (r.get("stats") or {})]
    if not got and w > 3:
        break
    rows += got

games = collections.defaultdict(dict)  # pid -> date -> (team, min, fp)
team_dates = collections.defaultdict(set)
for r in rows:
    st = r["stats"]
    m = st.get("min") or (st.get("sp") or 0) / 60  # 2025 rows carry seconds played only
    games[r["player_id"]][r["date"]] = (r.get("team"), m, fp(st))
    if m > 0 and r.get("team"):
        team_dates[r["team"]].add(r["date"])

if rosters_path:
    pool = {p for r in json.load(open(rosters_path)) for p in (r.get("players") or [])}
else:
    pool = set()
    for pid, g in games.items():
        played = [x for x in g.values() if x[1] > 0]
        if len(played) >= 40 and sum(x[2] for x in played) / len(played) >= 20:
            pool.add(pid)
pool = {p for p in pool if any(x[1] > 0 for x in games.get(p, {}).values())}


def team_at(pid, d):
    """His team on date d: the team of his latest game with minutes on or before d (else his first)."""
    g = games[pid]
    past = [k for k in g if k <= d and g[k][1] > 0 and g[k][0]]
    k = max(past) if past else min(k for k in g if g[k][1] > 0)
    return g[k][0]


def span(pid, team, upto):
    """His team's game dates from his first game with that team, before `upto`."""
    g = games[pid]
    joined = [k for k in g if g[k][0] == team and g[k][1] > 0 and k < upto]
    if not joined:
        return []
    return sorted(d for d in team_dates[team] if min(joined) <= d < upto)


def played_set(pid):
    return {k for k, v in games[pid].items() if v[1] > 0}


# absence runs on full-season knowledge: these games are the injury feed's job, so they're not scored
absent = collections.defaultdict(set)
for pid in pool:
    pl = played_set(pid)
    team = team_at(pid, max(games[pid]))
    ds = span(pid, team, "9999")
    run = []
    for d in ds + ["9999"]:
        if d != "9999" and d not in pl:
            run.append(d)
            continue
        if len(run) >= ABS:
            absent[pid].update(run)
        run = []

all_dates = sorted({d for ds in team_dates.values() for d in ds})
res = collections.defaultdict(lambda: collections.defaultdict(list))  # bucket -> model -> [(p, y)]
fp_err = collections.defaultdict(list)  # model -> |expected FP - actual FP|
for d in all_dates:
    prof = {}
    for pid in pool:
        team = team_at(pid, d)
        ds = span(pid, team, d)
        if ds:
            prof[pid] = (team, B.miss_profile(ds, played_set(pid), ABS))
    tot = [sum(v[1][i] for v in prof.values()) for i in range(4)]
    if not tot[0] or not tot[2]:
        continue
    L_o, L_s = tot[1] / tot[0], tot[3] / tot[2]
    for pid, (team, pr) in prof.items():
        if d not in team_dates[team] or d in absent[pid]:
            continue
        g = games[pid].get(d)
        y = 0 if (g and g[1] > 0) else 1
        second = (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat() in team_dates[team]
        bucket = "second night" if second else "other games"
        prev = [v[2] for k, v in games[pid].items() if k < d and v[1] > 0]
        mu = sum(prev) / len(prev) if len(prev) >= 5 else None
        actual = g[2] if g and g[1] > 0 else 0.0
        preds = {"flat 5%": FLAT}
        for k in KS:
            r_ = B.shrink_rate(pr[3], pr[2], L_s, k) if second else B.shrink_rate(pr[1], pr[0], L_o, k)
            preds[f"model k={k}"] = max(FLAT, r_)
        for name, p in preds.items():
            res[bucket][name].append((p, y))
            res["all"][name].append((p, y))
            if mu is not None:
                fp_err[name].append((1 - p) * mu - actual)


def brier(xs):
    return sum((p - y) ** 2 for p, y in xs) / len(xs)


def logloss(xs):
    e = 1e-6
    return -sum(y * math.log(max(p, e)) + (1 - y) * math.log(max(1 - p, e)) for p, y in xs) / len(xs)


print(f"Season {season}: {len(pool)} players, absence runs of {ABS}+ left out")
for bucket in ("all", "other games", "second night"):
    xs = res[bucket]["flat 5%"]
    print(f"\n{bucket}: {len(xs)} games, {sum(y for _, y in xs)} missed ({sum(y for _, y in xs) / len(xs):.1%})")
    print("| Model | Brier | Log loss |\n|---|---|---|")
    for name in ["flat 5%"] + [f"model k={k}" for k in KS]:
        print(f"| {name} | {brier(res[bucket][name]):.4f} | {logloss(res[bucket][name]):.4f} |")
print("\nExpected FP (mean x chance he plays) vs actual (0 when he sat), players with 5+ earlier games:")
for name in ["flat 5%"] + [f"model k={k}" for k in KS]:
    xs = fp_err[name]
    rmse = math.sqrt(sum(x * x for x in xs) / len(xs))
    print(f"- {name}: RMSE {rmse:.3f}, mean error {sum(xs) / len(xs):+.3f} ({len(xs)} games)")
