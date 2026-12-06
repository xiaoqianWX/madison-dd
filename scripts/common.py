"""Shared helpers: HTTP with retries, GRIB point extraction, climate-day bucketing, NWS degree-day rules."""
import datetime as dt
import json
import math
import threading
import time
import urllib.error
import urllib.request

import numpy as np

UTC = dt.timezone.utc

# Dane County Regional Airport (ACIS meta for MSN / USW00014837)
STATION = {"id": "MSN", "acis": "MSNthr", "name": "Madison, WI (Dane County Regional Airport)",
           "lat": 43.14069, "lon": -89.34521, "elev_ft": 859}

# NWS climate day = local standard time midnight to midnight; CST = UTC-6, so 06Z to 06Z all year
DAY_START_UTC = 6
BASES = {"hdd": 65, "cdd": 65, "fdd": 32}
UA = "madison-degree-days/1.0"


def get(url, headers=None, data=None, tries=4, timeout=120):
    for i in range(tries):
        req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as f:
                return f.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if getattr(e, "code", None) in (401, 403, 404) or i == tries - 1:
                raise
            time.sleep(2 ** i)


def get_range(url, start, length, tries=3):
    for i in range(tries):
        b = get(url, {"Range": f"bytes={start}-{start + length - 1}"})
        if len(b) == length:
            return b
        time.sleep(2 ** i)
    raise IOError(f"{url}: got {len(b)} of {length} bytes at offset {start}")


def check_grib(msg):
    """Raise unless msg is exactly one whole GRIB message. ecCodes prints "No final 7777" for a cut-off message
    but can still hand back a handle that decodes to garbage (IFS sf of 8.5e9 inches on 2026-12-01, when a
    mirror's index and file disagreed)."""
    ed = msg[7] if len(msg) > 16 else None
    n = int.from_bytes(msg[8:16], "big") if ed == 2 else int.from_bytes(msg[4:7], "big") if ed == 1 else -1
    if msg[:4] != b"GRIB" or msg[-4:] != b"7777" or n != len(msg):
        raise ValueError(f"incomplete GRIB message: {len(msg)} bytes, header says {n}")


def post_json(url, payload):
    return json.loads(get(url, {"Content-Type": "application/json"}, json.dumps(payload).encode()))


_GEOM = {}
_GEOM_LOCK = threading.Lock()
_GRID_KEYS = ("gridType", "Ni", "Nj", "latitudeOfFirstGridPointInDegrees", "longitudeOfFirstGridPointInDegrees",
              "latitudeOfLastGridPointInDegrees", "longitudeOfLastGridPointInDegrees", "jScansPositively",
              "iScansNegatively")


def _geometry(eccodes, gid, vals, lat, lon):
    """Bilinear corner indices and weights for (lat, lon) on this message's grid. Building the coordinate vectors
    costs ~55 ms per message (far more than decoding the values), so each grid is worked out once and checked
    once against eccodes' own nearest point."""
    key = (tuple(eccodes.codes_get(gid, k) for k in _GRID_KEYS), lat, lon)
    g = _GEOM.get(key)
    if g is not None:
        return g
    ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
    lats = np.array(eccodes.codes_get_array(gid, "distinctLatitudes"), float)
    lons = np.array(eccodes.codes_get_array(gid, "distinctLongitudes"), float)
    assert len(lats) == nj and len(lons) == ni
    if eccodes.codes_get(gid, "jScansPositively") == 0:
        lats = np.sort(lats)[::-1]
    else:
        lats = np.sort(lats)
    assert eccodes.codes_get(gid, "iScansNegatively") == 0
    lon0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
    lons = np.sort(np.mod(lons - lon0, 360)) + lon0  # order as stored, starting at the first point
    # rows: bracket the latitude; columns: bracket the longitude (periodic)
    asc = lats[::-1] if lats[0] > lats[-1] else lats
    k = np.searchsorted(asc, lat) - 1
    j0 = int(k if lats[0] < lats[-1] else nj - 2 - k)
    j1 = j0 + 1
    x = np.mod(lon - lons[0], 360)
    dx = 360.0 / ni
    i0 = int(math.floor(x / dx)) % ni
    i1 = (i0 + 1) % ni
    wx = (x - i0 * dx) / dx
    wy = (lat - lats[j0]) / (lats[j1] - lats[j0])
    # orientation check: the grid point eccodes calls nearest must be one of the four corners used
    nearest = eccodes.codes_grib_find_nearest(gid, lat, lon)[0]
    corners = [vals[j0, i0], vals[j0, i1], vals[j1, i0], vals[j1, i1]]
    assert any(abs(c - nearest["value"]) < 1e-4 for c in corners), (nearest, corners, lats[j0], lons[i0])
    g = (j0, j1, i0, i1, wx, wy)
    with _GEOM_LOCK:
        _GEOM[key] = g
    return g


def grib_point(msg, lat=STATION["lat"], lon=STATION["lon"]):
    """Bilinear value at (lat, lon) from one GRIB message on a regular lat-lon or regular Gaussian grid.

    Returns (value, info) where info carries the step range so callers can check bucket bounds.
    """
    import eccodes
    check_grib(msg)
    gid = eccodes.codes_new_from_message(msg)
    try:
        ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        vals = eccodes.codes_get_values(gid).reshape(nj, ni)
        info = {k: eccodes.codes_get(gid, k) for k in ("shortName", "startStep", "endStep", "dataDate",
                                                        "dataTime", "stepUnits")}
        j0, j1, i0, i1, wx, wy = _geometry(eccodes, gid, vals, lat, lon)
    finally:
        eccodes.codes_release(gid)
    v = ((1 - wx) * (1 - wy) * vals[j0, i0] + wx * (1 - wy) * vals[j0, i1]
         + (1 - wx) * wy * vals[j1, i0] + wx * wy * vals[j1, i1])
    return float(v), info


def k_to_f(k):
    return (k - 273.15) * 9 / 5 + 32


def climate_day(t):
    """Climate date (local standard time) of a UTC instant (an instant at exactly 06Z opens a day)."""
    return (t - dt.timedelta(hours=DAY_START_UTC)).date()


def day_bounds(d):
    t0 = dt.datetime(d.year, d.month, d.day, DAY_START_UTC, tzinfo=UTC)
    return t0, t0 + dt.timedelta(days=1)


def round_half_up(x):
    return int(math.floor(x + 0.5))


def degree_days(tmax, tmin):
    """NWS rules: whole-degree max/min, mean rounded half up, then departures from the bases."""
    tavg = round_half_up((round_half_up(tmax) + round_half_up(tmin)) / 2)
    return {"hdd": max(0, BASES["hdd"] - tavg), "cdd": max(0, tavg - BASES["cdd"]),
            "fdd": max(0, BASES["fdd"] - tavg)}


def daily_from_buckets(buckets, init, end, partial_obs=None, max_gap_h=1.0):
    """Aggregate (t0, t1, tmax_f, tmin_f) buckets into climate days (06Z-06Z).

    Buckets with t0 == t1 are instantaneous samples (WN3 hourly); a sample exactly at 06Z counts for both
    adjacent days. A day is kept only when the run covers it completely: interval buckets must tile it
    without gaps, samples must be no more than `max_gap_h` apart. A run that starts mid-day (init after
    06Z) can still produce that day if `partial_obs(day_start, init)` returns observed (max, min) for the
    uncovered head; such days carry a `blend` record.
    """
    one = dt.timedelta(days=1)
    days = {}
    for t0, t1, hi, lo in buckets:
        if t1 > t0:
            d = climate_day(t0 + (t1 - t0) / 2)
            s, e = day_bounds(d)
            if t0 < s or t1 > e:
                continue
            keys = [d]
        else:
            d = climate_day(t0)
            keys = [d, d - one] if t0 == day_bounds(d)[0] else [d]
        for k in keys:
            days.setdefault(k, []).append((t0, t1, hi, lo))
    out = []
    for d in sorted(days):
        s, e = day_bounds(d)
        if e > end or init >= e:
            continue
        rows = sorted(days[d])
        head = max(s, init)
        if rows[0][1] > rows[0][0]:  # interval buckets: must tile [head, e]
            covered = sum((t1 - t0 for t0, t1, _, _ in rows), dt.timedelta())
            if covered != e - head:
                continue
        else:
            times = [head] + [r[0] for r in rows if r[0] >= head] + [e]
            gaps = [(b - a).total_seconds() / 3600 for a, b in zip(times, times[1:])]
            if max(gaps) > max_gap_h + 1e-9:
                continue
        hi = max(r[2] for r in rows if r[0] >= head or r[1] > r[0])
        lo = min(r[3] for r in rows if r[0] >= head or r[1] > r[0])
        row = {"date": d.isoformat()}
        if init > s:
            ob = partial_obs(s, init) if partial_obs else None
            if ob is None:
                continue
            hi, lo = max(hi, ob[0]), min(lo, ob[1])
            row["blend"] = {"obs_to": init.strftime("%HZ"), "obs_max": ob[0], "obs_min": ob[1]}
        row.update({"tmax": round(hi, 1), "tmin": round(lo, 1), **degree_days(hi, lo)})
        out.append(row)
    return out


def daily_sums(pbuckets, init, end, partial=None):
    """Sum (t0, t1, precip_in, snow_in) interval buckets into climate days (06Z-06Z), keyed by ISO date.

    A day is kept only when its buckets tile it exactly. When the run starts mid-day, the uncovered head comes
    from `partial(day_start, init)` -> (precip, snow) or None (then the day is dropped). snow_in may be None
    (model has no snowfall), which makes the day's snow None.
    """
    days = {}
    for t0, t1, p, sn in pbuckets:
        d = climate_day(t0 + (t1 - t0) / 2)
        s, e = day_bounds(d)
        if t0 >= s and t1 <= e:
            days.setdefault(d, []).append((t0, t1, p, sn))
    out = {}
    for d in sorted(days):
        s, e = day_bounds(d)
        if e > end or init >= e:
            continue
        head = max(s, init)
        rows = [r for r in days[d] if r[0] >= head]
        if sum((r[1] - r[0] for r in rows), dt.timedelta()) != e - head:
            continue
        p = sum(r[2] for r in rows)
        sn = None if any(r[3] is None for r in rows) else sum(r[3] for r in rows)
        if init > s:
            ob = partial(s, init) if partial else None
            if ob is None:
                continue
            p += ob[0]
            sn = None if sn is None else sn + ob[1]
        out[d.isoformat()] = {"pcpn": round(p, 3), "snow": None if sn is None else round(sn, 2)}
    return out
