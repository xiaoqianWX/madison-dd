"""Ice-cover duration vs FDD/HDD for Lakes Mendota and Monona.

usage: python3 -I duration.py <site/climo.json> <ice.json from parse.py>
"""
import datetime as dt
import json
import sys

import numpy as np

c = json.load(open(sys.argv[1]))
ice = json.load(open(sys.argv[2]))
D0 = dt.date(1869, 1, 1)
hdd, cdd, fdd = (np.array(c[k], float) for k in ("hdd", "cdd", "fdd"))
tmean = 65 - hdd + cdd
tdd = np.maximum(0, tmean - 32)                      # thawing degree days, base 32
ix = lambda d: (d - D0).days
iso = dt.date.fromisoformat


def tot(arr, y, a, b):
    """sum of arr from (month, day) a to b, both inclusive; months Jul-Dec in y, Jan-Jun in y+1"""
    d = lambda md: dt.date(y if md[0] >= 7 else y + 1, *md)
    return arr[ix(d(a)):ix(d(b)) + 1].sum()


def r(x, y):
    return float(np.corrcoef(x, y)[0, 1])


def loo_mae(X, y):
    X = np.column_stack([np.ones(len(y)), X])
    e = []
    for i in range(len(y)):
        m = np.ones(len(y), bool); m[i] = False
        b = np.linalg.lstsq(X[m], y[m], rcond=None)[0]
        e.append(y[i] - X[i] @ b)
    return float(np.mean(np.abs(e)))


def dd(n, y=2000):
    return (dt.date(y, 12, 1) + dt.timedelta(days=int(round(n)))).strftime("%b %-d")


MONTHS = [("Nov", (11, 1), (11, 30)), ("Dec", (12, 1), (12, 31)), ("Jan", (1, 1), (1, 31)),
          ("Feb", (2, 1), (2, 28)), ("Mar", (3, 1), (3, 31)), ("Apr", (4, 1), (4, 30))]

for lake in ("mendota", "monona"):
    Y, D, ON, OFF = [], [], [], []
    for ys, e in ice[lake].items():
        y = int(ys)
        if not 1869 <= y <= 2025 or not all(a and b for a, b in e["spells"]):
            continue
        days = e["days"] if e["days"] is not None else sum((iso(b) - iso(a)).days for a, b in e["spells"])
        Y.append(y); D.append(days)
        ON.append((iso(e["spells"][0][0]) - dt.date(y, 12, 1)).days)            # first freeze, days after Dec 1
        OFF.append((iso(e["spells"][-1][1]) - dt.date(y + 1, 3, 1)).days)       # last thaw, days after Mar 1
    Y, D, ON, OFF = map(np.array, (Y, D, ON, OFF))
    F = np.array([tot(fdd, y, (10, 1), (4, 30)) for y in Y])                   # page FDD season
    H = np.array([tot(hdd, y, (7, 1), (6, 30)) for y in Y])                    # page HDD season
    HW = np.array([tot(hdd, y, (11, 1), (3, 31)) for y in Y])
    TW = np.array([tmean[ix(dt.date(y, 12, 1)):ix(dt.date(y + 1, 3, 1))].mean() for y in Y])
    print(f"\n=== {lake.upper()}: {len(Y)} winters 1869-70..2025-26 ===")
    print(f"ice-cover days: median {np.median(D):.0f}, sd {D.std():.1f}, range {D.min()}..{D.max()}; "
          f"mean 1869-99 {D[Y < 1900].mean():.0f}, 1996-2025 {D[Y >= 1996].mean():.0f}; "
          f"trend {np.polyfit(Y, D, 1)[0] * 100:+.1f} d/century")
    print(f"season FDD: median {np.median(F):.0f}, range {F.min():.0f}..{F.max():.0f}")
    for name, x in (("season FDD (Oct-Apr)", F), ("sqrt season FDD", np.sqrt(F)), ("season HDD (Jul-Jun)", H),
                    ("HDD Nov-Mar", HW), ("mean temp Dec-Feb", TW)):
        b = np.polyfit(x, D, 1)[0]
        extra = f", {b * 100:+.1f} d per 100 FDD" if name.startswith("season FDD") else (f", {b * 100:+.1f} d per 100 HDD" if "HDD" in name else (f", {b:+.1f} d per °F" if "temp" in name else ""))
        print(f"  r(days, {name:22s}) {r(x, D):+.2f}  (r² {r(x, D) ** 2:.2f}); LOO MAE {loo_mae(x, D):4.1f} d vs {np.mean(np.abs(D - np.median(D))):.1f} for the median{extra}")
    res = D - np.polyval(np.polyfit(F, D, 1), F)
    print(f"  after the FDD regression, trend left {np.polyfit(Y, res, 1)[0] * 100:+.1f} d/century "
          f"(mean residual 1869-99 {res[Y < 1900].mean():+.1f}, 1996-2025 {res[Y >= 1996].mean():+.1f})")
    # which months matter
    MF = np.column_stack([[tot(fdd, y, a, b) for y in Y] for _, a, b in MONTHS])
    MT = np.column_stack([[tot(tmean, y, a, b) / ((dt.date(2001, *b) - dt.date(2001, *a)).days + 1) for y in Y] for _, a, b in MONTHS])
    Xs = (MF - MF.mean(0)) / MF.std(0)
    beta = np.linalg.lstsq(np.column_stack([np.ones(len(D)), Xs]), D, rcond=None)[0][1:]
    raw = np.linalg.lstsq(np.column_stack([np.ones(len(D)), MF]), D, rcond=None)[0][1:]
    print("  monthly FDD, multiple regression: " + ", ".join(f"{m} {b:+.1f} d/sd ({rw * 100:+.0f} d/100 FDD, r {r(MF[:, i], D):+.2f})" for i, ((m, _, _), b, rw) in enumerate(zip(MONTHS, beta, raw))))
    print("  monthly mean temp, simple r with days: " + ", ".join(f"{m} {r(MT[:, i], D):+.2f}" for i, (m, _, _) in enumerate(MONTHS)))
    print(f"  LOO MAE with monthly FDD as separate predictors: {loo_mae(MF, D):.1f} d")
    # freeze-up vs break-up
    cv = np.cov(ON, OFF)
    print(f"  freeze-up sd {ON.std():.1f} d, break-up sd {OFF.std():.1f} d, r(on, off) {r(ON, OFF):+.2f}; "
          f"r(days, freeze date) {r(ON, D):+.2f}, r(days, thaw date) {r(OFF, D):+.2f}")
    FJ = np.array([tot(fdd, y, (12, 1), (2, 28)) for y in Y])
    TM = np.array([tot(tdd, y, (3, 1), (3, 31)) for y in Y])
    MA = np.array([tmean[ix(dt.date(y + 1, 3, 1)):ix(dt.date(y + 1, 4, 15)) + 1].mean() for y in Y])
    print(f"  thaw date (median {dd(np.median(OFF) + 90, 2000).replace('Feb', 'Mar') if False else (dt.date(2001, 3, 1) + dt.timedelta(days=int(np.median(OFF)))).strftime('%b %-d')}): "
          f"r with Dec-Feb FDD {r(FJ, OFF):+.2f}, with Mar 1-Apr 15 mean temp {r(MA, OFF):+.2f}, both together LOO MAE "
          f"{loo_mae(np.column_stack([FJ, MA]), OFF):.1f} d vs {np.mean(np.abs(OFF - np.median(OFF))):.1f} for the median")
    order = np.argsort(F)
    print("  lowest-FDD winters: " + "; ".join(f"{Y[i]}-{(Y[i] + 1) % 100:02d} {F[i]:.0f} FDD -> {D[i]} d" for i in order[:6]))
    print("  highest-FDD winters: " + "; ".join(f"{Y[i]}-{(Y[i] + 1) % 100:02d} {F[i]:.0f} FDD -> {D[i]} d" for i in order[::-1][:4]))
    o2 = np.argsort(D)
    print("  shortest ice seasons: " + "; ".join(f"{Y[i]}-{(Y[i] + 1) % 100:02d} {D[i]} d ({F[i]:.0f} FDD)" for i in o2[:6]))
