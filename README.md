# Madison degree-day & precipitation outlook

A small static page that shows heating, cooling and freezing degree days (HDD/CDD/FDD), precipitation and
snowfall for Madison (Dane County Regional Airport, MSN). It takes the observed season-to-date totals and
continues them with the latest model runs, in the style of the State Climatology Office's
[Madison climate page](https://climatology.nelson.wisc.edu/first-order-station-climate-data/madison-climate/).

```
scripts/build.py    entry point: obs + normals + models -> site/data.json (and climo.json when stale)
scripts/history.py  whole period of record (1869-) daily HDD/CDD/FDD, precip, snowfall -> site/climo.json
scripts/lakes.py    Lake Mendota / Monona freeze-over and thaw dates (State Climatology Office) -> site/lakes.json
scripts/obs.py      ACIS (MSNthr) daily data and NCEI normals, NWS CLI gap fill, ASOS hourly (IEM)
scripts/models.py   GFS, ECMWF IFS, WN3, GEFS, ECMWF 46d point series (byte-range GRIB / Zarr chunk / cropped S2S file -> one bilinear value)
scripts/common.py   HTTP, GRIB point extraction, climate-day aggregation, NWS degree-day rounding
site/               index.html + app.js + style.css + data.json + climo.json + lakes.json (no external dependencies)
analysis/lake_ice/  one-off scripts behind the lake-ice thresholds (freeze date and ice duration vs FDD/HDD)
analysis/ec46/      1.5° vs 0.1° grid test at MSN (what the S2S archive's grid costs in degree days)
```

After editing `app.js` or `style.css`, bump the `?v=` query on their tags in `index.html`, or browsers keep
running the cached copy.

## Update and view

```bash
python3 scripts/build.py                       # all models (WN3 needs `gcloud auth login`, ECMWF 46d a key in ~/.cdsapirc)
python3 scripts/build.py --models gfs,ifs      # skip WN3 and GEFS (models left out keep their last run)
python3 scripts/build.py --models gefs         # refresh only GEFS (a 00Z run is complete ~03-04Z the next day)
python3 scripts/build.py --models ec46         # refresh only the ECMWF 46-day ensemble (day D's run is out by ~D+2 d 11 h)
python3 scripts/build.py --wn3-every 3         # WN3 3-hourly temperature (precip stays hourly)
python3 -m http.server 4174 --directory site   # then open http://localhost:4174
```

A build takes about 2 minutes for GFS + IFS, plus about 7–10 minutes for WN3 (hourly temperature is 20.3 GB and
hourly precipitation another ~6.4 GB, ~45–57 MB/s), plus about 3 minutes for GEFS (4.0 GB, ~23 MB/s; it is request-bound, 32 threads). Nothing is written to disk except `site/data.json` (and
`site/climo.json` and `site/lakes.json`), because every GRIB message or chunk is streamed, reduced to the station value and dropped.
Per run, GFS reads 192 sflux messages plus 64 CSNOW messages from pgrb2, IFS reads 336 messages, and GEFS reads
17,360 (31 members × 140 six-hour steps × 4 fields, two byte ranges per file). Decoding is cheap because
`grib_point` works out each grid's interpolation weights once; rebuilding the coordinate vectors per message
cost ~55 ms, ten times the decode itself. If a model
fails, the previous good run is kept, marked stale, and its already-observed days are dropped. A run is used
only once every file it needs is posted: GFS and WN3 files can land out of order. Every GRIB message is checked
to be whole before decoding (starts with `GRIB`, ends with `7777`, and its length matches its header), and an IFS
message must be the field its index names. Otherwise the step falls back to the next mirror: on 2026-12-01 a
mirror's index and file disagreed, and a cut-off `sf` message decoded to 8.5 billion inches of snow.

## Definitions

- **Climate day**: local standard time midnight to midnight, i.e. 06–06 UTC all year (CST = UTC−6).
- **Degree days** (NWS rules): whole-degree max and min, mean rounded half up; HDD = 65 − mean,
  CDD = mean − 65, FDD = 32 − mean, each floored at 0. Observed values reproduce ACIS's HDD exactly.
- **Precipitation and snowfall**: daily totals in inches (precipitation as liquid equivalent); trace counts as 0.
- **Seasons** (as on the SCO page): HDD and snowfall Jul 1 – Jun 30, CDD and precipitation Jan 1 – Dec 31,
  FDD Oct 1 – Apr 30.
- **Normals**: NCEI 1991–2020 daily HDD/CDD, precipitation and snowfall (via ACIS). There is no NCEI base-32
  normal, so the FDD normal is the 1991–2020 mean of daily FDD at MSN, smoothed with a 31-day circular running mean.
- **Observed**: ACIS `MSNthr`; days or values not yet in ACIS (it lags about a day, snowfall sometimes longer)
  come from the NWS CLI report via IEM. IEM is only a fill-in source, so when it is down (it was unreachable on
  2026-12-06) the build gives it one short retry and then skips it: missing values come from the last build's
  `data.json`, and the hourly ASOS reports for a run's first day come from aviationweather.gov's METAR feed
  (0.1 °C T-group temperatures, P-group precipitation, present-weather codes).
- **History** (`climo.json`): every day of the ACIS threaded record from 1869-01-01 (downtown/UW sites,
  the airport since 1939), same rounding. 17 missing temperatures, all in gaps of 6 days or less, are linearly
  interpolated. Precipitation (from 1869) and snowfall (from 1884) are not interpolated: a missing snowfall is
  set to 0 when it could not have snowed measurably (May–Sep, no precipitation that day, or a low of 35 °F or
  more; 40 days), and the rest (20 precipitation days, 10 snowfall days) stay null, which drops their seasons
  from that element's statistics. The page computes everything else client-side, re-dating each past season onto the current one
  (a Feb 29 folds into Feb 28 in non-leap seasons):
  - accumulation p10/p50/p90 per day over complete seasons, either all of them (157 per metric) or 1991–2020
    (the "Percentiles" toggle), plus record high/low envelopes over all seasons;
  - daily p10–p90 pooled over ±7 days and exact-date daily records (records are not drawn for precipitation
    and snowfall, where they would flatten the chart);
  - ranks ("3rd lowest of 158") of season-to-date, each forecast window and the projected season total among the
    same dates in every year, counting the current season as the 158th.

  Site moves, urban growth and changes in snow-measuring practice are not adjusted for.
- **Partial first day**: when a run starts after 06Z (e.g. 12Z), the hours from 06Z to the init time use
  observed ASOS temperatures and hourly precipitation (routine METAR P-groups; hours reporting SN/SG/PL count as
  snowfall at 10:1), and the day is flagged † in the table.
- **Model snowfall**: liquid equivalent × 10 (10:1). GFS has no snowfall field in `sfluxgrb`, so its snowfall is
  the 6-h precipitation × the 6-h mean categorical-snow fraction (CSNOW) from the 0.25° `pgrb2`; each GEFS member
  likewise uses its own APCP × CSNOW; IFS uses its snowfall water equivalent `sf`; WN3 has no snowfall output and
  is left out of the snowfall view.

## Lake ice

From October through April the toolbar offers a "Lake ice" toggle (off by default, remembered in the browser's
localStorage). Turned on, it adds a card that shows, for Lakes Mendota and Monona, how far the season's FDD
(since Oct 1, at MSN) has come toward the amount at which each lake usually freezes over: the median, over winters
1869–70 to 2025–26, of FDD from Oct 1 through the day before the lake's first freeze-over (about 221 for Mendota
and 172 for Monona; the middle half of winters 187–260 and 141–212). The gauge marks where each shown run's FDD
ends and, for GEFS, the members' 10th–90th percentile; the text says when each run reaches the threshold or
how far it gets, and how many GEFS members reach it. With the toggle on, the FDD chart also draws both thresholds
in its Total view.

Dating each past freeze-over to the day after the running FDD first reached the threshold lands within a week in
about 80% of winters, missing by 4.5 days (Mendota) and 4.8 days (Monona) on average, against 9–10 days from the
median date alone. HDD works less well (6.7–7 days): it also counts the cool-but-above-freezing fall days that only
bring the lake down toward 4 °C. The misses come mostly from wind (Mendota needs a calm night) and snow on new ice.
Ice *duration* is only loosely tied to season FDD (r ≈ 0.73, about 3.6 days per 100 FDD); break-up depends on
March–April warmth, which FDD cannot see. The analysis scripts are in `analysis/lake_ice/`.

Freeze-over and thaw dates come from the Wisconsin State Climatology Office's ice history pages (one row per ice
spell). `build.py` refetches them on every run (two small pages), so a freeze-over shows on the card as soon as SCO
posts it; if the fetch fails the previous `lakes.json` is kept.

## Models

| Model | Field | Grid | Source |
|---|---|---|---|
| GFS | 6-h TMAX/TMIN 2 m and 6-h mean PRATE, 0–384 h (`sfluxgrbf`); CSNOW 6-h mean (`pgrb2.0p25`) | native T1534 Gaussian ~13 km (CSNOW 0.25°) | NOAA Open Data, AWS |
| ECMWF IFS HRES | `mx2t3/mn2t3` to 144 h, `mx2t6/mn2t6` to 360 h; `tp`, `sf` accumulated; 00/12Z | 0.1° | ECMWF Open Data, Google mirror → portal → AWS |
| GEFS v12 | all 31 members (control + 30): 6-h TMAX/TMIN 2 m, APCP, CSNOW, 6–840 h, 00Z only (06/12/18Z stop at 384 h) | 0.25° (`pgrb2sp25`) to 240 h, then 0.5° (`pgrb2ap5`); model C384 ~25 km | NOAA Open Data, AWS (`noaa-gefs-pds`) |
| ECMWF 46d (ENS extended) | all 101 members (control + 100): 6-h `mx2t6`/`mn2t6` and `tp`, 24-h `sf`, 6–1104 h, 00Z daily | S2S archive 1.5° (four points around MSN); model Tco319 ~32 km | WMO S2S archive via the ECMWF Data Store (`s2s-forecasts`, CC BY 4.0; free account, S2S licence accepted, key in `~/.cdsapirc`) |
| WN3 | 64-member mean `station_head_temperature_2m_mean` (0.05°) and `total_precipitation_1hr_mean` (0.1°), hourly 1–360 h, 00/06/12/18Z (other hourly runs stop at 48 h) | 0.05° / 0.1° | `gs://weathernext3_statistics_spatial` (free bucket, needs gcloud auth) |

WN3 chunks are whole-globe zstd frames (one per lead hour, 78 MB), so there is no byte-range shortcut. The reader
stream-decompresses each chunk and hangs up once it has passed Madison's two grid rows (lat is stored
south→north), which takes about 57 MB per lead hour for temperature and 17.5 MB for precipitation (23.9 MB
chunks, barely compressed). WN3 also has `experimental_tp_1hr` and `imerg_tp_1hr` precipitation heads; the page
uses the standard `total_precipitation_1hr`.

Hourly vs 3-hourly WN3 (00Z 2026-11-18, 14 days): 3-hourly sampling misses the top of the afternoon peak, so
daily highs come out ~0.4 °F lower and HDD +4 (341 → 345, about 1%); lows are unchanged within 0.3 °F.

GEFS is pulled member by member: each member's climate days (max/min, NWS-rounded degree days, precipitation,
and snowfall = 6-h APCP × that member's 6-h mean CSNOW at 10:1) are worked out on their own and then averaged, so
the GEFS line is a true mean of member degree days and snowfall, not degree days of a mean temperature. The
members' daily values are kept in `data.json` (`mem`), and the page shows their 10th–90th percentile on the
accumulation chart and in the totals table, with a count of members that would set a record. The 35-day run adds
a "Weeks 3–4" column and a second season total at the run's last day. The toolbar's "Extended range" control
covers both ensembles (GEFS and ECMWF 46d): Full shows each whole run, 16 days cuts both at the page's first 16
forecast days (where GFS ends, so the older ECMWF 46d run still fills the 1–14 day columns), and Off hides them.
The choice is kept in the browser's localStorage (`madison-dd:ext`). A 00Z run's 0–384 h files are up ~6.5 h after
init, but its 390–840 h range follows only ~25–28 h after init (01–04Z the next day), so the page's GEFS is
usually a day older than GFS and IFS; discovery lists the bucket and requires every member's inventory for every step.

ECMWF's 46-day ensemble is not on its free open-data portal (that carries only the 15-day products). Its
real-time run reaches the free S2S archive 48 hours after dissemination, so day D's 00Z run is out by about
D + 2 d 7.5 h (the Dec 6 run was there at 07:30Z Dec 8; the build starts checking 2 d 6 h after init) and is always
the oldest run on the page; its first two or three days are already observed and
dropped. Requests are cropped to the four 1.5° points around MSN: a run is 60,398 fields, 12.9 MB in four requests,
but the perturbed members' 6-hourly request takes about 10 minutes at the Data Store (it works through one
user's requests in turn, so splitting it does not help). `build.py` therefore runs this model in a thread beside
the others; a check for a newer run costs about 30 s, and an unchanged run is reused. Snowfall is archived only as a 24-h (00–00Z) accumulation, so each
member's daily snowfall is spread over that day's four 6-h buckets in proportion to its precipitation. The
1.5° grid costs little at MSN: on six IFS HRES runs (00Z Dec 1–6, 2026), bilinear from only the four 1.5°
points instead of the 0.1° grid gave daily highs within 0.5 °F on average (bias +0.05 °F), lows 0.8 °F colder,
and +0.45 HDD a day (+3 to +9 per 14 days); see `analysis/ec46/resolution.py`. With the extended-range
control on Full, the totals table can add a "Weeks 5–6" column.

Each field is bilinearly interpolated to 43.141°N, 89.345°W, with no bias correction or elevation
adjustment. The page uses WN3's ensemble-mean hourly temperature and precipitation. Its daily max/min, and so its
degree days, come from that smoothed series, which damps the diurnal range relative to a single member; its
mean precipitation spreads light amounts over more days than any member would.
