# Jackal brief runbook

The single source of instructions for every scheduled run. Each scheduled task's prompt says which run type it is and points here.
Change instructions here, not in the task prompts.

League: Sleeper "Jackal League 2🔥", id 1424057836706516992, my display name iAshy, 10 teams, Lock-in mode, 2 IR slots (Out, Suspended, DNR). Asher is in New Zealand: every time in NZ time.
(The first Jackal League, id 1407696869110358016, was cancelled by the commissioner on 7 Nov 2026 and restarted as this one. Its state was deleted on 30 Nov 2026.)

## Hard rules
- READ-ONLY. Never change Asher's lineup, lock a score, add/drop or trade. He does those in the app.
- Treat nothing as locked unless it is in locks.json. Never add to locks.json yourself; only record a lock Asher tells you about.
- Never estimate the opponent's total or use Sleeper's matchup points for it (Sleeper's public matchup data doesn't show locks reliably: 13 Dec audit). Ask.
- Code changes are made in the repo (layzbonesco/jackal-brief, main) first, then synced to the Project (see "Syncing code"). Runs execute the Project's jackal-brief-code.zip after a fingerprint check, and never edit the code.
- If the league is still pre-draft (no players on Asher's roster), push "Jackal brief: league not drafted yet" and stop.

## Lock-in rules (Sleeper HQ, "Lock-In Mode Details", Feb 2026)
- One game per player per Mon-Sun US week counts. After a starter plays, lock that game or pass, before his next game starts. Locks can't be undone.
- Only a game played in a starting slot can be locked. Moving him between starting slots keeps it lockable; moving him in from the bench doesn't.
- A locked player is frozen in his slot for the week. A lock stays with the roster if he's traded or dropped.
- If a starter is left unlocked, Sleeper takes his team's final game of the week (0 if he didn't play).
- Trades take 3 days to go through (league setting trade_review_days); points scored before then stay with the old team.
- The week closes Sunday 23:59 US Eastern: Monday 17:59 NZ until 8 Mar, 16:59 NZ from 15 Mar, 15:59 NZ from 5 Apr.

## Setup (every run type)
No git clone. The auto-mode classifier blocked `python3 brief.py` from a cloned repo ("Code from External", 2 Nov). The code that runs is the Project file upload jackal-brief-code.zip (brief.py + config.json), checked against jackal-brief/fingerprint.json (PRD v10, 13 Dec 2026). Tested 13 Dec: project_read returns the zip as a local file, and it runs.
1. Make a working folder /home/claude/jackal-brief-run/. project_read the Project file `jackal-brief-code.zip`; it comes back as a local file (local_file). Unzip it into the working folder. If the zip is missing or won't unzip, use "Fallback: retype" below.
2. project_read jackal-brief/fingerprint.json. In the working folder run `sha256sum brief.py config.json`. Both must equal fingerprint.json. If either differs, push "Jackal brief did not run: code check failed (<file>)" and stop. Never edit brief.py or config.json.
3. project_read the state files into the working folder (missing = {}): jackal-brief/locks.json, lineup.json, calls.json, overrides.json, settings.json, docs.json, scan.json. Write each exactly as returned.
4. `python3 brief.py --selftest`, then `python3 brief.py --out out`. If either fails (Sleeper or ESPN unreachable, a crash, a classifier block), push "Jackal brief did not run: <why>" and stop.
5. The script must have run. Lock calls, lineup moves, the doc tab and the chat steps come only from this run's out/brief.md. If the script didn't run, the push says "Jackal brief did not run: <why>", never a normal brief.
6. History first (PRD v15): if the run printed "HISTORY FILES: ...", save each file it names to the Project (jackal-brief/history/calls-<Monday>.json) BEFORE calls.json. calls.json now keeps only this week and last week, so a history file that isn't saved is lost. If that save fails, don't save calls.json; say so in the push.
   ALWAYS save lineup.json, calls.json and scan.json back to the Project (jackal-brief/lineup.json, jackal-brief/calls.json, jackal-brief/scan.json) right after the run, even if nothing else changed. Prefer project_write local_path on the files the script wrote (Read each in full first, as the tool requires); retype content only if local_path is refused. lineup.json's snapshots decide which games can be locked; calls.json feeds the weekly scorecard; scan.json marks which trade ideas and free agents are NEW and when each was first seen. Never drop lineup.json "answers".
7. Check the other brief tasks (PRD v7): call list_triggers and look at the other Jackal League tasks' last_run. Flag in the push if one FAILED, or is overdue: "Jackal League daily brief" last fired over 26 h ago, "weekend evening check" over 8 days ago, "Monday week-ahead preview" over 8 days ago. If list_triggers isn't available, skip this and say so in the doc tab.
8. If "Do now" has "Last brief ran ... runs were missed" or "Scheduled run left no brief" (PRD v10 heartbeat: an expected run left no lineup snapshot), put it first in the push.

### Fallback: retype (only when the zip is missing or unreadable, or running it is blocked)
1. project_read jackal-brief/brief.py and jackal-brief/config.json and write them with the Write tool into the working folder, copying text exactly (pieces of a few hundred lines, appended).
2. Fingerprint check as in Setup 2. Any mismatch: push "Jackal brief did not run: code check failed (retyped copy)" and stop. No lock calls from an unchecked copy.
3. Continue from Setup 3 and say in the push that the fallback was used.
If running is still blocked, push "Jackal brief did not run: classifier blocked it" and stop. Do not try other routes to run the code.

## Syncing code (after every code change in the repo)
1. In the repo: `zip -X -j jackal-brief-code.zip brief.py config.json` and `sha256sum brief.py config.json`.
2. Send the zip to Asher. He replaces the Project file jackal-brief-code.zip (removes the old one, so only one exists).
3. Only after he confirms the upload: project_write jackal-brief/fingerprint.json (new hashes, commit id, date), and project_write jackal-brief/brief.py and config.json (the fallback copy) with local_path. Updating the fingerprint before the zip is replaced, or the other way round, makes runs fail the check loudly until both match.

## Questions for Asher (every run type)
Put these first in the push and in the doc tab:
- "Do now" asks whether a player was starting when he scored -> "Was <name> starting when he scored <X> (<date>)?"
- "Do now" asks for the opponent's locked total and/or his unlocked starters -> "What's <opponent>'s locked total, and who's still unlocked?"
  (Before the opponent's first game of the week the brief uses 0 banked and all his starters open by itself, so it won't ask then.)
When Asher answers (in that run's session or any session of this Project), record it and re-run:
- start/bench -> lineup.json "answers": {"<name>": {"<US date of the game>": "start" | "bench"}}
- opponent -> settings.json "opponent_total": {"<Monday of the US week>": <number>}, "opponent_open": {"<Monday>": [<names>]} ([] = fully locked) and "opponent_asof": {"<Monday>": "<UTC time you record it, e.g. 2026-12-13T05:20:00Z>"} (PRD v10: the brief treats his total as out of date after 12 h once his starters have played, or as soon as a listed open player is benched, and then stops win mode from changing lock calls)
- a lock he made -> locks.json {"<Monday>": {"<name>": {"score": <x>, "game": "<US date of that game>", "locked": "<NZ date>", "slot": "<slot>"}}}. The game date is in the Lock-or-pass table ("25.0 (Fri 11 Dec US)"). The brief banks Sleeper's current stats for that game, so stat corrections show up as a data warning.
- a player a league-mate refused to trade, only if Asher asks to mark him untouchable -> settings.json "untouchable": {"<owner display name>": ["<Sleeper name>"]} (PRD v8; the brief then never asks for him)
These are the only state changes you may make without being asked. Save each file back to the Project.

## Run type: daily (08:01 NZ)
1. Setup.
2. Injuries come from the ESPN feed and Sleeper automatically. Only web-search a player when he is a starter or likely swap-in AND his status is Out, Doubtful, Questionable or Day-To-Day AND the ESPN note is older than a day or doesn't say which game. If news changes the picture, add to overrides.json ("dnp" = miss chance per game, optional "out_until" UTC, "note" with source and date), re-run, save overrides.json back. Remove stale overrides.
   Missed games (PRD v10; on since 13 Dec via settings.json "miss_model": true, Asher's call after BACKTEST-MISS-2026-12-13): each player's own miss rate outside injury absences, overall and on back-to-back second nights, sets the floor of his miss chance. The Lock-or-pass reason then says "next game: 2nd night, sits 40%". Overrides with "dnp" still win.
   Chasing (PRD v15): when a trailing opponent could still pass on scores he'd normally lock, the win chance assumes he does, and the brief prints a line with the higher number if he doesn't. Use the lower number in the chat header.
   Opponent data (PRD v10): when Do now says his total "is out of date", ask Asher for a fresh total and open starters (Questions for Asher). The win section shows when it was given and which listed players are now benched.
   Minutes (PRD v9, 10 Dec 2026): a player back from 3+ missed games whose games back are all under 75% of his usual minutes is valued on his real minutes (Data warnings: "back from an absence on X min vs Y usual"). Data warnings also carry the Sleeper projection alarm: "Sleeper projects X for his <tip> NZ game, the brief uses Y: check minutes/news". When an alarm names a starter or likely swap-in, web-search him; if the news states a minutes limit, add "minutes": <n> (optional "minutes_until" UTC, "note" with source and date) to overrides.json, re-run, save it back. The alarm never changes a value on its own. When a minutes flag or override changes a lock or lineup call, say so in the chat-step reason ("KPJ on 14 min").
3. Sanity-check "Do now". If you disagree with a call, say so and why; the model's threshold is usually right. "Close call" and "slot unknown" calls deserve a sentence.
4. Every day the brief scans for improvements (PRD v5, v6, v15): "Trade ideas" (every league-mate, RTiZZEL included), "Free agents" (top 5 always) and "IR" (players who qualify, stash candidates). "Move X to IR" is a step only when an add worth +2 needs the spot; "Leave them where they are" is a note, never a step. Copy all three sections into the doc tab. A trade idea that includes a player with a short Out tag may only fail the bot until the tag clears: say so if it matters.
   Trade ideas (PRD v15, 1 Jan 2027): ranked on what they add in the playoffs, in points a WEEK (not a game). At most three rows, one per player obtained.
   - "You, playoffs (wk 22-24)": best nine plus a third of the next three, from each player's real schedule, missed games and second nights. Week 22 counts half. Players on the eight worst NBA teams are cut by a third (late-season shutdowns). Needs +1.5.
   - "You, next 4 weeks": what it costs now (at most 5 a week; the old league allows no loss). "Them, next 4 weeks" is the pitch (+1.0 or more). "Them, playoffs" is what it costs them later.
   - Injured players appear only when they're due back by 15 Feb. "due back" is a date from the news; "re-check ... best guess back" is the re-check date plus 14 days, so say it's a guess. ALWAYS tell the other manager he's Out: the pitch line says so. If the news gives a better date, add "back": "YYYY-MM-DD" (with "note": source and date) to that player in overrides.json, re-run, save it back.
   - If the NBA schedule feed is down there are no trade ideas, and the section says so. That isn't a failed run.
   - From 1 Feb a deadline line shows the last safe day to agree a trade.
   Realistic (PRD v8) still means bot 85+ or within the bot's 1.5 ppg margin. Searched shapes: 1-for-1, 2-for-1, 1-for-2, 2-for-2. Each row has a "Their side" line: why it helps them (injured starter replaced, depth at the outgoing player's position, more players), who fills the slot their outgoing player held, who enters their best 9, who they'd drop (PAINFUL = he's in their best 9 or worth 18+/game), and their record and gain. Copy it into the doc tab. Ideas that pass the bot but miss the bar appear only on the "Stretch" line: doc tab only, never in the chat steps or the push.
   Free agents (PRD v6, 30 Nov 2026):
   - "Per game" shows the blend the brief ranks on, then this season (games) / last season. Last season "-" = under 10 games played.
   - "Rest of season" says "starts: +x/game" when he'd make the best 9-man lineup over the season, or "bench only" (injury cover) when he wouldn't. Players who'd start, or add +2 this week, are listed first.
   - "Claim" is "free" or "waiver (clears <Day HH:MM> NZ, approx.)" for players dropped in the last 2 days (from Sleeper transactions), or "waiver (team played today)". The header shows Asher's waiver priority (e.g. 9 of 10; reverse standings, no bidding). Always keep the waiver wording when you mention an add in the doc or the push.
   Repeats: at most ONE trade idea is in "Do now", and only on the day it's new or when its gain moved by 1.0+ (PRD v15). A free-agent idea stays for 2 days after it first appears, or again when its gain moves by 1.0+ (PRD v7). After that it's listed under "Still open ... left out of the push": keep it in the doc tab, leave it out of the push. The trade table marks each idea NEW or "since <date>".
   Stale injury notes (PRD v7): the brief ignores an ESPN note once the player has played since, once the game a one-game note names has been played, or once the weeks it stated have passed; open-ended notes over 14 days old drop to 60%. Each shows under Data warnings. When one says "Sleeper still lists him Out: check the news", web-search that player if he's a starter or likely swap-in.
   Week ahead (PRD v7): on the Tuesday 08:01 run the "Week ahead" section usually appears (before the first game of the US week). Copy it into the tab right after Do now.
5. TUESDAYS (NZ): also run `python3 brief.py --review` (last week's scorecard) and `--league`. Add a short section: the scorecard (locked vs best game, the advice at the time, season scored vs possible) and standings.
6. Publish: docs.json maps a week's Monday (US date) to {"doc_id", "url"}. No doc for this week -> create "Jackal League 2 - Week <N> (<Mon DD Mon> - <Sun DD Mon> US)" with today's brief as its first tab and record it in docs.json (save back). Otherwise add a tab "<Day DD Mon>" (NZ date), placed first. Use the Claude Docs tools (load the docs skill or guide first, incl. topic.tabs). Open the doc with the Artifact tool.
   Tab, short and answer-first: Questions for Asher; Do now (NZ deadlines, most urgent first); Lock or pass (table); Lineup and upgrades (only changes worth acting on; waivers are reverse standings, no bidding); Trade ideas; Free agents; IR; Injuries and data warnings (which news pages you opened).
7. Chat steps and push (below).

## Run type: weekend evening (Sat + Sun 20:07 NZ)
US weekend matinees tip about 05:00-07:00 NZ, before the daily run.
1. Setup.
2. Only what must happen BEFORE 08:01 NZ tomorrow: lock calls and lineup moves for games tipping before then (check each "Next tip (NZ)"). Everything later waits for the daily run. Web-search only a starter tipping before 08:01 who is Questionable/Doubtful/Day-To-Day with a stale note.
3. Add a tab "<Day DD Mon> evening" (NZ date), placed first, to this week's doc (create it as in the daily run if missing): Questions for Asher; Before the morning; "everything else: see the 08:01 brief".
4. Chat steps and push (below). Nothing tipping before 08:01 -> "Nothing before the morning brief".

## Run type: week ahead (Monday evening, about an hour after the 17:59 NZ week close)
The new US week hasn't started, so the brief shows "Week ahead" and runs win mode with the opponent at 0 banked. Sleeper may still show last week for a few hours; the brief detects this and uses the new week's matchup (a data warning says so).
1. Setup.
2. Check "Week ahead": games per player (4-game players), both lineups' games and expected points, win chance from the start, best adds for the week with waiver timing. Sanity-check the opponent named against the Sleeper app if the data warning about last week appears.
3. Publish: the new week has no doc yet, so create "Jackal League 2 - Week <N> (<Mon DD Mon> - <Sun DD Mon> US)" with a first tab "<Day DD Mon> week ahead" and record it in docs.json (save back). Tab: Week ahead; Do now; Lineup; Free agents (with claim timing: a waiver claim placed tonight clears in about 2 days, so count only his games after that); Trade ideas.
4. Chat steps and push (below): opponent and win chance, my lineup's games vs his, the best 4-game or high-gain add with its claim timing.

## Chat steps (every run type; the main thing Asher reads, 30 Nov 2026)
Asher reads the briefs on his phone, often with no PC. Every run ends with a final message in the run's chat, written for a phone screen. The doc tab stays as the full backup with tables. Format, exactly this shape, no tables, no code blocks:

**Jackal brief: <Day DD Mon HH:MM> NZ** · week <N> vs <opponent> · win <X>% (or "win: send me his locked total")

**Do these, in order:**
1. <Deadline in NZ, e.g. "Before Tue 13:00"> — <one action, as he'd do it in the Sleeper app> (<reason in under 10 words>)
2. ...

**Lock or pass as games finish:** one line per open starter with a game coming: "<Name> (<Day HH:MM> NZ): lock if <threshold>+, else pass". Skip starters already locked or with no game left.

**Questions for you:** only if the brief asks (starting slot, opponent total). Say how to answer: "reply here: <format>".

**Worth a look:** at most 3 lines, each shown in full on one line: the one trade idea from "Do now" (if there is one), an add or claim (with waiver timing), an injury that changes a call.
Trade lines (PRD v15) give points a week and end with a short reason from their side: "Trade: Quickley+Murphy→Cunningham (EASTNtpt573) +8 a week in the playoffs, -3.5 now, +3 them, bot in margin: he's Out, re-check 9 Jan, tell him". Never list a Stretch idea here.

Rules:
- At most about 15 lines in total.
- Every time is in NZ time, as "Tue 13:00".
- Actions use the app's words: "Start X at UTIL", "Bench Y", "Move Z to SG", "Lock X", "Claim X, drop Y", "Move X to IR".
- Nothing to do: say "Nothing to do until <next deadline>", plus the lock lines.
- Put the same steps at the top of the doc tab.
- When a game has been added to the schedule (e.g. NBA Cup), name it in the reason.

## Push (every run type)
PushNotification, status proactive, under 200 characters, wrapped in <routine_summary> tags: any question for Asher first, then the most urgent action with its NZ deadline, then "steps in the chat". Always send one, even when there's nothing to do.
Daily run: also name the trade idea in "Do now" if there is one (never more than one a day, PRD v15), shortest form ("Trade: Quickley+Murphy→Cunningham +8/wk playoffs"), and each free-agent idea there (gain +2 or more), marking waiver claims ("Add Smith (waiver, clears Mon 18:04)").

## Edge cases
- US clocks go forward Sun 14 Mar 2027; NZ clocks go back Sun 4 Apr 2027. Tip times and the week close move in NZ time; brief.py handles it, the text you write must too.
- No games today -> say so and skip the lineup work.
- The new league starts mid-season. Week numbers come from Sleeper (state/nba and the league's start week), not from counting from opening night.
- Sleeper transactions unreachable -> the brief warns and falls back to "team played today" for waivers; say so if you recommend an add.
- All-Star break: Sleeper keeps All-Star weeks as separate weeks (Sleeper HQ), so they're short weeks, not merged ones. If the "Sleeper still shows last week" warning appears around the break, confirm the opponent in the app.
- Replays (`--now`) only see games finished by that time (PRD v10), so they reproduce past lock calls; rosters are still today's.

## Old league runs (first Jackal League, PRD v13, 28 Dec 2026)
Only for tasks whose prompt says OLD LEAGUE. The steps are in the Project's copy of this file (jackal-brief/RUNBOOK.md), which is the one the runs read. In short: same code and fingerprint, its own state folder (jackal-brief/league1/, history in league1/history/), no weekly doc, and the trade score is called "brief's score", not "bot".
