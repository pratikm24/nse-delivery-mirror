#!/usr/bin/env python3
"""Build the ready-to-paste Pine script (fno-rs/FnO_RS.pine) from fno-rs/rs_pine.txt and the template.
Symbols are written in TradingView's form (hyphen and ampersand become underscore)."""
import json, pathlib, re
from datetime import datetime, timedelta, timezone

DIR = pathlib.Path("fno-rs")
IST = timezone(timedelta(hours=5, minutes=30))


def tv(sym):
    return sym.replace("-", "_").replace("&", "_")


def lit(text, width=700):
    """Pine string literal chunks joined with '+' (continuation lines)."""
    chunks = [text[i:i + width] for i in range(0, len(text), width)] or [""]
    return " +\n".join('     "' + c.replace('"', "'") + '"' for c in chunks)


def main():
    l1, l2 = (DIR / "rs_pine.txt").read_text().strip().split("\n")
    asof, prev, data = l1.split("|", 2)
    rs_data = ",".join(tv(p.split(":")[0]) + ":" + p.split(":", 1)[1] for p in data.split(","))
    uni = json.loads((DIR / "universe.json").read_text())["sectors"]
    rs = json.loads((DIR / "rs.json").read_text())
    ranked = {s for s, v in rs["stocks"].items() if v["rs"] is not None}
    sec_data = ";".join(f"{name}:{rs['sectors'][name]['rs']}>{rs['sectors'][name]['rs_prev'] if rs['sectors'][name]['rs_prev'] is not None else '-'}:{rs['sectors'][name]['stocks_used']}"
                        for name in sorted(rs["sectors"], key=lambda n: -rs["sectors"][n]["rs"]))
    sec_members = ";".join(f"{name}=," + ",".join(tv(s) for s in lst) + "," for name, lst in uni.items())
    ch_path = DIR / "universe_changes.json"
    cutoff = (datetime.now(IST) - timedelta(days=190)).strftime("%Y-%m-%d")
    ch_parts = []
    if ch_path.exists():
        for e in json.loads(ch_path.read_text()):
            if e["date"] >= cutoff:
                ch_parts += ["+" + tv(x) + "|" + e["date"] for x in e.get("added", {})]
                ch_parts += ["-" + tv(x) + "|" + e["date"] for x in e.get("removed", {})]
    th_meta = json.loads((DIR / "themes.json").read_text()) if (DIR / "themes.json").exists() else {}
    th_highw = str(th_meta.get("high_window_weeks", 52))
    th_rankby = th_meta.get("rank_by", "equal-weight 3M return")
    th_path = DIR / "themes_pine.txt"
    th_asof, th_d5, th_d2, th_n, th_data = ("2000-01-01", "-", "-", "0", "")
    if th_path.exists():
        th_asof, th_d5, th_d2, th_n, th_data = th_path.read_text().strip().split("|", 4)
    out = (pathlib.Path("scripts/pine_template.pine").read_text()
           .replace("__TH_ASOF__", th_asof).replace("__TH_D5__", th_d5).replace("__TH_D2__", th_d2)
           .replace("__TH_GROUPS__", th_n).replace("__TH_HIGHW__", th_highw).replace("__TH_RANKBY__", th_rankby).replace("__TH_DATA__", lit(th_data, 900))
           .replace("__CHANGES__", lit(",".join(ch_parts)))
           .replace("__ASOF__", asof).replace("__PREV__", prev if prev != "-" else "n/a")
           .replace("__GENERATED__", datetime.now(IST).strftime("%Y-%m-%d"))
           .replace("__NROWS__", str(len(rs["sectors"]) + 2))
           .replace("__RS_DATA__", lit(rs_data)).replace("__SEC_DATA__", lit(sec_data, 900))
           .replace("__SEC_MEMBERS__", lit(sec_members, 700)))
    (DIR / "FnO_RS.pine").write_text(out)
    print(f"wrote fno-rs/FnO_RS.pine ({len(out)} chars), as of {asof}")


if __name__ == "__main__":
    main()
