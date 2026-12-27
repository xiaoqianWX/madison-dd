"""Build site/data.json for the Madison degree-day outlook page.

usage: python3 scripts/build.py [--models gfs,ifs,wn3,gefs,ec46] [--out site/data.json]

Also refreshes site/climo.json (scripts/history.py) when it is missing or more than a week behind, and
site/lakes.json (scripts/lakes.py, Mendota/Monona ice dates) on every run.

Observed season-to-date (ACIS + NWS CLI) + daily normals + each model's latest complete run, as climate days
(06Z-06Z = local standard midnight to midnight), with degree days, precipitation and snowfall. Model days start
after the last observed day; when a run starts after 06Z of that day, the head of the day comes from hourly
ASOS obs (flagged `blend`). GEFS and EC46 come back per member: each member's days are worked out on their own, then
averaged, and the members' daily values are kept (`mem`) for the page's spread.
"""
import argparse
import datetime as dt
import functools
import json
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BASES, STATION, UTC, climate_day, daily_from_buckets, daily_sums  # noqa: E402
import models  # noqa: E402
import history  # noqa: E402
import lakes  # noqa: E402
import obs  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# the partial-first-day ASOS lookups are the same for every ensemble member
hourly_obs = functools.lru_cache(None)(obs.hourly_obs)
hourly_precip = functools.lru_cache(None)(obs.hourly_precip)
MEAN_KEYS = (("tmax", 1), ("tmin", 1), ("hdd", 2), ("cdd", 2), ("fdd", 2), ("pcpn", 3), ("snow", 2))
MEM_KEYS = (("hdd", 0), ("cdd", 0), ("fdd", 0), ("pcpn", 2), ("snow", 1))


def run_days(buckets, pbuckets, init, end, gap, last_obs):
    """Climate days of one deterministic run or one member: temperature, degree days, precip, snowfall."""
    days = daily_from_buckets(buckets, init, end, partial_obs=hourly_obs, max_gap_h=gap)
    days = [d for d in days if dt.date.fromisoformat(d["date"]) > last_obs]
    pdays = daily_sums(pbuckets, init, end, partial=hourly_precip)
    for d in days:
        d.update(pdays.get(d["date"], {"pcpn": None, "snow": None}))
    return days


def ensemble_days(members):
    """Member-mean days (only dates every member covers) with each member's daily values under `mem`."""
    by = [{d["date"]: d for d in days} for days in members]
    out = []
    for date in sorted(set.intersection(*(set(b) for b in by))):
        rows = [b[date] for b in by]
        row = {"date": date}
        if "blend" in rows[0]:
            row["blend"] = rows[0]["blend"]
        for k, nd in MEAN_KEYS:
            vals = [r[k] for r in rows]
            row[k] = None if None in vals else round(sum(vals) / len(vals), nd)
        row["mem"] = {k: [None if r[k] is None else (round(r[k], nd) if nd else r[k]) for r in rows]
                      for k, nd in MEM_KEYS}
        out.append(row)
    return out


def seasons(today):
    y = today.year
    h0 = dt.date(y if today.month >= 7 else y - 1, 7, 1)
    f0 = dt.date(y if today.month >= 10 else y - 1, 10, 1)
    return {
        "hdd": {"start": h0.isoformat(), "end": dt.date(h0.year + 1, 6, 30).isoformat(), "label": "Jul 1 – Jun 30"},
        "cdd": {"start": dt.date(y, 1, 1).isoformat(), "end": dt.date(y, 12, 31).isoformat(), "label": "Jan 1 – Dec 31"},
        "fdd": {"start": f0.isoformat(), "end": dt.date(f0.year + 1, 4, 30).isoformat(), "label": "Oct 1 – Apr 30"},
        "pcpn": {"start": dt.date(y, 1, 1).isoformat(), "end": dt.date(y, 12, 31).isoformat(), "label": "Jan 1 – Dec 31"},
        "snow": {"start": h0.isoformat(), "end": dt.date(h0.year + 1, 6, 30).isoformat(), "label": "Jul 1 – Jun 30"},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="gfs,ifs,wn3,gefs,ec46")
    ap.add_argument("--out", type=Path, default=ROOT / "site" / "data.json")
    ap.add_argument("--wn3-every", type=int, default=1, help="WN3 lead-hour stride (1 = every hour)")
    ap.add_argument("--force", action="store_true", help="re-download runs already in data.json")
    A = ap.parse_args()

    now = dt.datetime.now(UTC)
    today = climate_day(now)
    seas = seasons(today)
    first = min(dt.date.fromisoformat(s["start"]) for s in seas.values())
    last = max(dt.date.fromisoformat(s["end"]) for s in seas.values())

    prev_data = {}
    if A.out.exists():
        try:
            prev_data = json.loads(A.out.read_text())
        except Exception:
            pass
    t = time.time()
    # the last build's obs stand in for values neither ACIS nor NWS CLI can give right now (IEM down)
    observed = obs.observed(first, today, {dt.date.fromisoformat(o["date"]): o for o in prev_data.get("obs", [])})
    last_obs = dt.date.fromisoformat(observed[-1]["date"])
    norms = obs.normals(first, max(last, today + dt.timedelta(days=20)))
    print(f"obs {observed[0]['date']}..{last_obs} ({len(observed)} d), normals {len(norms)} d, "
          f"{time.time() - t:.0f} s")

    old = {m["id"]: m for m in prev_data.get("models", [])}

    def carry(prev, note=None):
        """Reuse a run already in data.json, minus the days observed since."""
        prev = dict(prev)
        prev["days"] = [d for d in prev["days"] if dt.date.fromisoformat(d["date"]) > last_obs]
        prev.pop("stale", None)
        if note:
            prev["stale"] = note
        return prev

    wanted = A.models.split(",")
    built = {}

    def build_one(mid):
        t = time.time()
        prev = old.get(mid)
        try:
            init = models.LATEST[mid]()
            if not A.force and prev and not prev.get("error") and prev.get("init") == init.isoformat() \
                    and (mid != "wn3" or prev.get("every_h", 1) == A.wn3_every) \
                    and all("pcpn" in d for d in prev["days"]):
                built[mid] = carry(prev)
                print(f"{mid}: init {init:%Y-%m-%d %HZ} already in {A.out.name}, reused")
                return
            kw = {"every_h": A.wn3_every} if mid == "wn3" else {}
            init, end, buckets, meta, pbuckets = models.SOURCES[mid](init=init, **kw)
            gap = float(A.wn3_every) if mid == "wn3" else 1.0
            if isinstance(buckets, dict):  # ensemble members
                days = ensemble_days([run_days(buckets[k], pbuckets[k], init, end, gap, last_obs) for k in buckets])
            else:
                days = run_days(buckets, pbuckets, init, end, gap, last_obs)
            built[mid] = {"id": mid, **meta, "init": init.isoformat(), "end": end.isoformat(), "days": days}
            if mid == "wn3":
                built[mid]["every_h"] = A.wn3_every
            print(f"{mid}: init {init:%Y-%m-%d %HZ}, {len(days)} forecast days "
                  f"({days[0]['date']}..{days[-1]['date']}), {time.time() - t:.0f} s")
        except Exception as e:
            traceback.print_exc()
            if prev and not prev.get("error"):
                built[mid] = carry(prev, f"{type(e).__name__}: {e}"[:200])
                print(f"{mid}: FAILED, kept previous run {prev['init']}")
            else:
                built[mid] = {"id": mid, "label": mid.upper(), "error": f"{type(e).__name__}: {e}"[:200], "days": []}
                print(f"{mid}: FAILED")

    # EC46 spends ~10 min queued at the ECMWF Data Store, so it runs in a thread beside the others
    slow = [m for m in wanted if m == "ec46"]
    with ThreadPoolExecutor(max(1, len(slow))) as bg:
        futures = [bg.submit(build_one, m) for m in slow]
        for mid in wanted:
            if mid not in slow:
                build_one(mid)
        for f in futures:
            f.result()
    # models not requested this time keep their last run
    for mid, prev in old.items():
        if mid not in built and not prev.get("error"):
            built[mid] = carry(prev)
            print(f"{mid}: not requested, kept run {prev['init']}")
    out_models = [built[m] for m in models.ORDER if m in built] + \
                 [v for k, v in built.items() if k not in models.ORDER]

    data = {
        "generated": now.isoformat(timespec="minutes"),
        "today": today.isoformat(),
        "station": STATION,
        "bases": BASES,
        "seasons": seas,
        "obs": observed,
        "normals": norms,
        "models": out_models,
    }
    A.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = A.out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    tmp.replace(A.out)
    print(f"wrote {A.out} ({A.out.stat().st_size / 1e3:.0f} kB)")

    # period-of-record history for percentiles/records: only complete seasons matter, so a weekly refresh is plenty
    climo = A.out.with_name("climo.json")
    try:
        through = dt.date.fromisoformat(json.loads(climo.read_text())["through"]) if climo.exists() else None
        if through is None or (last_obs - through).days > 7 or "snow" not in json.loads(climo.read_text()):
            history.write(climo)
    except Exception:
        traceback.print_exc()
        print("climo: refresh failed, kept the existing file")

    # lake ice dates: two small pages, so refresh every run and pick up a new freeze-over as soon as SCO posts it
    try:
        lakes.write(A.out.with_name("lakes.json"))
    except Exception:
        traceback.print_exc()
        print("lakes: refresh failed, kept the existing file")


if __name__ == "__main__":
    main()
