"""How much does a 1.5 deg grid (the S2S archive's) cost at MSN? Same IFS HRES 0.1 deg messages, two ways:
the page's bilinear value from the 0.1 deg grid, and bilinear from only the four 1.5 deg points around MSN
(42.0/43.5 N, 90.0/88.5 W), as MARS would hand them out. Then NWS-rounded daily degree days from each.

usage: python3 analysis/ec46/resolution.py [YYYYMMDDHH ...]   (default: the 00Z runs still on the open-data portal)
"""
import datetime as dt
import json
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import models  # noqa: E402
from common import STATION, UTC, check_grib, climate_day, degree_days, get, get_range, grib_point, k_to_f  # noqa: E402

LAT, LON = STATION["lat"], STATION["lon"]
C_LATS, C_LONS = (42.0, 43.5), (-90.0, -88.5)
WY, WX = (LAT - C_LATS[0]) / 1.5, (LON - C_LONS[0]) / 1.5
SRC = models.ECMWF[0]


def coarse(msg):
    import eccodes
    check_grib(msg)
    g = eccodes.codes_new_from_message(msg)
    try:
        ni, nj = eccodes.codes_get(g, "Ni"), eccodes.codes_get(g, "Nj")
        la0 = eccodes.codes_get(g, "latitudeOfFirstGridPointInDegrees")
        lo0 = eccodes.codes_get(g, "longitudeOfFirstGridPointInDegrees")
        di = eccodes.codes_get(g, "iDirectionIncrementInDegrees")
        dj = eccodes.codes_get(g, "jDirectionIncrementInDegrees")
        south_up = eccodes.codes_get(g, "jScansPositively") == 1
        v = eccodes.codes_get_values(g).reshape(nj, ni)
    finally:
        eccodes.codes_release(g)
    row = lambda la: int(round(((la - la0) if south_up else (la0 - la)) / dj))
    col = lambda lo: int(round(((lo - lo0) % 360) / di))
    p = {(a, b): v[row(a), col(b)] for a in C_LATS for b in C_LONS}
    return ((1 - WX) * (1 - WY) * p[C_LATS[0], C_LONS[0]] + WX * (1 - WY) * p[C_LATS[0], C_LONS[1]]
            + (1 - WX) * WY * p[C_LATS[1], C_LONS[0]] + WX * WY * p[C_LATS[1], C_LONS[1]])


def one(init, step, w):
    stem = models._ifs_stem(SRC, init, step)
    idx = [json.loads(l) for l in get(stem + ".index").decode().splitlines() if l.strip()]
    out = {}
    for r in idx:
        if r["param"] in (f"mx2t{w}", f"mn2t{w}") and r.get("levtype", "sfc") == "sfc":
            msg = get_range(stem + ".grib2", r["_offset"], r["_length"])
            fine, info = grib_point(msg)
            assert info["shortName"] == r["param"] and int(info["endStep"]) == step, info
            out[r["param"][:2]] = (k_to_f(fine), k_to_f(coarse(msg)))
    assert len(out) == 2, (init, step, out)
    return init + dt.timedelta(hours=step - w), w, out


def run(init):
    steps = [(s, 3) for s in range(3, 145, 3)] + [(s, 6) for s in range(150, 361, 6)]
    with ThreadPoolExecutor(16) as ex:
        res = list(ex.map(lambda sw: one(init, *sw), steps))
    days = defaultdict(lambda: {"h": 0, "mx": [], "mn": []})
    for t0, w, o in res:
        d = days[climate_day(t0)]
        d["h"] += w
        d["mx"].append(o["mx"]); d["mn"].append(o["mn"])
    rows = []
    for day in sorted(days):
        d = days[day]
        if d["h"] != 24:
            continue  # partial first/last climate day
        f = (max(x[0] for x in d["mx"]), min(x[0] for x in d["mn"]))
        c = (max(x[1] for x in d["mx"]), min(x[1] for x in d["mn"]))
        rows.append((day, f, c, degree_days(*f)["hdd"], degree_days(*c)["hdd"]))
    return rows


def main():
    if len(sys.argv) > 1:
        inits = [dt.datetime.strptime(a, "%Y%m%d%H").replace(tzinfo=UTC) for a in sys.argv[1:]]
    else:
        today = dt.datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        inits = [today - dt.timedelta(days=k) for k in range(5, -1, -1)]
    print(f"1.5 deg weights: wx {WX:.3f} (toward 88.5 W), wy {WY:.3f} (toward 43.5 N)")
    allr = []
    for init in inits:
        try:
            rows = run(init)
        except Exception as e:
            print(f"{init:%Y-%m-%d %HZ}: skipped ({str(e)[:60]})")
            continue
        allr += rows
        n = min(14, len(rows))
        hf, hc = sum(r[3] for r in rows[:n]), sum(r[4] for r in rows[:n])
        print(f"{init:%Y-%m-%d %HZ}: {n}-day HDD 0.1 deg {hf}, 1.5 deg {hc} ({hc - hf:+d}); daily "
              + " ".join(f"{r[4] - r[3]:+d}" for r in rows[:n]))
    if not allr:
        return
    dmx = np.array([r[2][0] - r[1][0] for r in allr]); dmn = np.array([r[2][1] - r[1][1] for r in allr])
    dh = np.array([r[4] - r[3] for r in allr])
    print(f"\n{len(allr)} forecast days: 1.5 minus 0.1 deg: max {dmx.mean():+.2f} F (MAE {abs(dmx).mean():.2f}, "
          f"worst {dmx[np.argmax(abs(dmx))]:+.1f}), min {dmn.mean():+.2f} F (MAE {abs(dmn).mean():.2f}, "
          f"worst {dmn[np.argmax(abs(dmn))]:+.1f}), HDD/day {dh.mean():+.2f} (MAE {abs(dh).mean():.2f})")


if __name__ == "__main__":
    main()
