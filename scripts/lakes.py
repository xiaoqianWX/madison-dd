"""Build site/lakes.json: freeze-over and thaw dates for Lakes Mendota and Monona.

usage: python3 scripts/lakes.py [--out site/lakes.json]

Source: the Wisconsin State Climatology Office's ice history tables (one row per ice spell; a winter with a
freeze, thaw and refreeze has several rows). Two small HTML pages; build.py refreshes this on every run, so a
new freeze-over date shows up as soon as SCO posts it. The page works out the FDD-at-freeze-over threshold and
everything else from these dates plus climo.json.

Output: {"lakes": [{"id", "name", "url", "winters": {"1869": {"spells": [[freeze, thaw], ...], "days": n}}}]}
with ISO dates (null where the table has none) keyed by the year the winter starts.
"""
import argparse
import datetime as dt
import html
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import UTC, get  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
URL = ("https://climatology.nelson.wisc.edu/first-order-station-climate-data/madison-climate/lake-ice/"
       "history-of-ice-freezing-and-thawing-on-lake-{}/")
LAKES = [("mendota", "Lake Mendota"), ("monona", "Lake Monona")]
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"], 1)}


def _date(cell, y1):
    m = re.match(r"([A-Z][a-z]+)\.?\s+(\d{1,2})", cell)
    if not m or m.group(1) not in MONTHS:
        return None
    mo = MONTHS[m.group(1)]
    return dt.date(y1 if mo >= 7 else y1 + 1, mo, int(m.group(2))).isoformat()


def parse(page):
    s = page[page.find("<table"):page.rfind("</table>")]
    winters = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S):
        c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip()
             for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
        if len(c) < 3:
            continue
        mw = re.match(r"(\d{4})-(\d{2})$", c[0])
        if not mw:
            continue
        y1 = int(mw.group(1))
        w = winters.setdefault(str(y1), {"spells": [], "days": None})
        spell = [_date(c[1], y1), _date(c[2], y1)]
        if spell != [None, None]:
            w["spells"].append(spell)
        if len(c) > 3 and c[3].isdigit():
            w["days"] = int(c[3])
    for w in winters.values():
        w["spells"].sort(key=lambda p: p[0] or p[1])
    return winters


def build():
    lakes = []
    for lid, name in LAKES:
        url = URL.format(lid)
        winters = parse(get(url, timeout=60).decode("utf-8", "replace"))
        n = sum(1 for w in winters.values() if w["spells"] and w["spells"][0][0])
        if n < 150:  # the table moved or changed shape: keep the previous file rather than write a stub
            raise RuntimeError(f"{name}: only {n} freeze-over dates parsed from {url}")
        lakes.append({"id": lid, "name": name, "url": url, "winters": winters})
    return {"generated": dt.datetime.now(UTC).isoformat(timespec="minutes"),
            "source": "Wisconsin State Climatology Office", "lakes": lakes}


def write(out):
    t = time.time()
    data = build()
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    tmp.replace(out)
    summary = []
    for lk in data["lakes"]:
        ys = sorted(int(y) for y in lk["winters"])
        last = lk["winters"][str(ys[-1])]["spells"]
        summary.append(f"{lk['id']} winters {ys[0]}-{ys[-1] + 1} "
                       f"(latest {ys[-1]}-{(ys[-1] + 1) % 100:02d}: {last or 'no ice yet'})")
    print(f"lakes: {'; '.join(summary)} -> {out} ({out.stat().st_size / 1e3:.0f} kB), {time.time() - t:.0f} s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "site" / "lakes.json")
    write(ap.parse_args().out)


if __name__ == "__main__":
    main()
