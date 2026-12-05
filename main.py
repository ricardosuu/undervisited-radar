#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games most likely to pass 100k visits
in the 30 days after a snapshot.

Usage (as the grader runs it):  python3.13 -P -s main.py
  Reads the one snapshot at /input/<id>.in, writes {"ranked": [...]} to
  /output/<id>.out.  For local testing the input/output directories may be
  given as argv[1] / argv[2].

Method
------
A game breaks out when it is eligible (visits < 25,000) and its visits plus
its next 30 days reach 100,000.  The future is predicted with a small linear
model fitted by least squares on the 12 public practice snapshots (2,325
eligible games, true 30-day outcomes known).  The target is
log((future + 100) / L), where L is the game's robust recent daily level, so
the model predicts a 30-day growth multiple; the predicted future is
L * exp(yhat) and games are ranked by predicted future / need, where
need = 100,000 - visits.

Signals that matter (from the practice data):
  * the log-linear growth slope of the last 14 daily counts (strongest),
    shrunk hard by the regression because the 14-day slope is a noisy
    proxy for the latent growth rate;
  * the recent level L itself (robust median of the last 3 non-spike days);
  * staying power: favorites/visits and average session minutes.  These
    matter most for brand-new launches, which have no trend history;
  * the platform drift of the week (median growth of the established,
    ineligible games) -- viral weeks lift everything, quiet weeks drag;
  * one-day spikes are removed before any estimate: a spike day is a day
    more than 3.5x the median of the rest, and spike games fade within days,
    so a spike must not inflate the level or the slope;
  * new launches (4 or fewer non-zero days) carry no usable slope, so their
    slope is set to zero and only level + staying power rank them;
  * old games (days_since_release past ~45) are discounted.

List policy (tuned by leave-one-week-out cross-validation on the practice
snapshots): if the best predicted ratio is below 0.67, answer with an empty
list -- the no-breakout weeks top out near 0.60 while quiet weeks bottom
out near 0.74.  Otherwise list the top k games with predicted ratio >= 0.30,
where k = round(count of games with ratio >= 0.50), clamped to [3, 10]: the
count tracks the week's true number of breakouts, so quiet weeks list few
picks (extra picks dilute the score) and viral weeks list ten.

Pure Python 3 standard library, no network, no randomness, deterministic:
the same input always produces the same bytes.
"""

import json
import math
import os
import sys

# ---------------------------------------------------------------------------
# Model coefficients: least-squares fit of log((future + 100) / L) on the
# 12 public practice snapshots (2,325 eligible games).  Feature order:
#   [1, slope, slope^2, log(L), fav_ratio, session_min, log(days),
#    nz_clean, n_spikes, spike_in_last3, log_window_ratio, is_launch,
#    fav_ratio*is_launch, session_min*is_launch, week_drift]
# ---------------------------------------------------------------------------
BETA = [
    3.7070916493080075,    # const
    6.007264753628108,     # slope
    -0.855266238894941,    # slope^2
    -0.13261551101125613,  # log(L)
    1.677970894413634,     # fav_ratio
    0.005928359271463179,  # session_min
    -0.07385277010411873,  # log(days_since_release)
    0.04038573339008167,   # nz_clean (non-zero days after spike removal)
    -0.32702092281750317,  # n_spikes removed
    0.8518858523966221,    # spike in the last 3 days
    0.08906061987815272,   # log window ratio (last 4 vs first 4 medians)
    -0.21837564112979568,  # is_launch
    3.8990795114634476,    # fav_ratio * is_launch
    0.023909862324253517,  # session_min * is_launch
    0.7833929072374703,    # week drift
]

SPIKE_MULT = 3.5     # a day above this multiple of the median is a spike
THETA_EMPTY = 0.67   # best predicted ratio below this -> answer []
THETA_IN = 0.30      # a pick must clear this predicted ratio
THETA_COUNT = 0.50   # games above this count toward the list length
ALPHA = 1.0          # list length = round(ALPHA * count)
K_MIN = 3
K_MAX = 10


def median(values):
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return 0.0
    if n % 2:
        return float(vals[n // 2])
    return (vals[n // 2 - 1] + vals[n // 2]) / 2.0


def clean_spikes(daily):
    """Remove one-day spike days from the series.

    A spike is a day more than SPIKE_MULT times the median of the remaining
    non-zero days.  Up to three such days are removed (spikes are one-day
    events; a genuine climber never looks like this).  Returns the kept
    (day_index, value) points, how many were removed, and whether a spike
    fell in the last three days.
    """
    pts = [(i, v) for i, v in enumerate(daily) if v > 0]
    removed = 0
    spike_last3 = False
    last_day = len(daily) - 1
    for _ in range(3):
        if len(pts) <= 4:
            break
        med = median([v for _, v in pts])
        if med <= 0:
            break
        worst_i, worst_v = max(pts, key=lambda p: p[1])
        if worst_v > SPIKE_MULT * med:
            pts = [p for p in pts if p[0] != worst_i]
            removed += 1
            if worst_i >= last_day - 2:
                spike_last3 = True
        else:
            break
    return pts, removed, spike_last3


def week_drift(games):
    """Median log growth of the established (ineligible) games.

    Viral weeks drift up, quiet weeks drift down, no-breakout weeks drift
    down further; this is the week's rising/falling tide for every game.
    """
    logs = []
    for g in games:
        if g.get("visits", 0) < 25000:
            continue
        d = g.get("daily_visits", [])
        if len(d) < 7:
            continue
        first = sum(d[:7]) / 7.0
        last = sum(d[-7:]) / 7.0
        if first > 0 and last > 0:
            logs.append(math.log(last / first))
    return median(logs) if logs else 0.0


def game_features(game, drift):
    """Return (level, feature_vector) or None when the game is unusable."""
    daily = game.get("daily_visits", [])
    visits = game.get("visits", 0)
    pts, n_spike, spike_last3 = clean_spikes(daily)
    nz = len(pts)
    if nz == 0:
        return None
    vals = [v for _, v in pts]
    level = median(vals[-3:])
    if level <= 0:
        return None

    # Log-linear growth slope on the cleaned points, recent-weighted.
    if nz >= 5:
        xs = [float(i) for i, _ in pts]
        ys = [math.log(v + 1.0) for _, v in pts]
        ws = [1.0 + x / 13.0 for x in xs]
        sw = sum(ws)
        mx = sum(w * x for w, x in zip(ws, xs)) / sw
        my = sum(w * y for w, y in zip(ws, ys)) / sw
        den = sum(w * (x - mx) ** 2 for w, x in zip(ws, xs))
        slope = (
            sum(w * (x - mx) * (y - my) for w, x, y in zip(ws, xs, ys)) / den
            if den
            else 0.0
        )
    elif nz >= 2 and vals[0] > 0:
        span = max(1, pts[-1][0] - pts[0][0])
        slope = math.log(vals[-1] / vals[0]) / span
    else:
        slope = 0.0
    slope = max(-0.15, min(0.30, slope))

    # Window ratio: last-four median over first-four median (cleaned).
    if nz >= 8:
        wr = math.log(max(0.05, median(vals[-4:]) / max(1.0, median(vals[:4]))))
    else:
        wr = 0.0

    is_launch = 1.0 if sum(1 for v in daily if v > 0) <= 4 else 0.0
    if is_launch:
        # A launch's 2-4 days of slope are noise, not signal.
        slope = 0.0
        wr = 0.0

    fav_ratio = game.get("favorites", 0) / visits if visits else 0.0
    sess = float(game.get("avg_session_min", 0.0))
    days = max(1, int(game.get("days_since_release", 1)))

    vec = [
        1.0,
        slope,
        slope * slope,
        math.log(max(1.0, level)),
        fav_ratio,
        sess,
        math.log(days),
        float(nz),
        float(n_spike),
        1.0 if spike_last3 else 0.0,
        wr,
        is_launch,
        fav_ratio * is_launch,
        sess * is_launch,
        drift,
    ]
    return level, vec


def predict_ratio(game, drift):
    """Predicted (30-day future visits) / (visits still needed to 100k)."""
    got = game_features(game, drift)
    if got is None:
        return 0.0
    level, vec = got
    need = 100000 - game.get("visits", 0)
    if need <= 0:
        return 0.0
    yhat = sum(b * x for b, x in zip(BETA, vec))
    future = level * math.exp(yhat)
    return future / need


def rank(snapshot):
    games = snapshot["games"]
    drift = week_drift(games)
    scored = []
    for game in games:
        if game.get("visits", 0) >= 25000:
            continue
        scored.append((predict_ratio(game, drift), str(game.get("id", ""))))
    scored.sort(key=lambda t: -t[0])
    if not scored or scored[0][0] < THETA_EMPTY:
        return []
    count = sum(1 for s, _ in scored if s >= THETA_COUNT)
    k = int(round(ALPHA * count))
    k = max(K_MIN, min(K_MAX, k))
    return [gid for s, gid in scored if s >= THETA_IN][:k]


def main():
    in_dir = sys.argv[1] if len(sys.argv) > 1 else "/input"
    out_dir = sys.argv[2] if len(sys.argv) > 2 else "/output"
    case_id = None
    try:
        names = sorted(os.listdir(in_dir))
    except OSError:
        names = []
    in_path = None
    for name in names:
        if name.endswith(".in"):
            in_path = os.path.join(in_dir, name)
            case_id = name[:-3]
            break
    ranked = []
    if in_path is not None and case_id:
        try:
            with open(in_path, "r", encoding="utf-8") as fh:
                snapshot = json.load(fh)
            ranked = rank(snapshot)
        except Exception:
            ranked = []
    try:
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, (case_id or "answer") + ".out")
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump({"ranked": ranked}, fh)
            fh.write("\n")
    except Exception:
        # Nothing else to do: the checker reads the output file, and a
        # missing file fails the case anyway.
        pass


if __name__ == "__main__":
    main()
