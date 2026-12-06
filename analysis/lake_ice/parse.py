"""Parse SCO lake-ice tables into ice spells per winter.

usage: python3 -I parse.py <dir with mendota.html, monona.html> <out.json>
Source pages: climatology.nelson.wisc.edu/.../lake-ice/history-of-ice-freezing-and-thawing-on-lake-{mendota,monona}/

Output: {lake: {winter_start_year: {"spells": [[freeze, thaw], ...], "days": SCO total or null}}}
Dates are ISO strings or null when the table has none.
"""
import datetime as dt
import html
import json
import re
import sys

M = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                 "September", "October", "November", "December"], 1)}


def date(cell, y1):
    m = re.match(r"([A-Z][a-z]+)\s+(\d{1,2})", cell)
    if not m:
        return None
    mo = M[m.group(1)]
    return dt.date(y1 if mo >= 7 else y1 + 1, mo, int(m.group(2))).isoformat()


src, dst = sys.argv[1], sys.argv[2]
out = {}
for lake in ("mendota", "monona"):
    s = open(f"{src}/{lake}.html", encoding="utf-8", errors="replace").read()
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", s[s.find("<table"):s.rfind("</table>")], re.S)
    w = {}
    for r in rows[1:]:
        c = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip()
             for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S)]
        mw = re.match(r"(\d{4})-(\d{2})$", c[0])
        if not mw:
            continue
        y1 = int(mw.group(1))
        e = w.setdefault(y1, {"spells": [], "days": None})
        e["spells"].append([date(c[1], y1), date(c[2], y1)])
        if len(c) > 3 and c[3].isdigit():
            e["days"] = int(c[3])
    for e in w.values():
        e["spells"].sort(key=lambda p: p[0] or p[1] or "")
    out[lake] = w
    print(lake, len(w), "winters;", sum(len(e["spells"]) > 1 for e in w.values()), "with several spells")
json.dump(out, open(dst, "w"))
