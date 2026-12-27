"""Observed daily data and normals for Madison.

- ACIS (RCC-ACIS StnData, threaded record MSNthr, the series the State Climatology Office plots):
  daily max/min, precipitation and snowfall, and NCEI 1991-2020 daily HDD/CDD/precip/snowfall normals.
  Trace amounts count as zero, as in NWS totals.
- FDD normal: NCEI has no base-32 normal, so it is the 1991-2020 mean of daily FDD at MSN, smoothed with a
  31-day circular running mean.
- ACIS lags a day or so; recent days (or single elements) missing there come from the NWS CLI report
  (CLIMSN, via IEM), or, when IEM is down, from the last build's observed values.
- Hourly ASOS obs (IEM) fill the head of the current day when a model run starts after 06Z: temperature
  extremes, and precipitation from the routine hourly reports (counted as snow at 10:1 when the report has
  snow or ice pellets falling). When IEM is down the same reports come from aviationweather.gov.
"""
import csv
import datetime as dt
import io
import json
import re

import numpy as np

from common import STATION, UTC, climate_day, degree_days, get, post_json

ACIS = "https://data.rcc-acis.org/StnData"
AWC = "https://aviationweather.gov/api/data/metar"
IEM_DOWN = []  # the first failed IEM request's error; later IEM calls in the same build skip straight past it


def iem_get(url):
    """IEM is a fill-in source: one short retry, then None for the rest of the build instead of an exception."""
    if IEM_DOWN:
        return None
    try:
        return get(url, tries=2, timeout=40)
    except Exception as e:
        IEM_DOWN.append(f"{type(e).__name__}: {e}"[:150])
        print(f"IEM unreachable ({IEM_DOWN[0]}); going on without it")
        return None


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def amount(x):
    """ACIS/IEM precip or snowfall: "T" (or IEM's 0.0001) -> 0, "M"/blank -> None, flag suffixes dropped."""
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return 0.0 if x < 0.001 else float(x)
    x = str(x).strip()
    if x == "T":
        return 0.0
    v = _num(x.rstrip("ASTFH"))
    return None if v is None else (0.0 if v < 0.001 else v)


def acis_daily(sdate, edate):
    r = post_json(ACIS, {"sid": STATION["acis"], "sdate": sdate.isoformat(), "edate": edate.isoformat(),
                         "elems": [{"name": "maxt"}, {"name": "mint"}, {"name": "pcpn"}, {"name": "snow"}]})
    out = {}
    for d, hi, lo, p, sn in r["data"]:
        hi, lo = _num(hi), _num(lo)
        if hi is not None and lo is not None:
            out[dt.date.fromisoformat(d)] = {"tmax": hi, "tmin": lo, "pcpn": amount(p), "snow": amount(sn),
                                             "src": "ACIS"}
    return out


def cli_daily(year):
    """Official NWS daily climate report values (KMSN), parsed by IEM."""
    b = iem_get(f"https://mesonet.agron.iastate.edu/json/cli.py?station=K{STATION['id']}&year={year}")
    if b is None:
        return {}
    r = json.loads(b)
    out = {}
    for row in r["results"]:
        hi, lo = _num(row.get("high")), _num(row.get("low"))
        if hi is not None and lo is not None:
            out[dt.date.fromisoformat(row["valid"])] = {"tmax": hi, "tmin": lo, "pcpn": amount(row.get("precip")),
                                                        "snow": amount(row.get("snow")), "src": "NWS CLI"}
    return out


def observed(sdate, today, fallback=None):
    """Completed observed days sdate..today-1: ACIS first, NWS CLI for the days (or the precip/snowfall
    values) ACIS doesn't have yet, then `fallback` ({date: row}, the last build's obs) for any still missing."""
    obs = acis_daily(sdate, today - dt.timedelta(days=1))
    days = [sdate + dt.timedelta(days=i) for i in range((today - sdate).days)]
    missing = [d for d in days if d not in obs or obs[d]["pcpn"] is None or obs[d]["snow"] is None]
    if missing:
        cli = {}
        for y in sorted({d.year for d in missing}):
            cli.update(cli_daily(y))
        for d in missing:
            if d not in cli:
                continue
            if d not in obs:
                obs[d] = cli[d]
            else:
                for k in ("pcpn", "snow"):
                    if obs[d][k] is None:
                        obs[d][k] = cli[d][k]
    for d, f in (fallback or {}).items():
        if d not in obs:
            obs[d] = {k: f.get(k) for k in ("tmax", "tmin", "pcpn", "snow", "src")}
        else:
            for k in ("pcpn", "snow"):
                if obs[d][k] is None and f.get(k) is not None:
                    obs[d][k] = f[k]
    rows = []
    for d in sorted(obs):
        o = obs[d]
        rows.append({"date": d.isoformat(), "tmax": o["tmax"], "tmin": o["tmin"], "pcpn": o["pcpn"],
                     "snow": o["snow"], "src": o["src"], **degree_days(o["tmax"], o["tmin"])})
    # stop at the first gap so the observed accumulation never silently skips a day
    out, expect = [], sdate
    for r in rows:
        if dt.date.fromisoformat(r["date"]) != expect:
            break
        out.append(r)
        expect += dt.timedelta(days=1)
    return out


def normals(sdate, edate):
    """Daily normals sdate..edate: NCEI HDD/CDD (base 65), precipitation and snowfall, and the computed FDD
    climatology."""
    r = post_json(ACIS, {"sid": STATION["acis"], "sdate": sdate.isoformat(), "edate": edate.isoformat(),
                         "elems": [{"name": "hdd", "normal": "1"}, {"name": "cdd", "normal": "1"},
                                   {"name": "maxt", "normal": "1"}, {"name": "mint", "normal": "1"},
                                   {"name": "pcpn", "normal": "1"}, {"name": "snow", "normal": "1"}]})
    fdd = fdd_climatology()
    out = []
    for d, h, c, hi, lo, p, sn in r["data"]:
        day = dt.date.fromisoformat(d)
        out.append({"date": d, "hdd": _num(h), "cdd": _num(c), "fdd": round(float(fdd[_doy_key(day)]), 2),
                    "tmax": _num(hi), "tmin": _num(lo), "pcpn": _num(p), "snow": _num(sn)})
    return out


def _doy_key(d):
    """Index 0..365 on a leap-year calendar so Feb 29 has its own slot."""
    return (dt.date(2000, d.month, d.day) - dt.date(2000, 1, 1)).days


def fdd_climatology():
    r = post_json(ACIS, {"sid": STATION["acis"], "sdate": "1991-01-01", "edate": "2020-12-31",
                         "elems": [{"name": "maxt"}, {"name": "mint"}]})
    tot, n = np.zeros(366), np.zeros(366)
    for d, hi, lo in r["data"]:
        hi, lo = _num(hi), _num(lo)
        if hi is None or lo is None:
            continue
        k = _doy_key(dt.date.fromisoformat(d))
        tot[k] += degree_days(hi, lo)["fdd"]
        n[k] += 1
    raw = tot / np.maximum(n, 1)
    # Feb 29 has ~1/4 the samples; replace it by its neighbours before smoothing
    raw[59] = (raw[58] + raw[60]) / 2
    w = 31
    pad = np.concatenate([raw[-w:], raw, raw[:w]])
    sm = np.convolve(pad, np.ones(w) / w, mode="same")[w:-w]
    return sm


def metar_rows(iem_url, t0, routine_only):
    """KMSN reports from t0 on as IEM CSV rows (valid, tmpf, p01i, wxcodes as strings): from IEM, or when IEM is
    down rebuilt from aviationweather.gov's METAR feed (the last ~15 days), with temperature from the 0.1 °C
    T-group and precipitation from the P-group (no P-group in a routine report = none fell; P0000 = trace)."""
    b = iem_get(iem_url)
    if b is not None:
        return list(csv.DictReader(io.StringIO(b.decode())))
    hours = int((dt.datetime.now(UTC) - t0).total_seconds() // 3600) + 2
    rows = []
    for m in json.loads(get(f"{AWC}?ids=K{STATION['id']}&format=json&hours={hours}")):
        raw = m.get("rawOb") or ""
        if routine_only and m.get("metarType") != "METAR":
            continue
        tg = re.search(r" T([01])(\d{3})([01])(\d{3})\b", raw)
        c = (-1 if tg.group(1) == "1" else 1) * int(tg.group(2)) / 10 if tg else m.get("temp")
        pg = re.search(r" P(\d{4}|////)\b", raw)
        if " PNO" in raw or (pg and pg.group(1) == "////"):
            p = "M"
        elif pg:
            p = "T" if pg.group(1) == "0000" else f"{int(pg.group(1)) / 100:.2f}"
        else:
            p = "0.00"
        rows.append({"valid": dt.datetime.fromtimestamp(m["obsTime"], UTC).strftime("%Y-%m-%d %H:%M"),
                     "tmpf": "M" if c is None else f"{c * 9 / 5 + 32:.1f}", "p01i": p,
                     "wxcodes": m.get("wxString") or ""})
    return rows


def hourly_obs(t0, t1):
    """(max, min) °F of ASOS temperatures in [t0, t1] (routine + special METARs), or None if too sparse."""
    url = ("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?"
           f"station={STATION['id']}&data=tmpf&year1={t0.year}&month1={t0.month}&day1={t0.day}"
           f"&hour1={t0.hour}&minute1=0&year2={t1.year}&month2={t1.month}&day2={t1.day}&hour2={t1.hour}"
           f"&minute2=1&tz=Etc/UTC&format=onlycomma&latlon=no&missing=M&trace=T"
           f"&report_type=3&report_type=4")
    temps, times = [], []
    for row in metar_rows(url, t0, routine_only=False):
        v = _num(row["tmpf"])
        if v is None:
            continue
        t = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        if t0 - dt.timedelta(minutes=10) <= t <= t1 + dt.timedelta(minutes=10):
            temps.append(v)
            times.append(t)
    hours = (t1 - t0).total_seconds() / 3600
    if not temps or len(temps) < 0.7 * hours:
        return None
    return max(temps), min(temps)


_FROZEN = re.compile(r"^[+-]?(VC)?(SH|TS|FZ)?([A-Z]{2})*(SN|SG|PL|GS)")


def hourly_precip(t0, t1):
    """(precip, snowfall) inches in [t0, t1) from routine hourly METARs (each P-group covers the hour ending
    at its :53 report), or None if more than one report is missing. Hours whose report has snow, snow
    grains or ice pellets falling count as snowfall at 10:1; blowing/drifting snow alone does not."""
    url = ("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?"
           f"station={STATION['id']}&data=p01i&data=wxcodes&year1={t0.year}&month1={t0.month}&day1={t0.day}"
           f"&hour1={t0.hour}&minute1=0&year2={t1.year}&month2={t1.month}&day2={t1.day}&hour2={t1.hour}"
           f"&minute2=0&tz=Etc/UTC&format=onlycomma&latlon=no&missing=M&trace=T&report_type=3")
    p = sn = 0.0
    n = 0
    for row in metar_rows(url, t0, routine_only=True):
        t = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        if not t0 <= t < t1:
            continue
        v = amount(row["p01i"])
        if v is None:
            continue
        n += 1
        p += v
        wx = [w for w in (row.get("wxcodes") or "").split() if not w.lstrip("+-").startswith(("BL", "DR"))]
        if v and any(_FROZEN.match(w) for w in wx):
            sn += 10 * v
    hours = round((t1 - t0).total_seconds() / 3600)
    if n < hours - 1:
        return None
    return round(p, 2), round(sn, 1)


if __name__ == "__main__":
    today = climate_day(dt.datetime.now(UTC))
    o = observed(dt.date(2026, 11, 1), today)
    print(o[-3:])
    print(normals(dt.date(2026, 11, 17), dt.date(2026, 11, 19)))
    t = dt.datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    print(hourly_obs(t - dt.timedelta(hours=3), t))
