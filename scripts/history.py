"""Build site/climo.json: daily HDD/CDD/FDD, precipitation and snowfall for Madison's whole period of record.

usage: python3 scripts/history.py [--out site/climo.json]

Source: ACIS daily max/min for the threaded record (MSNthr: downtown/UW sites from 1869, the airport from
1939). Degree days use the same NWS rounding as the live page (common.degree_days). The record is nearly
complete (17 missing values through 2026); gaps of up to 7 days are filled by linear interpolation of max and
min separately, and the filled dates are listed in the output.

Precipitation (from 1869) and snowfall (from 1884) are not interpolated. Trace counts as zero. A missing
snowfall is set to zero when it could not have snowed measurably (May-Sep, no precipitation that day, or a
daily minimum of 35 F or more); every other missing value stays null, and the page leaves any season that
contains one out of that element's statistics. The page computes percentiles, records and
ranks from these daily values client-side, so any season definition or comparison period works without a
rebuild. One request, about 60k days, a few seconds; build.py calls this when climo.json is missing or behind.
"""
import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import STATION, UTC, climate_day, degree_days, post_json  # noqa: E402
from obs import amount  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ACIS = "https://data.rcc-acis.org/StnData"
MAX_FILL = 7


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _fill(vals, max_gap=MAX_FILL):
    """Linear interpolation across interior runs of None no longer than max_gap. Returns (filled, indices)."""
    out, filled = list(vals), []
    i, n = 0, len(vals)
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        if 0 < i and j < n and j - i <= max_gap:
            a, b = out[i - 1], out[j]
            for k in range(i, j):
                out[k] = a + (b - a) * (k - i + 1) / (j - i + 1)
                filled.append(k)
        i = j
    return out, filled


def build(edate):
    r = post_json(ACIS, {"sid": STATION["acis"], "sdate": "por", "edate": edate.isoformat(),
                         "elems": [{"name": "maxt"}, {"name": "mint"}, {"name": "pcpn"}, {"name": "snow"}],
                         "meta": ["name", "valid_daterange"]})
    rows = r["data"]
    start = dt.date.fromisoformat(rows[0][0])
    raw_lo = [_num(x[2]) for x in rows]
    hi, fh = _fill([_num(x[1]) for x in rows])
    lo, fl = _fill(raw_lo)
    pcpn = [amount(x[3]) for x in rows]
    snow = [amount(x[4]) for x in rows]
    snow0 = next(i for i, v in enumerate(snow) if v is not None)  # snowfall record starts 1884
    snow_zeroed = 0
    for i in range(snow0, len(snow)):
        if snow[i] is None:
            month = int(rows[i][0][5:7])
            if 5 <= month <= 9 or pcpn[i] == 0 or (raw_lo[i] is not None and raw_lo[i] >= 35):
                snow[i] = 0.0
                snow_zeroed += 1
    # trailing days ACIS has not ingested yet stay out (the live page gets them from data.json)
    while hi and (hi[-1] is None or lo[-1] is None):
        hi.pop(), lo.pop()
    out = {"hdd": [], "cdd": [], "fdd": []}
    for a, b in zip(hi, lo):
        dd = degree_days(a, b) if a is not None and b is not None else None
        for k in out:
            out[k].append(dd[k] if dd else None)
    compact = lambda vs: [v if v is None or v != int(v) else int(v) for v in vs]  # 0 rather than 0.0 in JSON
    out["pcpn"] = compact(pcpn[:len(hi)])
    out["snow"] = compact(snow[:len(hi)])
    through = start + dt.timedelta(days=len(hi) - 1)
    filled = sorted({(start + dt.timedelta(days=k)).isoformat() for k in fh + fl if k < len(hi)})
    missing = sum(v is None for v in out["hdd"])
    nulls = {k: sum(v is None for v in out[k][(snow0 if k == "snow" else 0):]) for k in ("pcpn", "snow")}
    return {
        "generated": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M+00:00"),
        "station": STATION["acis"], "name": r["meta"].get("name"),
        "start": start.isoformat(), "through": through.isoformat(),
        "filled": filled, "missing": missing,
        "snow_start": (start + dt.timedelta(days=snow0)).isoformat(), "snow_zeroed": snow_zeroed,
        "precip_missing": nulls["pcpn"], "snow_missing": nulls["snow"], **out,
    }


def write(out):
    t = time.time()
    c = build(climate_day(dt.datetime.now(UTC)) - dt.timedelta(days=1))
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, separators=(",", ":")))
    tmp.replace(out)
    print(f"climo {c['start']}..{c['through']} ({len(c['hdd'])} d, {len(c['filled'])} filled, "
          f"{c['missing']} missing; precip {c['precip_missing']} missing; snowfall from {c['snow_start']}, "
          f"{c['snow_zeroed']} set to 0, {c['snow_missing']} missing) -> {out} "
          f"({out.stat().st_size / 1e3:.0f} kB), {time.time() - t:.0f} s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "site" / "climo.json")
    write(ap.parse_args().out)


if __name__ == "__main__":
    main()
