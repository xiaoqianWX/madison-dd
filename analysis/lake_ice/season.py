import json, datetime as dt
import numpy as np
c = json.load(open("/Users/ethan/Downloads/madison_dd/site/climo.json"))
d = json.load(open("/Users/ethan/Downloads/madison_dd/site/data.json"))
ice = json.load(open("/tmp/lakeice_work/iceon.json"))
T = json.load(open("/tmp/lakeice_work/thresholds.json"))
D0 = dt.date(1869, 1, 1); fdd = np.array(c["fdd"], float); idx = lambda x: (x - D0).days
# FDD Oct 1 -> Nov 27 every year (rank this season)
hist = {y: fdd[idx(dt.date(y, 10, 1)):idx(dt.date(y, 11, 27)) + 1].sum() for y in range(1869, 2026)}
obs = {o["date"]: o["fdd"] for o in d["obs"]}
cur = 0.0; day = dt.date(2026, 10, 1)
while day <= dt.date(2026, 11, 27):
    k = day.isoformat()
    cur += obs[k] if k in obs else fdd[idx(day)]
    day += dt.timedelta(days=1)
vals = sorted(hist.values())
print(f"FDD Oct 1-Nov 27, 2026: {cur:.0f}; history median {np.median(vals):.0f}, p10 {np.percentile(vals,10):.0f}, p90 {np.percentile(vals,90):.0f}; "
      f"years with <= {cur:.0f}: {sum(v <= cur for v in vals)} of {len(vals)}")
# ice-on dates in the years with least FDD by Nov 27
low = sorted(hist, key=hist.get)[:8]
print("lowest Oct1-Nov27 FDD years -> Mendota / Monona first freeze:", [(f"{y}-{(y+1)%100:02d}", int(hist[y]), ice['mendota'].get(str(y), ['?'])[0][5:], ice['monona'].get(str(y), ['?'])[0][5:]) for y in low])
for lake in ("mendota", "monona"):
    thr = T[lake]["T_fdd_oct"]
    print(f"\n{lake}: threshold {thr:.0f} FDD since Oct 1; so far {cur:.0f} ({thr-cur:.0f} to go)")
    for m in d["models"]:
        days = [x for x in m["days"] if x["date"] > "2026-11-27"]
        if not days: continue
        s, hit = cur, None
        for x in days:
            s += x["fdd"]
            if s >= thr and not hit: hit = x["date"]
        line = f"  {m['id']:5s} {m.get('init','')[:13]}: +{s-cur:.0f} FDD by {days[-1]['date']} -> total {s:.0f}; threshold {'reached ' + hit if hit else 'not reached'}"
        if days[0].get("mem"):
            n = len(days[0]["mem"]["fdd"]); hits = []
            for j in range(n):
                s2, h2 = cur, None
                for x in days:
                    s2 += x["mem"]["fdd"][j]
                    if s2 >= thr and not h2: h2 = x["date"]
                hits.append(h2)
            got = sorted(h for h in hits if h)
            line += f"; members reaching it by {days[-1]['date'][5:]}: {len(got)} of {n}" + (f" (earliest {got[0][5:]}, median of those {got[len(got)//2][5:]})" if got else "")
        print(line)
# does the FDD threshold model leave a trend? residual = actual - predicted (in-sample threshold)
for lake in ("mendota", "monona"):
    thr = T[lake]["T_fdd_oct"]; yrs, res = [], []
    for y in range(1869, 2026):
        dl = ice[lake].get(str(y))
        if not dl: continue
        a = idx(dt.date(y, 10, 1)); cum = np.cumsum(fdd[a:idx(dt.date(y + 1, 3, 31)) + 1])
        p = dt.date(y, 10, 1) + dt.timedelta(days=int(np.nonzero(cum >= thr)[0][0]) + 1)
        yrs.append(y); res.append((dt.date.fromisoformat(dl[0]) - p).days)
    yrs, res = np.array(yrs), np.array(res)
    print(f"{lake}: residual trend {np.polyfit(yrs, res, 1)[0]*100:+.1f} d/century (raw trend was ~+7-8); mean residual 1869-99 {res[yrs<1900].mean():+.1f}, 1996-2025 {res[yrs>=1996].mean():+.1f}")
