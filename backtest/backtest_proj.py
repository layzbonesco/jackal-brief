"""PRD v11 backtest: brief's own per-game mean vs Sleeper's per-game projection vs the blend, on real games.

Usage: python3 backtest/backtest_proj.py [first_week] [last_week]   (Sleeper weeks; default 5 8 = league weeks 5-8)
Only games with minutes and a Sleeper projection count. Each game's brief mean uses data from before that game only.
Rostered = on a Jackal League 2 roster now (IR included). League scoring.
"""
import sys, os, json, collections, statistics as S
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import brief as B

W0, W1 = (int(sys.argv[1]), int(sys.argv[2])) if len(sys.argv) > 2 else (5, 8)
L = B.CFG["league_id"]
season = int(B.CFG["season"])
fp = B.make_fp({k: v for k, v in B.http(B.SLEEPER + f"league/{L}")["scoring_settings"].items() if v})
k = B.CFG["prior_weight_games"]

prior = {}
for r in B.http(B.SLEEPER2 + f"stats/nba/{season - 1}?season_type=regular"):
    st = r.get("stats") or {}
    if (st.get("gp") or 0) >= B.CFG["prior_min_gp"]:
        prior[r["player_id"]] = fp(st) / st["gp"]

logs, proj = collections.defaultdict(list), {}
for w in range(1, W1 + 1):
    for r in B.http(B.SLEEPER2 + f"stats/nba/{season}/{w}?season_type=regular"):
        st = r.get("stats") or {}
        if r.get("date") and (st.get("min") or 0) > 0:
            logs[r["player_id"]].append((r["date"], fp(st), w))
    if w >= W0:
        for r in B.http(B.SLEEPER2 + f"projections/nba/{season}/{w}?season_type=regular"):
            st = r.get("stats") or {}
            if r.get("date") and st and (st.get("gp") or 0) > 0:
                proj[(r["player_id"], r["date"])] = fp(st)
rostered = {p for r in B.http(B.SLEEPER + f"league/{L}/rosters") for p in (r["players"] or []) + (r.get("reserve") or [])}

rows = []  # (rostered, brief, sleeper, actual, week)
for pid, gl in logs.items():
    gl.sort()
    for i, (d, a, w) in enumerate(gl):
        if W0 <= w <= W1 and (pid, d) in proj:
            b = (k * prior.get(pid, B.CFG["baseline_fp"]) + sum(x[1] for x in gl[:i])) / (k + i)
            rows.append((pid in rostered, b, proj[(pid, d)], a, w))


def report(name, rs, wt):
    if len(rs) < 2:
        print(f"{name}: too few games ({len(rs)})")
        return
    mae = lambda f: S.mean(abs(f(b, s) - a) for _, b, s, a, _ in rs)
    print(f"{name}: n={len(rs)}  average miss  brief {mae(lambda b, s: b):.2f}  sleeper {mae(lambda b, s: s):.2f}  "
          f"blend {mae(lambda b, s: B.blend_mu(b, s, wt)):.2f}  | bias brief {S.mean(b - a for _, b, s, a, _ in rs):+.2f}  "
          f"sleeper {S.mean(s - a for _, b, s, a, _ in rs):+.2f}")


wt = B.CFG.get("sleeper_proj_weight", 0.5)
print(f"Sleeper weeks {W0}-{W1}, blend weight {wt}")
report("all players", rows, wt)
ros = [r for r in rows if r[0]]
report("rostered", ros, wt)
for w in range(W0, W1 + 1):
    report(f"  rostered week {w}", [r for r in ros if r[4] == w], wt)
report("rostered stars (25+)", [r for r in ros if (r[1] + r[2]) / 2 >= 25], wt)
print("weight sweep (rostered):", "  ".join(
    f"{x}: {S.mean(abs(B.blend_mu(b, s, x) - a) for _, b, s, a, _ in ros):.3f}" for x in (0, 0.25, 0.4, 0.5, 0.6, 0.75, 1)))
