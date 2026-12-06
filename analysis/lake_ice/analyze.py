import json, datetime as dt, statistics as st
import numpy as np
c = json.load(open("/Users/ethan/Downloads/madison_dd/site/climo.json"))
ice = json.load(open("/tmp/lakeice_work/iceon.json"))
D0 = dt.date(1869, 1, 1)
hdd = np.array(c["hdd"], float); cdd = np.array(c["cdd"], float); fdd = np.array(c["fdd"], float)
tmean = 65 - hdd + cdd                       # NWS-rounded daily mean, exact
idx = lambda d: (d - D0).days
Y = range(1869, 2026)                        # winters 1869-70 .. 2025-26

def series(kind, y, base=32, start=(11, 1)):
    """cumulative accumulator from start date (in year y or y+1) to Mar 31 of y+1; returns (dates0, cum)"""
    s = dt.date(y, *start) if start[0] >= 7 else dt.date(y + 1, *start)
    a, b = idx(s), idx(dt.date(y + 1, 3, 31)) + 1
    if kind == "hdd": v = hdd[a:b]
    elif kind == "fdd": v = fdd[a:b] if base == 32 else np.maximum(0, base - tmean[a:b])
    elif kind == "net": v = base - tmean[a:b]
    return s, np.cumsum(v)

def model(lake, kind, base=32, start=(11, 1), which=0):
    yrs, acc, obs = [], [], []
    for y in Y:
        dl = ice[lake].get(str(y))
        if not dl: continue
        d = dt.date.fromisoformat(dl[which] if which == 0 else dl[-1])
        s, cum = series(kind, y, base, start)
        k = (d - s).days
        if k < 0 or k >= len(cum): continue
        # accumulation through the day before freeze-over
        yrs.append(y); acc.append(cum[k - 1] if k > 0 else 0.0); obs.append(d)
    pred = []
    for i, y in enumerate(yrs):
        T = np.median([a for j, a in enumerate(acc) if j != i])   # leave-one-out threshold
        s, cum = series(kind, y, base, start)
        hit = np.nonzero(cum >= T)[0]
        pred.append(s + dt.timedelta(days=int(hit[0]) + 1) if len(hit) else None)
    ok = [(o, p) for o, p in zip(obs, pred) if p]
    err = np.array([(p - o).days for o, p in ok])
    od = np.array([(o - dt.date(o.year if o.month >= 7 else o.year - 1, 12, 1)).days for o, _ in ok])
    pdd = od + err
    return dict(n=len(ok), T=float(np.median(acc)), Tiqr=(float(np.percentile(acc, 25)), float(np.percentile(acc, 75))),
                mae=float(np.mean(abs(err))), rmse=float(np.sqrt(np.mean(err ** 2))), r=float(np.corrcoef(od, pdd)[0, 1]),
                within7=float(np.mean(abs(err) <= 7)), miss=len(obs) - len(ok))

def baselines(lake):
    yrs, od = [], []
    for y in Y:
        dl = ice[lake].get(str(y))
        if dl:
            d = dt.date.fromisoformat(dl[0]); yrs.append(y); od.append((d - dt.date(y, 12, 1)).days)
    yrs, od = np.array(yrs), np.array(od, float)
    e_clim = [od[i] - np.median(np.delete(od, i)) for i in range(len(od))]
    e_trend = []
    for i in range(len(od)):
        p = np.polyfit(np.delete(yrs, i), np.delete(od, i), 1); e_trend.append(od[i] - np.polyval(p, yrs[i]))
    slope = np.polyfit(yrs, od, 1)[0] * 100
    first30 = od[yrs < 1900].mean(); last30 = od[yrs >= 1996].mean()
    return dict(n=len(od), median=float(np.median(od)), sd=float(od.std()), mae_clim=float(np.mean(np.abs(e_clim))),
                mae_trend=float(np.mean(np.abs(e_trend))), slope_per_century=float(slope), mean_1869_1899=float(first30), mean_1996_2025=float(last30),
                earliest=float(od.min()), latest=float(od.max())), yrs, od

def fixed_window(lake, a=(11, 1), b=(12, 15)):
    out = {}
    _, yrs, od = baselines(lake)
    for name, arr in (("mean T", tmean), ("HDD", hdd), ("FDD", fdd)):
        x = []
        for y in yrs:
            i0, i1 = idx(dt.date(y, *a)), idx(dt.date(y, *b)) + 1
            x.append(arr[i0:i1].mean() if name == "mean T" else arr[i0:i1].sum())
        x = np.array(x)
        rs = np.corrcoef(np.argsort(np.argsort(x)), np.argsort(np.argsort(od)))[0, 1]
        out[name] = (float(np.corrcoef(x, od)[0, 1]), float(rs))
    return out

def dd(x): d = dt.date(2000, 12, 1) + dt.timedelta(days=round(x)); return d.strftime("%b %-d")
res = {}
for lake in ("mendota", "monona"):
    b, yrs, od = baselines(lake)
    print(f"\n=== {lake.upper()} first freeze-over, winters 1869-70..2025-26: n={b['n']}, median {dd(b['median'])}, sd {b['sd']:.1f} d, "
          f"range {dd(b['earliest'])}..{dd(b['latest'])}; trend {b['slope_per_century']:+.1f} d/century; mean 1869-99 {dd(b['mean_1869_1899'])}, 1996-2025 {dd(b['mean_1996_2025'])}")
    print(f"  baseline MAE: climatology {b['mae_clim']:.1f} d, linear trend {b['mae_trend']:.1f} d")
    for a, bb in (((11, 1), (12, 15)), ((11, 15), (12, 20)), ((12, 1), (12, 31))):
        fw = fixed_window(lake, a, bb)
        print(f"  r(ice-on date, {a[0]}/{a[1]}-{bb[0]}/{bb[1]}): " + ", ".join(f"{k} {v[0]:+.2f} (rank {v[1]:+.2f})" for k, v in fw.items()))
    rows = []
    for label, kw in [("FDD since Oct 1 (page)", dict(kind="fdd", start=(10, 1))),
                      ("FDD since Nov 1", dict(kind="fdd", start=(11, 1))),
                      ("HDD since Jul 1 (page)", dict(kind="hdd", start=(7, 1))),
                      ("HDD since Oct 1", dict(kind="hdd", start=(10, 1))),
                      ("HDD since Nov 1", dict(kind="hdd", start=(11, 1))),
                      ("net deg-days below 32, since Nov 1", dict(kind="net", base=32, start=(11, 1))),
                      ("net deg-days below 32, since Nov 15", dict(kind="net", base=32, start=(11, 15)))]:
        m = model(lake, **kw); rows.append((label, m))
        print(f"  {label:38s} threshold {m['T']:6.0f} (IQR {m['Tiqr'][0]:.0f}-{m['Tiqr'][1]:.0f})  LOO MAE {m['mae']:4.1f} d  RMSE {m['rmse']:4.1f}  r {m['r']:.2f}  within 7 d {m['within7']*100:3.0f}%  n {m['n']} miss {m['miss']}")
    # best simple variant over a small grid
    best = None
    for kind in ("fdd", "net"):
        for base in range(24, 42, 2):
            for start in ((10, 15), (11, 1), (11, 15), (12, 1)):
                m = model(lake, kind=kind, base=base, start=start)
                if m["miss"] == 0 and (best is None or m["mae"] < best[1]["mae"]): best = ((kind, base, start), m)
    (kind, base, start), m = best
    print(f"  best grid: {kind} base {base} since {start[0]}/{start[1]}: threshold {m['T']:.0f}, LOO MAE {m['mae']:.1f} d, r {m['r']:.2f}, within 7 d {m['within7']*100:.0f}%")
    res[lake] = dict(base=b, rows=rows, best=best)
json.dump({k: dict(T_fdd_oct=[m for l, m in v["rows"] if l.startswith("FDD since Oct")][0]["T"],
                   T_hdd_jul=[m for l, m in v["rows"] if l.startswith("HDD since Jul")][0]["T"],
                   best=[v["best"][0], v["best"][1]["T"]]) for k, v in res.items()}, open("/tmp/lakeice_work/thresholds.json", "w"))
