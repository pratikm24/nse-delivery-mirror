#!/usr/bin/env python3
"""Pre-step of the weekly F&O RS job: compare the saved stock list (fno-rs/universe.json) with Research 360's
current F&O list and bring the saved list up to date.

Source (same site the list was taken from): Research 360's own data call used by its F&O sector-analysis page,
  https://www.research360.in/api/fno/future-listing?expiry=<YYYY-MM-DD>   (one call, public, ~0.2 s)
It needs a valid futures expiry date; a wrong date returns an empty list, so the script tries Tuesdays first
(the monthly expiry day on the page today), then every other day, over the next 60 days, and takes the first
date that returns a full list. Index futures (no sector) are ignored.

What it does
  * added / removed stocks, and stocks whose sector changed, are applied to universe.json
  * every change is appended to fno-rs/universe_changes.json (date, added, removed, moved)
  * if a stock was ADDED, closes.json is deleted so the weekly job rebuilds the price history for the new
    universe (otherwise the new stock would have no past prices and stay unranked for months)
  * fno-rs/universe_check.txt says what happened this run: "ok", "changed: ..." or "FAILED: reason"
Safety: if the call fails, returns a list that is not plausibly the F&O universe (fewer than 150 or more than
300 stocks, or more than 25 changes at once), nothing is changed and the status says FAILED. The weekly
RS job then simply runs on the saved list. The RS calculation itself (scripts/fno_rs.py) is not touched.
"""
import json, pathlib, sys, time, urllib.request
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
DIR = pathlib.Path("fno-rs")
API = "https://www.research360.in/api/fno/future-listing?expiry="
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"),
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.research360.in/future-and-options/sector-analysis",
}
MIN_STOCKS, MAX_STOCKS, MAX_CHANGES = 150, 300, 25


def get_listing(expiry):
    req = urllib.request.Request(API + expiry, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        j = json.loads(r.read().decode("utf-8", "replace"))
    return j["result"]["body"]["futureListingData"]


def fetch_live(today):
    days = [today + timedelta(days=i) for i in range(0, 61)]
    ordered = [d for d in days if d.weekday() == 1] + [d for d in days if d.weekday() != 1]
    last = ""
    for d in ordered:
        for attempt in range(2):
            try:
                rows = get_listing(d.isoformat())
                break
            except Exception as e:  # noqa: BLE001
                last = type(e).__name__ + ": " + str(e)
                rows = None
                time.sleep(2)
        if rows is None:
            # a network error on one date: keep trying other dates, but stop early if everything fails
            if "HTTP Error 403" in last or "HTTP Error 429" in last:
                raise RuntimeError("blocked by Research 360 (" + last + ")")
            continue
        live = {x["NSEcode"].strip(): x["sectorName"].strip() for x in rows
                if x.get("NSEcode") and x.get("sectorName")}
        if len(live) >= 100:
            return live, d.isoformat()
    raise RuntimeError("no expiry date returned a stock list" + (" (last error: " + last + ")" if last else ""))


def write_status(text):
    (DIR / "universe_check.txt").write_text(text + "\n")
    print(text)


def main():
    today = datetime.now(IST).date()
    uni = json.loads((DIR / "universe.json").read_text())
    saved = {s: sec for sec, lst in uni["sectors"].items() for s in lst}
    try:
        live, expiry = fetch_live(today)
    except Exception as e:  # noqa: BLE001
        write_status(f"{today.isoformat()} FAILED: could not read Research 360's list ({e}); saved list used")
        return
    if not (MIN_STOCKS <= len(live) <= MAX_STOCKS):
        write_status(f"{today.isoformat()} FAILED: Research 360 returned {len(live)} stocks, outside "
                     f"{MIN_STOCKS}-{MAX_STOCKS}; saved list used")
        return
    added = sorted(set(live) - set(saved))
    removed = sorted(set(saved) - set(live))
    moved = sorted(s for s in set(saved) & set(live) if saved[s] != live[s])
    if not (added or removed or moved):
        write_status(f"{today.isoformat()} ok: no change ({len(live)} stocks, expiry {expiry})")
        return
    if len(added) + len(removed) + len(moved) > MAX_CHANGES:
        write_status(f"{today.isoformat()} FAILED: {len(added)} added / {len(removed)} removed / {len(moved)} "
                     f"sector moves is too many at once to trust; saved list used")
        return

    sectors = {sec: [s for s in lst if s not in removed and s not in moved] for sec, lst in uni["sectors"].items()}
    for s in added + moved:
        sectors.setdefault(live[s], []).append(s)
    sectors = {k: v for k, v in sectors.items() if v}
    uni["sectors"] = sectors
    uni["as_of"] = today.isoformat()
    uni["source"] = "https://www.research360.in/future-and-options/sector-analysis (data call: api/fno/future-listing)"
    (DIR / "universe.json").write_text(json.dumps(uni, indent=1))

    log_path = DIR / "universe_changes.json"
    log = json.loads(log_path.read_text()) if log_path.exists() else []
    log.append({"date": today.isoformat(), "added": {s: live[s] for s in added}, "removed": {s: saved[s] for s in removed},
                "sector_moved": {s: f"{saved[s]} -> {live[s]}" for s in moved}})
    log_path.write_text(json.dumps(log, indent=1))

    if added and (DIR / "closes.json").exists():
        (DIR / "closes.json").unlink()      # rebuilt by fno_rs.py with the new stocks included

    parts = [f"+{s} ({live[s]})" for s in added] + [f"-{s}" for s in removed] + [f"~{s} ({saved[s]} -> {live[s]})" for s in moved]
    write_status(f"{today.isoformat()} changed: " + ", ".join(parts))


if __name__ == "__main__":
    main()
