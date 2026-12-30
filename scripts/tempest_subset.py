#!/usr/bin/env python3
"""TempEst-NEXT (mines-ciroh/NEXTdash, CC BY 4.0; dashboard https://dash.rivertempest.org/) -> tempest-latest.json
for the Tailout app.
Reads the run date from today.js (var today = "Sun Dec 13 2026";) and the per-HUC-12 table from table.html
(whole-degree deg F, 7 forecast days), keeps only the HUC-12s listed in hucs.json (the HUC-12s that Tailout waters
sit in, from the app's bundled NHDPlus backbone), converts deg F to deg C and writes
{run, src, h: {huc12: [[date, deg C], ...]}} -- the same schema the app has always read.
Keyless; no secrets; Python stdlib only. If the source is unreachable, malformed or empty, or older than the run
already published, the previous tempest-latest.json is left in place (exit 0, warning). A newest run more than
8 days old is still published, with a warning."""
import datetime as dt, json, os, re, sys, urllib.request
from html.parser import HTMLParser
BASE = "https://raw.githubusercontent.com/mines-ciroh/NEXTdash/main/"
UA = {"User-Agent": "DriftPin-data-action/1.0 (+https://github.com/charliebryan-dot/tailout-data)"}
STALE_DAYS = 8

def get(u, t=180):
    return urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t).read()

class TableParser(HTMLParser):
    """Collects the header rows of <thead> and every <tbody> row as (row id, [td texts])."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.head_rows, self.rows = [], []
        self.section = None; self.row = None; self.cell = None; self.rid = None
    def handle_starttag(self, tag, attrs):
        if tag in ("thead", "tbody"): self.section = tag
        elif tag == "tr": self.row = []; self.rid = dict(attrs).get("id")
        elif tag in ("th", "td") and self.row is not None: self.cell = [tag, ""]
    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append((self.cell[0], " ".join(self.cell[1].split())))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.section == "thead": self.head_rows.append(self.row)
            elif self.section == "tbody": self.rows.append((self.rid, self.row))
            self.row = None; self.rid = None
        elif tag in ("thead", "tbody"): self.section = None
    def handle_data(self, data):
        if self.cell is not None: self.cell[1] += data

def parse_run(today_js):
    m = re.search(r'var\s+today\s*=\s*"([^"]+)"', today_js)
    if not m: raise ValueError("run date not found in today.js")
    return dt.datetime.strptime(m.group(1).strip(), "%a %b %d %Y").date()

def parse_table(html, run):
    p = TableParser(); p.feed(html); p.close()
    # Header: the row holding "date" followed by the forecast dates; the first 7 are the predicted temperatures.
    hdr = None
    for r in p.head_rows:
        txt = [c[1] for c in r]
        if "date" in txt: hdr = txt[txt.index("date") + 1:]; break
    if hdr is None: raise ValueError("date header row not found")
    dates = hdr[:7]
    want = [(run + dt.timedelta(days=i)).isoformat() for i in range(7)]
    if dates != want: raise ValueError("forecast dates %s do not match run %s (+0..6 days)" % (dates, run))
    groups = " ".join(c[1] for r in p.head_rows for c in r)
    if "Predicted Stream/River Water Temperature (deg F)" not in groups:
        raise ValueError("predicted-temperature header (deg F) not found")
    if not any("Site ID (HUC-12)" in c[1] for r in p.head_rows for c in r):
        raise ValueError("HUC-12 site column header not found")
    out = {}
    for rid, cells in p.rows:
        ths = [c[1] for c in cells if c[0] == "th"]
        tds = [c[1] for c in cells if c[0] == "td"]
        huc = (rid or (ths[0] if ths else "")).strip()
        if not re.fullmatch(r"\d{12}", huc): continue
        if ths and ths[0] != huc: continue
        if len(tds) < 7: continue
        vals = []
        for d, t in zip(dates, tds[:7]):
            try: f = float(t)
            except ValueError: vals = None; break
            if not -40.0 <= f <= 120.0: vals = None; break
            vals.append([d, round((f - 32.0) * 5.0 / 9.0, 2)])
        if vals: out[huc] = vals
    if not out: raise ValueError("no HUC-12 rows parsed")
    return out

def main(out):
    want = set(json.load(open("hucs.json")))
    prev = None
    if os.path.exists(out):
        try: prev = json.load(open(out))
        except Exception: prev = None
    try:
        run = parse_run(get(BASE + "today.js").decode("utf-8"))
        table = parse_table(get(BASE + "table.html", t=600).decode("utf-8"), run)
    except Exception as e:
        print("::warning::TempEst-NEXT (NEXTdash) unreachable or malformed (%s); keeping the previous tempest-latest.json" % e)
        return 0
    h = {k: v for k, v in table.items() if k in want}
    if not h:
        print("::warning::no Tailout HUC-12s in NEXTdash table for %s; keeping the previous tempest-latest.json" % run)
        return 0
    run_s = run.isoformat()
    if prev and isinstance(prev.get("run"), str) and prev["run"] > run_s:
        print("::warning::NEXTdash run %s is older than published run %s; keeping the previous tempest-latest.json" % (run_s, prev["run"]))
        return 0
    age = (dt.datetime.now(dt.timezone.utc).date() - run).days
    if age > STALE_DAYS:
        print("::warning::newest TempEst-NEXT (NEXTdash) run %s is %d days old (> %d)" % (run_s, age, STALE_DAYS))
    tmp = out + ".tmp"
    with open(tmp, "w") as f: json.dump({"run": run_s, "src": "mines-ciroh/NEXTdash/table.html", "h": h}, f, separators=(",", ":"))
    os.replace(tmp, out)
    print("tempest", run_s, "hucs", len(h), "of", len(want), "(NEXTdash rows", len(table), ")")
    return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "tempest-latest.json"))
