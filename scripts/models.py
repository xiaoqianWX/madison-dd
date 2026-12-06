"""Madison point series of 2 m max/min temperature, precipitation and snowfall from each model run.

Every source returns (init, end, buckets, meta, pbuckets): buckets are (t0, t1, tmax_f, tmin_f) in UTC,
pbuckets (t0, t1, precip_in, snow_in) with snow_in None when the model has no snowfall:
  GFS  sflux (native ~13 km Gaussian), 6-h TMAX/TMIN and 6-h mean PRATE, 0-384 h; snowfall = that precip x
       the 6-h mean categorical-snow fraction (pgrb2 0.25 deg; sflux has none) at 10:1   -- AWS open data
  IFS  ECMWF HRES 0.1 deg, mx2t3/mn2t3 to 144 h then mx2t6/mn2t6 to 360 h; tp and sf (snowfall water
       equivalent, 10:1) differenced between steps                         -- ECMWF open data (Google mirror)
  WN3  WeatherNext 3 64-member mean, station-head 2 m T (0.05 deg), hourly samples 1-360 h; hourly
       total precipitation (0.1 deg); no snowfall field                        -- GCS (needs gcloud auth)
  GEFS NCEP GEFS v12, all 31 members, 6-h TMAX/TMIN, APCP and CSNOW to 840 h (00Z only; 0.25 deg to 240 h,
       0.5 deg after), returned per member                                     -- AWS open data
  EC46 ECMWF ENS extended range, all 101 members, 6-h mx2t6/mn2t6 and tp, 24-h sf, 6-1104 h (00Z), from
       the S2S archive at 1.5 deg, released ~2 d 11 h after the run; returned per member
                                                     -- ECMWF Data Store (needs ~/.cdsapirc)
GRIB messages are byte-range fetched, decoded in memory, reduced to one bilinear point value and dropped
(EC46 comes as small area-cropped files, read the same way and deleted).
"""
import datetime as dt
import html
import json
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from common import STATION, UTC, get, get_range, grib_point, k_to_f

H = dt.timedelta(hours=1)
M_TO_IN = 1000 / 25.4
SLR = 10  # snow-to-liquid ratio for model snowfall


def _span(field):
    """(a, b) hours from a wgrib2 inventory time field like "18-24 hour ave fcst"."""
    return tuple(map(int, re.match(r"(\d+)-(\d+) hour", field).groups()))


def _msg(url, lines, i):
    """Byte range of inventory line i (the last message runs to the end of the file)."""
    start = int(lines[i].split(":")[1])
    if i + 1 < len(lines):
        return get_range(url, start, int(lines[i + 1].split(":")[1]) - start)
    return get(url, {"Range": f"bytes={start}-"})


def _latest(candidates, ok):
    for init in candidates:
        try:
            if ok(init):
                return init
        except Exception:
            pass
    raise RuntimeError("no complete run found")


def _recent_inits(every_h, back_h=48, lag_h=3):
    now = dt.datetime.now(UTC) - dt.timedelta(hours=lag_h)
    t = now.replace(minute=0, second=0, microsecond=0)
    t -= dt.timedelta(hours=t.hour % every_h)
    return [t - dt.timedelta(hours=every_h * i) for i in range(back_h // every_h + 1)]


# --------------------------------------------------------------------------------------------- GFS
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"


def _gfs_url(init, fh):
    return f"{GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.sfluxgrbf{fh:03d}.grib2"


def _gfs_pgrb(init, fh):
    return f"{GFS}/gfs.{init:%Y%m%d}/{init:%H}/atmos/gfs.t{init:%H}z.pgrb2.0p25.f{fh:03d}"


def _gfs_complete(t):
    """Every sflux and pgrb2 inventory the pull needs is posted (files can land out of order: 2026-11-23 06Z
    had pgrb2 f384 but not f348)."""
    if b"TMAX" not in get(_gfs_url(t, 384) + ".idx", tries=1):
        return False
    urls = [u(t, fh) + ".idx" for fh in range(6, 385, 6) for u in (_gfs_url, _gfs_pgrb)]
    with ThreadPoolExecutor(8) as ex:
        return all(ex.map(lambda u: bool(get(u, tries=2)), urls))


def gfs_latest():
    return _latest(_recent_inits(6), _gfs_complete)


def gfs(init=None, workers=6):
    if init is None:
        init = gfs_latest()
    hours = list(range(6, 385, 6))

    def pick(url, fh, want):
        """{name: point value} for the 6-h window ending at fh, from the messages matching `want`."""
        lines = get(url + ".idx").decode().splitlines()
        out = {}
        for i, ln in enumerate(lines):
            f = ln.split(":")
            if (f[3], f[4]) in want and ("ave" in f[5] or f[3] in ("TMAX", "TMIN")):
                a, b = _span(f[5])
                assert b == fh and b - a == 6, ln
                v, info = grib_point(_msg(url, lines, i))
                assert (info["startStep"], info["endStep"]) == (a, b), info
                out[f[3]] = v
        assert len(out) == len(want), (url, out)
        return out

    def one(fh):
        x = pick(_gfs_url(init, fh), fh, {("TMAX", "2 m above ground"), ("TMIN", "2 m above ground"),
                                          ("PRATE", "surface")})
        frac = pick(_gfs_pgrb(init, fh), fh, {("CSNOW", "surface")})["CSNOW"]
        p_in = max(0.0, x["PRATE"]) * 6 * 3600 / 25.4  # kg m-2 s-1 averaged over 6 h -> mm -> in
        t0, t1 = init + (fh - 6) * H, init + fh * H
        return (t0, t1, k_to_f(x["TMAX"]), k_to_f(x["TMIN"])), (t0, t1, p_in, SLR * p_in * min(1.0, max(0.0, frac)))

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(one, hours))
    meta = {"label": "GFS", "long": "NCEP GFS deterministic", "grid": "native T1534 Gaussian (~13 km)",
            "fields": "6-h TMAX/TMIN at 2 m (sfluxgrb)", "source": "NOAA Open Data (AWS)",
            "pfields": ("6-h mean rate (sfluxgrb PRATE, native grid); snowfall = that "
                        "precipitation × the 6-h mean categorical-snow fraction (CSNOW, 0.25° pgrb2, since sfluxgrb "
                        "has no precipitation type), at 10:1")}
    return init, init + 384 * H, [r[0] for r in res], meta, [r[1] for r in res]


# --------------------------------------------------------------------------------------------- IFS
ECMWF = ["https://storage.googleapis.com/ecmwf-open-data", "https://data.ecmwf.int/forecasts",
         "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"]


def _ifs_stem(base, init, step):
    return (f"{base}/{init:%Y%m%d}/{init:%H}z/ifs/0p1/oper/"
            f"{init:%Y%m%d%H}0000-{step}h-oper-fc-sfc")


def ifs_latest():
    """Newest 00/12Z run with 360 h posted on the Google mirror or the portal (06/18Z 0.1 deg runs stop at 144 h).
    Also needs snowfall at 360 h: the 12Z 2026-11-30 run went out without `sf` from 150 h on, on every mirror."""
    def ok(t):
        for src in ECMWF[:2]:
            try:
                idx = get(_ifs_stem(src, t, 360) + ".index", tries=1)
                if b'"mx2t6"' in idx and b'"sf"' in idx:
                    return True
            except Exception:
                pass
        return False
    return _latest(_recent_inits(12, back_h=72, lag_h=6), ok)


def ifs(init=None, workers=6):
    if init is None:
        init = ifs_latest()
    steps = [(s, 3) for s in range(3, 145, 3)] + [(s, 6) for s in range(150, 361, 6)]

    def one(job):
        step, w = job
        want = {f"mx2t{w}": None, f"mn2t{w}": None, "tp": None, "sf": None}
        for src in ECMWF:
            try:
                stem = _ifs_stem(src, init, step)
                idx = [json.loads(l) for l in get(stem + ".index").decode().splitlines() if l.strip()]
                for r in idx:
                    if r["param"] in want and r.get("levtype", "sfc") == "sfc":
                        v, info = grib_point(get_range(stem + ".grib2", r["_offset"], r["_length"]))
                        acc = r["param"] in ("tp", "sf")  # accumulated from the start of the run
                        assert info["shortName"] == r["param"], (r["param"], info)  # index and file agree
                        assert int(info["endStep"]) == step and int(info["startStep"]) == (0 if acc else step - w), info
                        want[r["param"]] = v if acc else k_to_f(v)
                assert all(v is not None for v in want.values()), want
                break
            except Exception:
                if src == ECMWF[-1]:
                    raise
        t0, t1 = init + (step - w) * H, init + step * H
        return (t0, t1, want[f"mx2t{w}"], want[f"mn2t{w}"]), (step, want["tp"], want["sf"])

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(one, steps))
    buckets = [r[0] for r in res]
    pbuckets, prev = [], (0, 0.0, 0.0)
    for step, tp, sf in sorted(r[1] for r in res):
        p_in = max(0.0, tp - prev[1]) * M_TO_IN
        s_in = SLR * max(0.0, sf - prev[2]) * M_TO_IN
        pbuckets.append((init + prev[0] * H, init + step * H, p_in, s_in))
        prev = (step, tp, sf)
    meta = {"label": "ECMWF IFS", "long": "ECMWF IFS HRES", "grid": "0.1° lat-lon",
            "fields": "3-h (to 144 h) and 6-h max/min 2 m T", "source": "ECMWF Open Data (CC BY 4.0)",
            "pfields": "total precipitation (tp) and snowfall water equivalent (sf, at 10:1), differenced between steps"}
    return init, init + 360 * H, buckets, meta, pbuckets


# --------------------------------------------------------------------------------------------- GEFS
GEFS = "https://noaa-gefs-pds.s3.amazonaws.com"
GEFS_MEMBERS = ["gec00"] + [f"gep{i:02d}" for i in range(1, 31)]
GEFS_HOURS = list(range(6, 841, 6))  # only the 00Z cycle runs past 384 h
GEFS_FINE_TO = 240  # 0.25 deg pgrb2s files stop at 240 h; 0.5 deg pgrb2a after that


def _gefs_key(init, mem, fh):
    day = f"gefs.{init:%Y%m%d}/{init:%H}/atmos"
    if fh <= GEFS_FINE_TO:
        return f"{day}/pgrb2sp25/{mem}.t{init:%H}z.pgrb2s.0p25.f{fh:03d}"
    return f"{day}/pgrb2ap5/{mem}.t{init:%H}z.pgrb2a.0p50.f{fh:03d}"


def _s3_keys(base, prefix):
    """Every key under `prefix` in a public S3 bucket (ListObjectsV2, 1000 per page)."""
    keys, tok = set(), None
    while True:
        q = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if tok:
            q["continuation-token"] = tok
        x = get(f"{base}/?" + urllib.parse.urlencode(q)).decode()
        keys.update(html.unescape(k) for k in re.findall(r"<Key>([^<]+)</Key>", x))
        m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", x)
        if not m:
            return keys
        tok = html.unescape(m.group(1))


def _gefs_complete(t):
    """All 31 members' inventories are posted out to 840 h (files land out of order, so list them all)."""
    if t.hour != 0 or b"TMAX" not in get(f"{GEFS}/{_gefs_key(t, 'gep30', 840)}.idx", tries=1):
        return False
    have = set()
    for sub in ("pgrb2sp25", "pgrb2ap5"):
        have |= _s3_keys(GEFS, f"gefs.{t:%Y%m%d}/{t:%H}/atmos/{sub}/")
    return all(f"{_gefs_key(t, m, fh)}.idx" in have for m in GEFS_MEMBERS for fh in GEFS_HOURS)


def gefs_latest():
    """Newest 00Z run with every member out to 840 h (the 390-840 h range posts ~25-28 h after init)."""
    return _latest(_recent_inits(24, back_h=72, lag_h=6), _gefs_complete)


def _gefs_one(init, mem, fh):
    """One member's 6-h window ending at fh: TMAX/TMIN 2 m, APCP and CSNOW, as (bucket, pbucket, bytes read).
    Adjacent messages are fetched as one byte range."""
    url = f"{GEFS}/{_gefs_key(init, mem, fh)}"
    lines = get(url + ".idx").decode().splitlines()
    want = {("TMAX", "2 m above ground"), ("TMIN", "2 m above ground"), ("APCP", "surface"), ("CSNOW", "surface")}
    pick = []
    for i, ln in enumerate(lines):
        f = ln.split(":")
        if (f[3], f[4]) in want and re.match(r"\d+-\d+ hour", f[5]) and _span(f[5]) == (fh - 6, fh):
            pick.append(i)
    assert sorted(lines[i].split(":")[3] for i in pick) == sorted(n for n, _ in want), (url, pick)
    off = lambda i: int(lines[i].split(":")[1])  # noqa: E731
    runs = []
    for i in pick:
        if runs and runs[-1][-1] == i - 1:
            runs[-1].append(i)
        else:
            runs.append([i])
    out, nbytes = {}, 0
    for run in runs:
        start = off(run[0])
        if run[-1] + 1 < len(lines):
            buf = get_range(url, start, off(run[-1] + 1) - start)
        else:
            buf = get(url, {"Range": f"bytes={start}-"})
        nbytes += len(buf)
        for i in run:
            stop = off(i + 1) - start if i + 1 < len(lines) else len(buf)
            v, info = grib_point(buf[off(i) - start:stop])
            assert (int(info["startStep"]), int(info["endStep"])) == (fh - 6, fh), (url, info)
            out[lines[i].split(":")[3]] = v
    t0, t1 = init + (fh - 6) * H, init + fh * H
    p_in = max(0.0, out["APCP"]) / 25.4  # kg m-2 = mm
    snow = SLR * p_in * min(1.0, max(0.0, out["CSNOW"]))
    return (t0, t1, k_to_f(out["TMAX"]), k_to_f(out["TMIN"])), (t0, t1, p_in, snow), nbytes


def gefs(init=None, workers=32):
    """Every member separately (buckets and pbuckets are {member: [...]}) so degree days and snowfall can be
    worked out per member before averaging."""
    if init is None:
        init = gefs_latest()
    jobs = [(m, fh) for m in GEFS_MEMBERS for fh in GEFS_HOURS]
    t = time.time()
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(lambda j: _gefs_one(init, *j), jobs))
    print(f"  GEFS {init:%Y-%m-%d %HZ}: {len(GEFS_MEMBERS)} members x {len(GEFS_HOURS)} steps, "
          f"{sum(r[2] for r in res) / 1e9:.2f} GB in {time.time() - t:.0f} s")
    buckets = {m: [] for m in GEFS_MEMBERS}
    pbuckets = {m: [] for m in GEFS_MEMBERS}
    for (m, _), r in zip(jobs, res):
        buckets[m].append(r[0])
        pbuckets[m].append(r[1])
    meta = {"label": "GEFS", "long": f"NCEP GEFS v12, {len(GEFS_MEMBERS)}-member mean (control + 30 perturbed)",
            "grid": f"0.25° lat-lon to {GEFS_FINE_TO} h, then 0.5° (model C384, ~25 km)",
            "fields": ("6-h TMAX/TMIN at 2 m from each member; each member's daily max/min and degree days are "
                       "worked out first, then averaged"),
            "source": "NOAA Open Data (AWS)",
            "pfields": ("6-h APCP from each member; snowfall = that precipitation × the member's 6-h mean "
                        "categorical-snow fraction (CSNOW), at 10:1, then averaged over members"),
            "members": len(GEFS_MEMBERS)}
    return init, init + GEFS_HOURS[-1] * H, buckets, meta, pbuckets


# --------------------------------------------------------------------------------------------- WN3
WN3_BUCKET = "weathernext3_statistics_spatial"
WN3_PREFIX = "weathernext_3_0_0_statistics/zarr/2026_to_present"
WN3_VAR = "station_head_temperature_2m_mean"
WN3_PVAR = "total_precipitation_1hr_mean"  # 0.1 deg, metres in the hour ending at the lead time
_tok = {"t": None, "at": 0.0}
_lock = threading.Lock()


def _token(force=False):
    with _lock:
        if force or _tok["t"] is None or time.time() - _tok["at"] > 2400:
            _tok["t"] = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True,
                                       text=True, check=True).stdout.strip()
            _tok["at"] = time.time()
        return _tok["t"]


def _auth():
    return {"Authorization": f"Bearer {_token()}", "User-Agent": "madison-degree-days/1.0"}


def _gcs(obj):
    return get(f"https://storage.googleapis.com/{WN3_BUCKET}/{obj}", _auth(), timeout=300)


def _gcs_exists(obj):
    url = f"https://storage.googleapis.com/storage/v1/b/{WN3_BUCKET}/o/{urllib.parse.quote(obj, safe='')}"
    try:
        get(url, _auth(), tries=2)
        return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def _gcs_names(prefix):
    """Object names under `prefix` (JSON API listing). Includes 6-byte "folder/" placeholder objects."""
    names, tok = [], None
    while True:
        q = {"prefix": prefix, "fields": "items(name),nextPageToken", "maxResults": "1000"}
        if tok:
            q["pageToken"] = tok
        r = json.loads(get(f"https://storage.googleapis.com/storage/v1/b/{WN3_BUCKET}/o?"
                           + urllib.parse.urlencode(q), _auth()))
        names += [i["name"] for i in r.get("items", [])]
        tok = r.get("nextPageToken")
        if not tok:
            return names


def _zarr_1d(obj, dtype):
    import zstandard
    return np.frombuffer(zstandard.ZstdDecompressor().decompressobj().decompress(_gcs(obj)), dtype=dtype)


def _wn3_latest(back_h=36, min_leads=360):
    """Newest WN3 run that reaches `min_leads` h (00/06/12/18Z; the other hourly runs stop at 48 h) and
    whose lead chunks are all written. Chunks land out of order while a run is being written (2026-11-20:
    the last lead existed with 189 of 360 still missing), so count them all rather than probe the last."""
    now = dt.datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    for i in range(back_h):
        init = now - i * H
        base = f"{WN3_PREFIX}/{init:%Y%m%d}_{init:%H}hr_01_preds/predictions.zarr"
        try:
            meta = json.loads(_gcs(f"{base}/zarr.json"))["consolidated_metadata"]["metadata"]
        except urllib.error.HTTPError:
            continue
        nlead = meta[WN3_VAR]["shape"][0]
        if nlead < min_leads:
            continue
        if all(_wn3_complete(base, v, meta[v]["shape"][0]) for v in (WN3_VAR, WN3_PVAR)):
            return init, base, meta
    raise RuntimeError("no complete WN3 run in the last %d h" % back_h)


def _wn3_complete(base, var, nlead):
    pre = f"{base}/{var}/c/"
    have = {n[len(pre):] for n in _gcs_names(pre)}
    return all(f"{k}/0/0" in have for k in range(nlead))


def _bilinear_setup(lat, lon):
    """Lower-left indices and weights of the station in ascending coordinate vectors (lon 0..360)."""
    assert np.all(np.diff(lat) > 0) and np.all(np.diff(lon) > 0)
    j0 = int(np.searchsorted(lat, STATION["lat"]) - 1)
    x = STATION["lon"] % 360
    i0 = int(np.searchsorted(lon, x) - 1)
    return j0, i0, (STATION["lat"] - lat[j0]) / (lat[j0 + 1] - lat[j0]), (x - lon[i0]) / (lon[i0 + 1] - lon[i0])


def _rows_from_stream(obj, r0, r1, nx):
    """Stream-decompress one whole-field chunk and return rows r0..r1-1, hanging up once they are read.

    Chunks are single zstd frames (no sharding), so the only saving available is stopping early: rows
    north of the station are never downloaded.
    """
    import zstandard
    want0, want1 = r0 * nx * 4, r1 * nx * 4
    for attempt in range(4):
        try:
            req = urllib.request.Request(f"https://storage.googleapis.com/{WN3_BUCKET}/{obj}", headers=_auth())
            with urllib.request.urlopen(req, timeout=300) as resp:
                counted = _Counting(resp)
                rd = zstandard.ZstdDecompressor().stream_reader(counted, read_size=1 << 20)
                pos, buf = 0, bytearray()
                while pos < want1:
                    blk = rd.read(min(1 << 22, want1 - pos))
                    if not blk:
                        raise IOError("chunk ended early")
                    lo, hi = max(want0 - pos, 0), min(want1 - pos, len(blk))
                    if hi > lo:
                        buf += blk[lo:hi]
                    pos += len(blk)
            return np.frombuffer(bytes(buf), "<f4").reshape(r1 - r0, nx), counted.n
        except (urllib.error.URLError, TimeoutError, ConnectionError, IOError) as e:
            if getattr(e, "code", None) == 401:
                _token(force=True)
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


class _Counting:
    def __init__(self, f):
        self.f, self.n = f, 0

    def read(self, n=-1):
        b = self.f.read(n)
        self.n += len(b)
        return b


def wn3_latest():
    return _wn3_latest()[0]


def wn3(init=None, workers=6, every_h=1, leads=None, pleads=None):
    if init is None:
        init, base, meta = _wn3_latest()
    else:
        base = f"{WN3_PREFIX}/{init:%Y%m%d}_{init:%H}hr_01_preds/predictions.zarr"
        meta = json.loads(_gcs(f"{base}/zarr.json"))["consolidated_metadata"]["metadata"]
    nlead, ny, nx = meta[WN3_VAR]["shape"]
    _, py, px = meta[WN3_PVAR]["shape"]
    lead_h = _zarr_1d(f"{base}/lead_time/c/0", "<i8")
    lat = _zarr_1d(f"{base}/lat_0p05/c/0", "<f4").astype(float)
    lon = _zarr_1d(f"{base}/lon_0p05/c/0", "<f4").astype(float)
    plat = _zarr_1d(f"{base}/lat_0p1/c/0", "<f4").astype(float)
    plon = _zarr_1d(f"{base}/lon_0p1/c/0", "<f4").astype(float)
    assert len(lead_h) == nlead and len(lat) == ny and len(lon) == nx and len(plat) == py and len(plon) == px
    assert int(lead_h[0]) == 1 and np.all(np.diff(lead_h) == 1)
    # bilinear weights from the actual coordinate vectors
    grids = {WN3_VAR: (nx, *_bilinear_setup(lat, lon)), WN3_PVAR: (px, *_bilinear_setup(plat, plon))}

    def one(job):
        var, k = job
        n, j0, i0, wy, wx = grids[var]
        rows, nb = _rows_from_stream(f"{base}/{var}/c/{k}/0/0", j0, j0 + 2, n)
        q = rows[:, i0:i0 + 2].astype(float)
        assert np.all(np.isfinite(q)), (var, k, q)
        val = ((1 - wx) * (1 - wy) * q[0, 0] + wx * (1 - wy) * q[0, 1]
               + (1 - wx) * wy * q[1, 0] + wx * wy * q[1, 1])
        t = init + int(lead_h[k]) * H
        if var == WN3_PVAR:
            return var, (t - H, t, max(0.0, val) * M_TO_IN, None), nb
        f = k_to_f(val)
        return var, (t, t, f, f), nb

    if leads is None:
        # samples on UTC hours divisible by every_h, so 06Z day boundaries are always sampled
        leads = [k for k in range(nlead) if (init + int(lead_h[k]) * H).hour % every_h == 0]
    # precipitation is an hourly accumulation, so every hour is needed whatever the temperature stride
    jobs = [(WN3_VAR, k) for k in leads] + [(WN3_PVAR, k) for k in (range(nlead) if pleads is None else pleads)]
    t0 = time.time()
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(one, jobs))
    nb = {v: sum(r[2] for r in res if r[0] == v) for v in grids}
    j0, i0 = grids[WN3_VAR][1:3]
    print(f"  WN3 {init:%Y-%m-%d %HZ}: {len(jobs)} chunks, {(nb[WN3_VAR] + nb[WN3_PVAR]) / 1e9:.2f} GB "
          f"(T {nb[WN3_VAR] / 1e9:.2f}, precip {nb[WN3_PVAR] / 1e9:.2f}) in {time.time() - t0:.0f} s "
          f"(T rows {j0}-{j0 + 1} of {ny}; lat {lat[j0]:.2f}-{lat[j0 + 1]:.2f}, lon {lon[i0]:.2f}-{lon[i0 + 1]:.2f})")
    buckets = [r[1] for r in res if r[0] == WN3_VAR]
    pbuckets = sorted(r[1] for r in res if r[0] == WN3_PVAR)
    meta = {"label": "WN3", "long": "Google DeepMind WeatherNext 3 (experimental), 64-member mean",
            "grid": "0.05° (station head)",
            "fields": (f"{'hourly' if every_h == 1 else f'{every_h}-hourly'} ensemble-mean 2 m T "
                       "(station head); daily max/min taken from that series"),
            "source": "WeatherNext 3 statistics bucket (GCS)",
            "pfields": "hourly ensemble-mean total precipitation (0.1°); WN3 has no snowfall output"}
    return init, init + int(lead_h[-1]) * H, buckets, meta, pbuckets


# --------------------------------------------------------------------------------------------- EC46
# ECMWF's real-time ENS extended range reaches the free download portal only through the WMO S2S archive:
# all 101 members, daily 00Z, 0-46 days, archived at 1.5 deg, CC BY 4.0, released 48 h after dissemination.
# Requests are cropped to the four 1.5 deg points around MSN, so a run is a few MB.
EC46_DATASET = "s2s-forecasts"
EC46_AREA = [43.5, -90, 42, -88.5]  # N, W, S, E
EC46_HOURS = list(range(6, 1105, 6))
EC46_DAYS = list(range(24, 1105, 24))  # snowfall is archived as a 24-h accumulation
EC46_MEMBERS = 101  # control (number 0) + 100 perturbed
EC46_VARS = {"mx2t6": "maximum_2_m_temperature_in_the_last_6_hours",
             "mn2t6": "minimum_2_m_temperature_in_the_last_6_hours",
             "tp": "total_precipitation", "sf": "snow_fall_water_equivalent"}


def _ec46_retrieve(init, ftype, params, hours, target):
    import cdsapi
    req = {"origin": "ecmwf", "forecast_type": ftype, "level_type": "single_level",
           "variable": [EC46_VARS[p] for p in params], "year": [f"{init:%Y}"], "month": [f"{init:%m}"],
           "day": [f"{init:%d}"], "time": ["00:00"], "leadtime_hour": [str(h) for h in hours],
           "area": EC46_AREA, "data_format": "grib"}
    cdsapi.Client(quiet=True, progress=False).retrieve(EC46_DATASET, req, str(target))


def ec46_latest():
    """Newest 00Z run in the S2S archive. ECMWF's part is released 48 h after dissemination, so day D's run
    lands by about D + 2 d 11 h (2026-12-06 11Z: Dec 4 there, Dec 5 not yet). One-field probe (~30 s), newest
    plausible day first."""
    import tempfile
    now = dt.datetime.now(UTC)
    last = None
    with tempfile.TemporaryDirectory() as tmp:
        for back in range(2, 7):
            init = (now - dt.timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)
            if now < init + dt.timedelta(days=2, hours=6):
                continue
            try:
                _ec46_retrieve(init, "control_forecast", ["mx2t6"], [EC46_HOURS[-1]], f"{tmp}/probe.grib")
                return init
            except Exception as e:
                last = e
    raise RuntimeError(f"no ECMWF extended-range run found in the S2S archive ({str(last)[:120]})")


def _ec46_read(path):
    """(shortName, member, startStep, endStep, value) for every message of an area-cropped S2S file."""
    import eccodes
    out = []
    with open(path, "rb") as f:
        while True:
            g = eccodes.codes_grib_new_from_file(f)
            if g is None:
                return out
            try:
                msg, num = eccodes.codes_get_message(g), int(eccodes.codes_get(g, "number"))
            finally:
                eccodes.codes_release(g)
            v, info = grib_point(msg)
            out.append((info["shortName"], num, int(info["startStep"]), int(info["endStep"]), v))


def ec46(init=None):
    """Every member separately, like GEFS. Temperature and precipitation are 6-hourly; snowfall is a 24-h
    accumulation (00-00Z), spread over that day's four 6-h buckets in proportion to their precipitation."""
    import tempfile
    from pathlib import Path
    if init is None:
        init = ec46_latest()
    # the perturbed members' 6-hourly fields take ~10 min at the Data Store (2026-12-06: 628 s as one request,
    # 657 s split into four lead-time chunks, so it works through a user's requests in turn); build.py runs
    # this model in a thread beside the others
    jobs = [(ft, ps, hs) for ft in ("control_forecast", "perturbed_forecast")
            for ps, hs in ((["mx2t6", "mn2t6", "tp"], EC46_HOURS), (["sf"], EC46_DAYS))]
    t = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        paths = [Path(tmp) / f"{i}.grib" for i in range(len(jobs))]
        with ThreadPoolExecutor(len(jobs)) as ex:
            list(ex.map(lambda a: _ec46_retrieve(init, *a[0], a[1]), zip(jobs, paths)))
        nbytes = sum(p.stat().st_size for p in paths)
        rows = [r for p in paths for r in _ec46_read(p)]
    v = {(name, m, s1): (s0, x) for name, m, s0, s1, x in rows}
    members = sorted({m for _, m, _ in v})
    assert members == list(range(EC46_MEMBERS)), f"members {members[:3]}..{members[-3:]} ({len(members)})"
    print(f"  EC46 {init:%Y-%m-%d %HZ}: {len(members)} members, {len(rows)} fields, {nbytes / 1e6:.1f} MB "
          f"in {time.time() - t:.0f} s")
    buckets, pbuckets = {}, {}
    for m in members:
        b, tp, prev = [], [], 0.0
        for h in EC46_HOURS:
            (a0, mx), (b0, mn) = v[("mx2t6", m, h)], v[("mn2t6", m, h)]
            c0, acc = v[("tp", m, h)]
            assert a0 == b0 == h - 6 and c0 == 0, (m, h, a0, b0, c0)
            b.append((init + (h - 6) * H, init + h * H, k_to_f(mx), k_to_f(mn)))
            tp.append(max(0.0, acc - prev))  # kg m-2 (mm), accumulated from step 0
            prev = acc
        pb, sprev = [], 0.0
        for k, h in enumerate(EC46_DAYS):
            s0, acc = v[("sf", m, h)]
            assert s0 == 0, (m, h, s0)
            snow, sprev = max(0.0, acc - sprev), acc
            day = tp[4 * k:4 * k + 4]
            tot = sum(day)
            for j, p in enumerate(day):
                hh = h - 24 + 6 * (j + 1)
                share = p / tot if tot > 0 else 0.25
                pb.append((init + (hh - 6) * H, init + hh * H, p / 25.4, SLR * snow * share / 25.4))
        buckets[m], pbuckets[m] = b, pb
    meta = {"label": "ECMWF 46d", "long": f"ECMWF ENS extended range, {len(members)}-member mean (control + 100 perturbed)",
            "grid": "S2S archive 1.5° lat-lon (model Tco319, ~32 km)",
            "fields": ("6-h mx2t6/mn2t6 from each member; each member's daily max/min and degree days are worked out "
                       "first, then averaged. Released to the S2S archive about 2.5 days after the run, so "
                       "it is always the oldest run on the page"),
            "source": "WMO S2S archive via the ECMWF Data Store (CC BY 4.0)",
            "pfields": ("6-h total precipitation from each member; snowfall = the member's daily snowfall water "
                        "equivalent, spread over the day's 6-h precipitation, at 10:1, then averaged over members"),
            "members": len(members)}
    return init, init + EC46_HOURS[-1] * H, buckets, meta, pbuckets


SOURCES = {"gfs": gfs, "ifs": ifs, "wn3": wn3, "gefs": gefs, "ec46": ec46}
LATEST = {"gfs": gfs_latest, "ifs": ifs_latest, "wn3": wn3_latest, "gefs": gefs_latest, "ec46": ec46_latest}
ORDER = ["gfs", "ifs", "wn3", "gefs", "ec46"]
