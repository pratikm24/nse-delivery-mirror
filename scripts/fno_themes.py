#!/usr/bin/env python3
"""Daily "Strong themes" scan of the F&O sectors (fno-rs/universe.json, Research 360 sectors).

Separate from the weekly 3M RS job: it does not change fno_rs.py, closes.json, rs.json or rs_pine.txt.
Price history (close + high, about 13 months) is kept in fno-rs-themes-cache/history.json, which the
workflow stores in the GitHub Actions cache, not in the repo.

For each sector, on three dates (latest session = d0, 2 sessions earlier = d2, 5 sessions earlier = d5):
  rank      1 = strongest. Sectors ordered by their median stock RS (below); ties broken by the
            equal-weight average 3M return (3M return = close / close on the last session on or
            before the date minus 3 months - 1)
  above50   % of the sector's stocks closing above their 50-day simple average of closes
  nearhigh  % of the sector's stocks closing within NEAR_HIGH_PCT of their 26-week high
            (26-week high = highest daily HIGH over the last 182 calendar days; a stock needs
             at least 100 sessions of history to count)
  medRS     median stock RS in the sector; stock RS = percentile 1..99 of the 3M return among
            all F&O stocks with a valid 3M return on that date
Corporate actions (NSE list): split and bonus ex-dates are adjusted using the ratio in NSE's own text
(bonus a:b -> earlier prices x b/(a+b); face-value split from X to Y -> earlier prices x Y/X).
Any other action (rights, demerger, consolidation, arrangement, capital reduction), or a split/bonus
whose ratio cannot be read, removes the stock from a measure only when its ex-date falls inside
that measure's window.
The verdict and steam check are worked out in the Pine script from these numbers.
"""
import json, os, pathlib, re, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from fno_rs import BASE, IST, ACTION_WORDS, fetch, file_is_for, fetch_corp_actions, months_back, parse_ex, percentiles  # noqa: E402

DIR = pathlib.Path("fno-rs")
CACHE = pathlib.Path(os.environ.get("THEMES_CACHE", "fno-rs-themes-cache")) / "history.json"
HISTORY_DAYS = 400
NEAR_HIGH_PCT = 10.0
HIGH_WINDOW_DAYS = 182
HIGH_WINDOW_WEEKS = 26
MIN_SESSIONS_HIGH = 100
RANK_BY = "median 3M RS"
SAVED_CA_MAX_AGE_DAYS = 10
BIG_MOVE = 1.4                  # one-day close ratio above 1.4x or below 1/1.4 after the saved list


def parse_close_high(text, wanted):
    lines = text.splitlines()
    head = [h.strip().upper() for h in lines[0].split(",")]
    need = ("SYMBOL", "SERIES", "CLOSE_PRICE", "HIGH_PRICE")
    if any(n not in head for n in need):
        return None
    si, ei, ci, hi = (head.index(n) for n in need)
    out = {}
    for ln in lines[1:]:
        p = [x.strip() for x in ln.split(",")]
        if len(p) <= max(ci, hi) or p[ei] != "EQ" or p[si] not in wanted:
            continue
        try:
            out[p[si]] = [float(p[ci]), float(p[hi])]
        except ValueError:
            pass
    return out


def load_history(wanted, today):
    hist = json.loads(CACHE.read_text()) if CACHE.exists() else {"days": {}, "empty": []}
    days, empty = hist["days"], set(hist["empty"])
    start = today - timedelta(days=HISTORY_DAYS)
    todo = []
    d = start
    while d <= today:
        k = d.isoformat()
        if d.weekday() < 5 and k not in days and k not in empty:
            todo.append(d)
        d += timedelta(days=1)
    print(f"history: {len(days)} sessions cached, {len(todo)} dates to fetch")

    def get(d):
        t = fetch(BASE + d.strftime("%d%m%Y") + ".csv")
        return d, (parse_close_high(t, wanted) if t and file_is_for(t, d) else None)   # holiday file -> skipped

    with ThreadPoolExecutor(max_workers=4) as ex:
        for d, got in ex.map(get, todo):
            k = d.isoformat()
            if got and len(got) > 0.5 * len(wanted):
                days[k] = got
            elif d < today - timedelta(days=4):
                empty.add(k)            # holiday / no file; recent dates are retried next run
    days = {k: v for k, v in days.items() if k >= start.isoformat()}
    empty = sorted(x for x in empty if x >= start.isoformat())
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps({"days": days, "empty": empty}, separators=(",", ":")))
    return days


def ratio_factor(subj):
    """Price multiplier for sessions before the ex-date, or None if it cannot be read."""
    s = subj.lower()
    m = re.search(r"bonus[^0-9]*(\d+)\s*:\s*(\d+)", s)
    if m and "bonus" in s and not any(w in s for w in ("split", "sub-division", "subdivision")):
        a, b = float(m.group(1)), float(m.group(2))
        return b / (a + b) if a > 0 and b > 0 else None
    if any(w in s for w in ("split", "sub-division", "subdivision")) and "bonus" not in s:
        m = re.search(r"from\s*r[se]\.?\s*([\d.]+).*?to\s*r[se]\.?\s*([\d.]+)", s)
        if m:
            x, y = float(m.group(1)), float(m.group(2))
            return y / x if x > 0 and y > 0 and y < x else None
    return None


def main():
    uni = json.loads((DIR / "universe.json").read_text())["sectors"]
    sector_of = {s: sec for sec, lst in uni.items() for s in lst}
    wanted = set(sector_of)
    today = datetime.now(IST).date()
    days = load_history(wanted, today)
    sess = sorted(days)
    if len(sess) < 230:
        print(f"ERROR: only {len(sess)} sessions of history; refusing to publish.")
        sys.exit(1)

    raw, ca_source, saved_upto = [], "NSE (fetched this run)", None
    try:
        a = date.fromisoformat(sess[0])
        while a <= today:                               # quarterly chunks
            b = min(a + timedelta(days=90), today)
            raw += fetch_corp_actions(a, b)
            a = b + timedelta(days=1)
        if not raw:
            raise RuntimeError("corporate actions list came back empty")
    except Exception as e:  # noqa: BLE001
        # NSE sometimes refuses GitHub's servers. Fall back to the list saved by the last good run,
        # only if that run was recent; a large one-day move after it excludes the stock (see below).
        prev = json.loads((DIR / "themes.json").read_text()) if (DIR / "themes.json").exists() else {}
        saved_upto = (prev.get("corporate_actions_fetched_upto") or prev.get("generated", "")[:10]) or None
        if not saved_upto or (today - date.fromisoformat(saved_upto)).days > SAVED_CA_MAX_AGE_DAYS:
            raise RuntimeError(f"corporate actions fetch failed ({e}) and no saved list from the last "
                               f"{SAVED_CA_MAX_AGE_DAYS} days; refusing to publish")
        raw = [{"symbol": x["symbol"], "subject": x["subject"],
                "exDate": date.fromisoformat(x["ex"]).strftime("%d-%b-%Y")} for x in prev.get("corporate_actions", [])]
        ca_source = f"saved list fetched up to {saved_upto} (NSE refused this run)"
        print(f"  WARN NSE corporate actions failed ({e}); using {ca_source}")
    adj, bad, audit, seen = {}, {}, [], set()
    for row in raw:
        sym = str(row.get("symbol", "")).strip()
        subj = str(row.get("subject") or row.get("purpose") or "")
        exd = parse_ex(str(row.get("exDate") or row.get("exdate") or ""))
        if sym not in wanted or not exd or not any(w in subj.lower() for w in ACTION_WORDS):
            continue
        f = ratio_factor(subj)
        k = exd.isoformat()
        if (sym, k, subj) in seen:
            continue
        seen.add((sym, k, subj))
        if f is not None:
            adj.setdefault(sym, []).append((k, f))
            audit.append({"symbol": sym, "ex": k, "subject": subj, "adjusted_by": round(f, 6)})
        elif f is None:
            bad.setdefault(sym, set()).add(k)
            audit.append({"symbol": sym, "ex": k, "subject": subj, "adjusted_by": None})

    # adjusted series per stock: {date: (close, high)}
    series = {}
    for s in wanted:
        ser = {}
        for d in sess:
            v = days[d].get(s)
            if v:
                mult = 1.0
                for exk, f in adj.get(s, []):
                    if d < exk:
                        mult *= f
                ser[d] = (v[0] * mult, v[1] * mult)
        series[s] = ser
    for x in audit:                                     # sanity check of each adjustment
        if x["adjusted_by"]:
            ser = series[x["symbol"]]
            before = [d for d in ser if d < x["ex"]]
            after = [d for d in ser if d >= x["ex"]]
            if before and after:
                jump = ser[after[0]][0] / ser[before[-1]][0] - 1
                x["adjusted_jump_pct"] = round(jump * 100, 1)
                if abs(jump) > 0.25:
                    print(f"  WARN {x['symbol']} {x['ex']}: adjusted move {jump:+.1%}; treating as unadjustable")
                    bad.setdefault(x["symbol"], set()).add(x["ex"])

    if saved_upto:                                      # possible unlisted split/bonus after the saved list
        for s, ser in series.items():
            ds = [d for d in sorted(ser) if d > saved_upto]
            for d in ds:
                i = sess.index(d)
                prevd = next((x for x in reversed(sess[:i]) if x in ser), None)
                if prevd and not 1 / BIG_MOVE <= ser[d][0] / ser[prevd][0] <= BIG_MOVE:
                    print(f"  WARN {s} {d}: one-day move {ser[d][0] / ser[prevd][0] - 1:+.0%} after the saved list; excluded where it matters")
                    bad.setdefault(s, set()).add(d)

    def blocked(s, lo, hi):
        return any(lo < e <= hi for e in bad.get(s, ()))

    def measures(d0):
        i0 = sess.index(d0)
        ref_t = months_back(date.fromisoformat(d0), 3).isoformat()
        refs = [x for x in sess if x <= ref_t]
        ref = refs[-1] if refs else None
        lo52 = (date.fromisoformat(d0) - timedelta(days=HIGH_WINDOW_DAYS)).isoformat()
        rets, above, near = {}, {}, {}
        for s in wanted:
            ser = series[s]
            if d0 not in ser:
                continue
            c = ser[d0][0]
            if ref and ref in ser and not blocked(s, ref, d0):
                rets[s] = c / ser[ref][0] - 1
            last50 = [x for x in sess[max(0, i0 - 49): i0 + 1] if x in ser]
            if len(last50) == 50 and not blocked(s, last50[0], d0):
                above[s] = c > sum(ser[x][0] for x in last50) / 50
            win = [x for x in sess[: i0 + 1] if x > lo52 and x in ser]
            if len(win) >= MIN_SESSIONS_HIGH and not blocked(s, win[0], d0):
                near[s] = c >= (1 - NEAR_HIGH_PCT / 100) * max(ser[x][1] for x in win)
        rs = percentiles(rets)
        out = {}
        for sec, lst in uni.items():
            r = [rets[x] for x in lst if x in rets]
            ab = [above[x] for x in lst if x in above]
            nh = [near[x] for x in lst if x in near]
            rv = sorted(rs[x] for x in lst if x in rs)
            if not r:
                continue
            med = rv[len(rv) // 2] if len(rv) % 2 else (rv[len(rv) // 2 - 1] + rv[len(rv) // 2]) / 2
            out[sec] = {"avg_ret3m": sum(r) / len(r), "n": len(r),
                        "above50": round(100 * sum(ab) / len(ab)) if ab else None,
                        "nearhigh": round(100 * sum(nh) / len(nh)) if nh else None,
                        "median_rs": int(round(med)), "median_rs_exact": med}
        for i, sec in enumerate(sorted(out, key=lambda k: (-out[k]["median_rs_exact"], -out[k]["avg_ret3m"]))):
            out[sec]["rank"] = i + 1
        return out, len(rets)

    d0, d2, d5 = sess[-1], sess[-3], sess[-6]
    m0, n0 = measures(d0)
    m2, _ = measures(d2)
    m5, _ = measures(d5)
    secs = sorted(m0, key=lambda k: m0[k]["rank"])
    f = lambda v: "-" if v is None else str(v)  # noqa: E731
    parts = []
    for sec in secs:
        a0, a2, a5 = m0[sec], m2.get(sec, {}), m5.get(sec, {})
        parts.append(f"{sec}:{a0['rank']}>{f(a5.get('rank'))}:{f(a0['above50'])}>{f(a5.get('above50'))}>{f(a2.get('above50'))}"
                     f":{f(a0['nearhigh'])}>{f(a5.get('nearhigh'))}>{f(a2.get('nearhigh'))}:{a0['median_rs']}:{a0['n']}")
    (DIR / "themes_pine.txt").write_text(f"{d0}|{d5}|{d2}|{len(secs)}|{';'.join(parts)}\n")
    full = {"data_date": d0, "date_2_sessions_ago": d2, "date_5_sessions_ago": d5, "groups": len(secs),
            "stocks_with_3m_return": n0, "near_high_pct": NEAR_HIGH_PCT,
            "high_window_weeks": HIGH_WINDOW_WEEKS, "rank_by": RANK_BY,
            "corporate_actions_source": ca_source,
            "corporate_actions_fetched_upto": saved_upto or today.isoformat(),
            "generated": datetime.now(IST).isoformat(timespec="seconds"),
            "now": m0, "two_sessions_ago": m2, "five_sessions_ago": m5, "corporate_actions": audit}
    (DIR / "themes.json").write_text(json.dumps(full, indent=1))
    print(f"themes: data {d0} (vs {d5} and {d2}); {len(secs)} groups; {n0} stocks with 3M return")
    for sec in secs:
        print(f"  {m0[sec]['rank']:>2} (was {m5.get(sec, {}).get('rank')})  {sec}")


if __name__ == "__main__":
    main()
