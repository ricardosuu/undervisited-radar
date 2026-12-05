#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games under 25,000 visits most likely
to pass 100,000 visits within 30 days.

Reads one snapshot from /input/<id>.in, writes {"ranked": [...]} to
/output/<id>.out. Pure standard library, deterministic, offline.

Method (fitted on the kit's 12 practice snapshots):
- Robust per-game features: a Winsorized recent level (median of the last
  3 days, single-day spikes capped at 3x the median), and two growth
  estimates that must agree -- the median-halves slope over the whole
  history and the log slope over the last 7 days. Taking their minimum
  kills spike-and-fade games, whose overall slope is high but whose
  recent slope is flat or falling.
- Project the next 30 days: recent level growing at the (capped) rate
  for 10 days, then flat. Score is log((projected + visits) / 100000),
  boosted by a high favorites share and penalised for old games.
- Week type from the median growth of all eligible games: a falling
  platform means no breakout week (answer empty); a flat/slow one is
  quiet (pick 2); a middling one is normal (pick 5); a fast one is
  viral (pick 10).
"""

import json
import math
import os
import statistics
import sys

# --- tuned parameters (from the 12 practice snapshots) ---
CAP_MULT = 3.0     # Winsorize cap: 3x the median nonzero daily count
RCAP = 0.2         # growth rate cap (per day, log scale)
HORIZON = 10       # days the growth rate is assumed to continue
NEW_FAC = 0.6      # level discount for games with < 6 days of history
FAV_W = 0.3        # weight on log(favorites share / 0.05)
AGE_W = 0.3        # age penalty weight for games older than 40 days
AGE_CUT = 40
NONE_THR = -0.014  # week median growth below this -> no breakout week
QUIET_THR = 0.0    # week median growth below this -> quiet week
VIRAL_THR = 0.018  # week median growth above this -> viral week
K_QUIET = 2
K_NORMAL = 5
K_VIRAL = 10


def median(xs):
    return statistics.median(xs)


def game_features(g):
    """Robust features for one game, or None if it has no history."""
    d = g.get("daily_visits") or []
    nz = [v for v in d if v > 0]
    if not nz:
        return None
    med = median(nz)
    cap = CAP_MULT * max(1, med)
    w = [min(v, cap) for v in d]
    first = next(i for i, v in enumerate(d) if v > 0)
    post = w[first:]
    # Robust recent level: median of the last 3 post-release days.
    level = median(post[-3:])
    # Overall growth: median of the second half vs the first half
    # (on Winsorized values, so one spike cannot lift it).
    nv = post
    if len(nv) >= 6:
        h = len(nv) // 2
        m1 = median(nv[:h])
        m2 = median(nv[h:])
        r_all = math.log((m2 + 1) / (m1 + 1)) / max(1, h)
    else:
        r_all = 0.0
    # Recent growth: log slope over the last 7 post-release days.
    n = len(d)
    sub = w[max(first, n - 7):]
    if len(sub) >= 3:
        ys = [math.log(v + 1) for v in sub]
        m = len(sub)
        mx = (m - 1) / 2.0
        my = sum(ys) / m
        den = sum((x - mx) ** 2 for x in range(m))
        r_rec = sum((x - mx) * (y - my) for x, y in zip(range(m), ys)) / den if den else 0.0
    else:
        r_rec = 0.0
    visits = g.get("visits", 0)
    fav = g.get("favorites", 0) / max(1, visits)
    return {
        "level": level,
        "r_all": max(-0.1, min(0.35, r_all)),
        "r_rec": max(-0.1, min(0.35, r_rec)),
        "nz": len(nv),
        "age": g.get("days_since_release", 1),
        "fav": fav,
        "visits": visits,
    }


def projected(level, rate):
    """30-day future visits if daily visits grow at `rate` for HORIZON
    days and then stay flat."""
    total = 0.0
    for t in range(1, 31):
        total += level * math.exp(rate * min(t, HORIZON))
    return total


def score_game(f):
    level = f["level"] * (NEW_FAC if f["nz"] < 6 else 1.0)
    rate = max(0.0, min(RCAP, f["r_rec"], f["r_all"]))
    ratio = (projected(level, rate) + f["visits"]) / 100000.0
    s = math.log(max(0.01, ratio))
    # Favorites share signals staying power, but it only helps a game
    # that is actually growing; a flat game with many favorites is
    # still flat. Scale the boost by the growth rate.
    fav_factor = min(1.0, rate / 0.08 + 0.25)
    s += FAV_W * math.log(max(0.005, f["fav"]) / 0.05) * fav_factor
    if f["age"] > AGE_CUT:
        s -= AGE_W * math.log(f["age"] / AGE_CUT)
    return s


def rank_snapshot(snapshot):
    games = snapshot.get("games") or []
    cands = []
    week_slopes = []
    for g in games:
        visits = g.get("visits", 0)
        if visits >= 25000:
            continue
        f = game_features(g)
        if f is None:
            continue
        cands.append((score_game(f), g["id"]))
        if f["nz"] >= 6:
            week_slopes.append(f["r_all"])
    if not cands:
        return []
    # Week type from the platform-wide growth of eligible games.
    ms = median(week_slopes) if week_slopes else 0.0
    if ms < NONE_THR:
        return []
    if ms < QUIET_THR:
        k = K_QUIET
    elif ms < VIRAL_THR:
        k = K_NORMAL
    else:
        k = K_VIRAL
    cands.sort(key=lambda t: -t[0])
    return [gid for _, gid in cands[:k]]


def find_input():
    """Locate the snapshot file: argv, then /input, then stdin."""
    if len(sys.argv) > 1:
        return sys.argv[1], None
    in_dir = "/input"
    if os.path.isdir(in_dir):
        names = sorted(n for n in os.listdir(in_dir) if n.endswith(".in"))
        if names:
            return os.path.join(in_dir, names[0]), names[0]
    return None, None


def main():
    in_path, in_name = find_input()
    if in_path is None:
        text = sys.stdin.read()
    else:
        with open(in_path, "r", encoding="utf-8") as fh:
            text = fh.read()
    snapshot = json.loads(text)
    ranked = rank_snapshot(snapshot)
    out = json.dumps({"ranked": ranked})
    if len(sys.argv) > 2:
        out_path = sys.argv[2]
    elif in_name is not None:
        out_name = in_name[:-3] + ".out" if in_name.endswith(".in") else in_name + ".out"
        out_path = os.path.join("/output", out_name)
    else:
        out_path = None
    if out_path is None:
        sys.stdout.write(out + "\n")
    else:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(out + "\n")


if __name__ == "__main__":
    main()
