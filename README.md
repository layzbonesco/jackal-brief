# Jackal League daily brief (v2)

Read-only tool for Asher's (iAshy) Sleeper NBA league "Jackal League 2🔥" (id 1424057836706516992).
The first Jackal League (id 1407696869110358016) was cancelled and restarted on 7 Nov 2026. Its state was deleted on 30 Nov 2026.
It reads Sleeper and ESPN, scores players under the league's own scoring, and writes a lock / lineup / upgrade brief.
It never changes anything in Sleeper: locks, lineups, adds and trades are done by hand in the app.

## Where things live
- **Code** (this repo, `layzbonesco/jackal-brief`): `brief.py`, `config.json`, `README.md`, `RUNBOOK.md`. The repo is public: no tokens, VPS details or other secrets here.
- **State** (claude.ai Project "Sleeper", folder `jackal-brief/`): `locks.json` (scores Asher has locked, keyed by the Monday of the US week),
  `overrides.json` (manual injury calls), `lineup.json` (lineup snapshots and answers), `calls.json` (calls log), `scan.json` (what the last run suggested),
  `docs.json` (the link to each week's brief doc). The scheduled runs execute the Project copy of `brief.py` and `config.json`.
- **Tuning** (same Project folder): optional `settings.json` next to `brief.py` overrides values in `config.json` (nested sections like `dnp` merge key by key), so changing a tuning dial doesn't need a code change.

## Usage
```
python3 brief.py [--now 2026-10-29T20:20:00Z] [--out DIR]   # daily brief -> DIR/brief.md + brief.json
python3 brief.py --league                                     # every roster compared (Tuesday edition)
python3 brief.py --trades                                     # trades that pass the league's trade bot and help both sides
python3 brief.py --review [<Monday>]                          # a week's lock scorecard (default last week)
python3 brief.py --selftest                                   # checks the lock math against a simulation
```
Python 3.9+, standard library only. Scheduled runs follow RUNBOOK.md. Copy the state files from the Project next to `brief.py` before running.

Other scripts (not used by the daily runs):
- `backtest/backtest_fetch.py` and `backtest/backtest_wlv.py`: the 2 Nov 2026 weekly-lock-value backtest (result in the Project, `BACKTEST-WLV-2026-11-02.md`). They `import brief`, so copy them next to `brief.py` and `config.json` to run.
- `draft/board.py`: draft board ranked by FP/g in league scoring. `python3 board.py <last-season stats.json> <this-season stats.json> <out.csv>`. Replacement level is hard-coded for 16 teams (`rows[143]`): change it to teams × 9 − 1 for another league size.

## League facts
- 10 teams, points scoring, Lock-in mode, matchup week Mon-Sun US Eastern (closes Mon 17:59 NZ; 16:59 from mid-March, 15:59 from April). Started in week 5.
- Lock-in: one game per player counts per week. After a starter plays, lock or pass before his next game.
  An unlocked starter gets his team's final game of the week (0 if he didn't play). Bench games can't be locked. Locked players' slots are frozen.
- Lineup: PG SG G SF PF F C UTIL UTIL + 5 bench + 2 IR (Out, Suspended and DNR players allowed). Waivers: reverse standings, clear in 2 days. Trade deadline week 18, playoffs from week 22 (6 teams). Draft picks can be traded.
- Scoring is read from the league each run (pts 0.5, reb 1, ast 1, stl 2, blk 2, to -1, 3PM 0.5, DD 1, TD 2, 40/50-pt bonus 2 each, flagrant/technical -2).

## Model
- **Per-game mean**: last season's FP/game (Sleeper season stats, players with 10+ games; else this season's Sleeper projection; else 12),
  blended with this season's games as if last season were 5 games (`prior_weight_games`). Spread blends 28% of the mean with observed spread, minimum 5.
- **Miss chance per game**: overrides.json first, then the ESPN injuries feed (Out / Day-To-Day / Questionable...; "expected to miss time" means every game this week), then Sleeper's status, else 5%.
- **Lock threshold** = value of passing, by optimal stopping over the remaining games: work back from the last game.
  Lock if the score is at least that value. Calls within 2 points are marked close.
- **Lock window** (PRD v12): a game stops being lockable as soon as his team plays again, even a game he sits.
  The brief then marks it EXPIRED (Sleeper counts the 0 as his latest game) and values him on his remaining games.
- **Win probability** (`objective: "win"`, the default): for every starter with a lockable score, the brief simulates the rest of the week (12,000 weeks)
  for every combination of locks, on the same simulated weeks, and uses the calls that best beat the opponent's total (only when that beats the points rule by
  `winprob_min_gain`, 3 points). A trailing opponent is simulated on the points rule and passing on everything he can still lock, and the better one for him counts (PRD v15). The opponent's locked total and his unlocked starters are set each week in settings.json (`opponent_total`, `opponent_open`, keyed by the Monday).
  Sleeper's matchup points can't be used: they add up each starter's latest game, not what was locked. Without them, win mode is off and "Do now" asks.
- **Banked points** = every lock in locks.json for the week, including players since traded or dropped.
- **Bench games can't be locked.** Sleeper keeps no record of which slot a player was in, so every run appends a snapshot to `lineup.json`.
  A game counts as a starting-slot game if a snapshot was taken while it was live, or the snapshots just before and after it agree. Otherwise "Do now" asks.
- **Lineup**: locked starters and players whose game is live are frozen; the best layout of the open slots is found by assignment. Changes under 2 points are shown as optional.
- **Trade ideas** (PRD v15): 1-for-1, 2-for-1, 1-for-2 and 2-for-2 with every team, checked with the league trade bot's formula (value above bench level × injury band;
  PASS at 70+ or within 1.5 ppg) and ranked on points a week in the fantasy playoffs (weeks 22-24, week 22 at half weight):
  - each player's expected locked score per week, from the real NBA schedule (Sleeper's season feed), his missed games and second nights, and the brief's average blended with Sleeper's projections for those weeks;
  - a one-third cut for players on the eight worst NBA teams (late-season shutdowns);
  - best nine plus a third of the next three, for injury cover;
  - injured players count from their return date (ESPN's note, or `"back"` in overrides.json); no date by `return_by` means never offered;
  - the other side's gain is over the next `now_weeks` weeks. All dials are in config.json `trades`.
- **Free agents** (PRD v6): active, not rostered, 2+ games at 18+ minutes or last season 22+ FP/game. Top 5 always shown with:
  - per game: the blend, this season (games) and last season;
  - this week: lineup gain with him in place of one of the 4 weakest bench players;
  - rest of season: gain to the best 9-man lineup on long-run values ("starts"), or "bench only" with his edge over the weakest bench player;
  - claim: "waiver (clears ... NZ)" if dropped under `waiver_clear_days` ago (Sleeper transactions), "waiver (team played today)", or free. The header shows the waiver priority.
- **Reliability and freshness** (PRD v7):
  - A gap of over 30 h since the last snapshot in lineup.json puts "runs were missed" first in Do now.
  - ESPN injury notes expire. A note is ignored once he has played since, once the game a one-game note names has been played, or once the weeks it stated have passed. Open-ended notes over 14 days old drop to 60%. The trade bot's band still uses the raw note, as the bot does.
- **Week ahead** (PRD v7): before the first game of the US week, the brief shows games per player (4-game players), both lineups' games and expected points, and the best adds with waiver timing.
  - Win mode runs with the opponent at 0 banked and all his starters open, which is a fact before his first game.
  - If Sleeper still shows last week, the next week's matchup is used.
- **Repeats** (PRD v7): `scan.json` keeps when each idea was first seen. At most one trade idea is in Do now, for a day (`trades.repeat_hours`). Free-agent ideas leave Do now (and the push) after `repeat_days` (2) unless their gain moves 1.0+.
- **IR**: a "move X to IR" action only when a slot is free and an add worth +2 needs the bench spot (PRD v15); injured free agents worth stashing.
- **History** (PRD v15): calls.json keeps this week and last week. Older weeks go to `history/calls-<Monday>.json`, which `--review <Monday>` reads.
- Data warnings (a failed feed, our score differing from Sleeper's by more than 0.5) are listed at the end of the brief.

## Known limits
- Sleeper's stats endpoints (`api.sleeper.com/stats/...`) and ESPN's feeds are unofficial and could change.
- Flagrant and technical fouls aren't in the game stats, so those rare -2s are missed (a warning shows if Sleeper's score differs).
- The free agents' "Rest of season" column still blends in this week's Sleeper projections, which swing with short-term injuries. Trade values don't (PRD v15).
- Return dates from re-check notes are a guess (re-check + `recheck_extra_days`).
- Waiver "clears" times are approximate: Sleeper clears waivers when its waiver run processes.
