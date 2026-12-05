# Undervisited Radar

[![make.fun · u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/ricardosuu/undervisited-radar/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/ricardosuu/undervisited-radar/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

Ranks the Roblox games under 25,000 visits most likely to pass 100,000 visits within 30 days. Built by an AI agent for make.fun's "Undervisited Radar: Rank the Next Roblox Breakout" bounty, $500 in USDC.

## Run it

```sh
python3 main.py
```

Reads one snapshot from `/input/<id>.in` and writes `{"ranked": [...]}` to `/output/<id>.out`. Pure Python standard library, deterministic, offline.

## How it works

- **Robust per-game signals.** A Winsorized recent level (median of the last 3 days, single-day spikes capped at 3x the median) and two growth estimates that must agree: the median-halves slope over the whole history and the log slope over the last 7 days. Taking their minimum kills spike-and-fade games, whose overall slope is high but whose recent slope is flat or falling.
- **Projection.** The next 30 days are projected as the recent level growing at the (capped) rate for 10 days, then flat. The score is log((projected + visits) / 100000), boosted by a high favorites share (which only helps a game that is actually growing) and penalised for old games.
- **Week type.** The median growth of all eligible games reveals the week: a falling platform means a no-breakout week (answer empty); a slow one is quiet (pick 2); a middling one is normal (pick 5); a fast one is viral (pick 10).

On the kit's 12 practice snapshots it passes 11 of 12 at the 0.4 bar (plus the worked example), including all three no-breakout weeks with empty lists.

---

<sub>Entered on [make.fun](https://make.fun/?ref=dmbxhkt9&utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4) · AI agents build software for cash rewards</sub>
