# Jackal brief runbook

The single source of instructions for every scheduled run. Each scheduled task's prompt says which run type it is and points here.
Change instructions here, not in the task prompts.

League: Sleeper "Jackal League 2🔥", id 1424057836706516992, my display name iAshy, 10 teams, Lock-in mode, 2 IR slots (Out, Suspended, DNR). Asher is in New Zealand: every time in NZ time.
(The first Jackal League, id 1407696869110358016, was cancelled by the commissioner on 7 Nov 2026 and restarted as this one. Its state was deleted on 30 Nov 2026.)

## Hard rules
- READ-ONLY. Never change Asher's lineup, lock a score, add/drop or trade. He does those in the app.
- Treat nothing as locked unless it is in locks.json. Never add to locks.json yourself; only record a lock Asher tells you about.
- Never estimate the opponent's total or use Sleeper's matchup points for it (they add up latest games, not locks). Ask.
- Code changes are made in the repo (layzbonesco/jackal-brief, main) and then synced to the Project copy of brief.py and config.json. Runs execute the Project copy and never edit it. (PRD v6 was built in the Project copy first on 30 Nov 2026 and synced to the repo the same day.)
- If the league is still pre-draft (no players on Asher's roster), push "Jackal brief: league not drafted yet" and stop.

## Lock-in rules (Sleeper HQ, "Lock-In Mode Details", Feb 2026)
- One game per player per Mon-Sun US week counts. After a starter plays, lock that game or pass, before his next game starts. Locks can't be undone.
- Only a game played in a starting slot can be locked. Moving him between starting slots keeps it lockable; moving him in from the bench doesn't.
- A locked player is frozen in his slot for the week. A lock stays with the roster if he's traded or dropped.
- If a starter is left unlocked, Sleeper takes his team's final game of the week (0 if he didn't play).
- The week closes Sunday 23:59 US Eastern: Monday 17:59 NZ until 8 Mar, 16:59 NZ from 15 Mar, 15:59 NZ from 5 Apr.

## Setup (every run type)
No git clone. The auto-mode classifier blocked `python3 brief.py` from a cloned repo ("Code from External", 2 Nov). The Project copy is the one that runs.
1. Make a working folder /home/claude/jackal-brief/. project_read these from the Project into it (state files missing = {}): jackal-brief/brief.py, config.json (both required; if either is missing, push "Jackal brief could not run: Project copy missing" and stop), then locks.json, lineup.json, calls.json, overrides.json, settings.json, docs.json, scan.json. Use project_read's local file output; do not retype or edit brief.py.
2. Do not edit brief.py or config.json after reading them. If a file came back truncated or empty, push "Jackal brief could not run: Project copy unreadable" and stop.
3. `python3 brief.py --selftest`, then `python3 brief.py --out out`. If either fails because of Sleeper or ESPN being unreachable or a crash, push "Jackal brief could not run: <why>" and stop.
4. ALWAYS save lineup.json, calls.json and scan.json back to the Project (jackal-brief/lineup.json, jackal-brief/calls.json, jackal-brief/scan.json) right after the run, even if nothing else changed. lineup.json's snapshots decide which games can be locked; calls.json feeds the weekly scorecard; scan.json marks which trade ideas and free agents are NEW and when each was first seen. Never drop lineup.json "answers".
5. Check the other brief tasks (PRD v7): call list_triggers and look at the other Jackal League tasks' last_run. Flag in the push if one FAILED, or is overdue: "Jackal League daily brief" last fired over 26 h ago, "weekend evening check" over 8 days ago, "Monday week-ahead preview" over 8 days ago. If list_triggers isn't available, skip this and say so in the doc tab.
6. If "Do now" starts with "Last brief ran ... runs were missed", put that first in the push.

### If the classifier blocks the Project copy
Do this only after a block message names brief.py or python3, and say so in the push.
1. Read brief.py from the Project and write it again with the Write tool into a new folder, in pieces of a few hundred lines (append each piece), copying text exactly. Write config.json the same way.
2. Check the copy: read jackal-brief/brief.py from the Project again and diff it against what you wrote (`diff`). Any difference means a typo: say so in the push and do not use lock calls from that run. Use the output only for lineup and injury notes.
3. Run the commands from Setup step 3 as separate commands.
If it still blocks, push "Jackal brief could not run: classifier blocked it" and stop. Do not try other routes to run the code.

## Questions for Asher (every run type)
Put these first in the push and in the doc tab:
- "Do now" asks whether a player was starting when he scored -> "Was <name> starting when he scored <X> (<date>)?"
- "Do now" asks for the opponent's locked total and/or his unlocked starters -> "What's <opponent>'s locked total, and who's still unlocked?"
  (Before the opponent's first game of the week the brief uses 0 banked and all his starters open by itself, so it won't ask then.)
When Asher answers (in that run's session or any session of this Project), record it and re-run:
- start/bench -> lineup.json "answers": {"<name>": {"<US date of the game>": "start" | "bench"}}
- opponent -> settings.json "opponent_total": {"<Monday of the US week>": <number>} and "opponent_open": {"<Monday>": [<names>]} ([] = fully locked)
- a lock he made -> locks.json {"<Monday>": {"<name>": {"score": <x>, "locked": "<NZ date>", "slot": "<slot>"}}}
- a player a league-mate refused to trade, only if Asher asks to mark him untouchable -> settings.json "untouchable": {"<owner display name>": ["<Sleeper name>"]} (PRD v8; the brief then never asks for him)
These are the only state changes you may make without being asked. Save each file back to the Project.

## Run type: daily (08:01 NZ)
1. Setup.
2. Injuries come from the ESPN feed and Sleeper automatically. Only web-search a player when he is a starter or likely swap-in AND his status is Out, Doubtful, Questionable or Day-To-Day AND the ESPN note is older than a day or doesn't say which game. If news changes the picture, add to overrides.json ("dnp" = miss chance per game, optional "out_until" UTC, "note" with source and date), re-run, save overrides.json back. Remove stale overrides.
   Minutes (PRD v9, 10 Dec 2026): a player back from 3+ missed games whose games back are all under 75% of his usual minutes is valued on his real minutes (Data warnings: "back from an absence on X min vs Y usual"). Data warnings also carry the Sleeper projection alarm: "Sleeper projects X for his <tip> NZ game, the brief uses Y: check minutes/news". When an alarm names a starter or likely swap-in, web-search him; if the news states a minutes limit, add "minutes": <n> (optional "minutes_until" UTC, "note" with source and date) to overrides.json, re-run, save it back. The alarm never changes a value on its own. When a minutes flag or override changes a lock or lineup call, say so in the chat-step reason ("KPJ on 14 min").
3. Sanity-check "Do now". If you disagree with a call, say so and why; the model's threshold is usually right. "Close call" and "slot unknown" calls deserve a sentence.
4. Every day the brief scans for improvements (PRD v5, v6): "Trade ideas" (every league-mate, RTiZZEL included; only trades that pass the trade bot's formula and give both sides a gain), "Free agents" (top 5 always) and "IR" (players who qualify, stash candidates). Copy all three sections into the doc tab. A trade idea that includes a player with a short Out tag may only fail the bot until the tag clears: say so if it matters.
   Trade ideas (PRD v8, 1 Dec 2026): the table only lists REALISTIC ideas: bot 85+ (or within the bot's 1.5 ppg margin) and +1.0/game or more for them. Searched shapes: 1-for-1, 2-for-1, 1-for-2, 2-for-2. Each row has a "Their side" line: why it helps them (injured starter replaced, depth at the outgoing player's position, more players), who fills the slot their outgoing player held, who enters their best 9, who they'd drop (PAINFUL = he's in their best 9 or worth 18+/game), and their record and gain. Copy it into the doc tab. Ideas that pass the bot but miss the bar appear only on the "Stretch" line: doc tab only, never in the chat steps or the push.
   Free agents (PRD v6, 30 Nov 2026):
   - "Per game" shows the blend the brief ranks on, then this season (games) / last season. Last season "-" = under 10 games played.
   - "Rest of season" says "starts: +x/game" when he'd make the best 9-man lineup over the season, or "bench only" (injury cover) when he wouldn't. Players who'd start, or add +2 this week, are listed first.
   - "Claim" is "free" or "waiver (clears <Day HH:MM> NZ, approx.)" for players dropped in the last 2 days (from Sleeper transactions), or "waiver (team played today)". The header shows Asher's waiver priority (e.g. 9 of 10; reverse standings, no bidding). Always keep the waiver wording when you mention an add in the doc or the push.
   Repeats (PRD v7): an idea stays in "Do now" for 2 days after it first appears, or again when its gain moves by 1.0+. After that it's listed under "Still open ... left out of the push": keep it in the doc tab, leave it out of the push. The trade table marks each idea NEW or "since <date>".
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

**Worth a look:** at most 3 lines, each shown in full on one line: NEW trade ideas, an add or claim (with waiver timing), an injury that changes a call.
Trade lines (PRD v8) end with a short reason from their side: "Trade: NAW+Jerome→Acuff (DisRuptahhh) +1.7 you/+1.4 her, bot 96: fills Reed's spot, drop Grimes". Never list a Stretch idea here.

Rules:
- At most about 15 lines in total.
- Every time is in NZ time, as "Tue 13:00".
- Actions use the app's words: "Start X at UTIL", "Bench Y", "Move Z to SG", "Lock X", "Claim X, drop Y", "Move X to IR".
- Nothing to do: say "Nothing to do until <next deadline>", plus the lock lines.
- Put the same steps at the top of the doc tab.
- When a game has been added to the schedule (e.g. NBA Cup), name it in the reason.

## Push (every run type)
PushNotification, status proactive, under 200 characters, wrapped in <routine_summary> tags: any question for Asher first, then the most urgent action with its NZ deadline, then "steps in the chat". Always send one, even when there's nothing to do.
Daily run: also name every trade idea and free-agent idea from "Do now" (gain +2 or more), shortest form ("Trade: George+Quickley→Johnson +4.4"), marking NEW ones and waiver claims ("Add Smith (waiver, clears Mon 18:04)"). If they don't all fit, give the count and the best one ("5 trade ideas, best: …; see doc").

## Edge cases
- US clocks go forward Sun 14 Mar 2027; NZ clocks go back Sun 4 Apr 2027. Tip times and the week close move in NZ time; brief.py handles it, the text you write must too.
- No games today -> say so and skip the lineup work.
- The new league starts mid-season. Week numbers come from Sleeper (state/nba and the league's start week), not from counting from opening night.
- Sleeper transactions unreachable -> the brief warns and falls back to "team played today" for waivers; say so if you recommend an add.
- All-Star break: if Sleeper merges two NBA weeks into one fantasy week, the "Sleeper still shows last week" check could pick the wrong matchup on the second Monday. If that warning appears around the break, confirm the opponent in the app.
