#!/usr/bin/env python3
"""Extract TheWrap results saved in a Claude Code session transcript into data files.

TheWrap is reached through an MCP connector, so its answers live in the session transcript
(.jsonl). This script reads them back instead of retyping numbers:

  * row-mode custom_scan tables ("| Company | Market cap | ...")  -> data/raw/stocks_thewrap.csv
  * mutual_fund_portfolio holdings tables with share changes      -> data/raw/tw_portfolio_changes.json
    (plus each fund's "This month: ..." activity line)

Usage: python3 scripts/thewrap_extract.py <transcript.jsonl>
"""
import csv, json, re, sys, pathlib, urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"

COLS = {  # TheWrap header text -> our column
    "Market cap": "mcap", "Stage": "tw_stage", "Weeks in stage": "tw_weeks",
    "Stage confidence": "tw_conf", "Relative strength rank": "rs",
    "PE (before one-off items)": "pe", "PE (before one-off items) median, 3 years": "pe3",
    "Median PE, 5 years (before one-off items)": "pe5", "ROE": "roe",
    "Earnings per share growth a year, 3 years": "eps3", "Profit growth a year, 3 years": "pat3",
    "Sales growth a year, 3 years": "rev3", "ROCE": "roce", "Brokers with a target": "brk_n",
    "Upside to the median broker target": "brk_upside", "Growth trend on the call": "growth_signal",
    "Earnings-call promises kept (% of those due)": "promises_kept",
}
TEXT = {"tw_conf", "growth_signal"}
STAGE = {"Basing": "1", "Advancing": "2", "Topping": "3", "Declining": "4"}
LINK = re.compile(r"\[(.*?)\]\(https://thewrap\.in/india-data/company/([^)]+)\)")


def num(v):
    v = v.strip().replace("₹", "").replace(" Cr", "").replace(",", "").replace("%", "").replace("+", "")
    try:
        return float(v)
    except ValueError:
        return None


def results(path):
    """Yield (tool_name, input, text) for every tool result in the transcript."""
    uses = {}
    for line in open(path):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        c = (o.get("message") or {}).get("content")
        if not isinstance(c, list):
            continue
        for it in c:
            if it.get("type") == "tool_use":
                uses[it["id"]] = (it.get("name", ""), it.get("input", {}))
            elif it.get("type") == "tool_result" and it.get("tool_use_id") in uses:
                t = it["content"]
                if isinstance(t, list):
                    t = "".join(x.get("text", "") for x in t if isinstance(x, dict))
                yield (*uses[it["tool_use_id"]], t)


def tables(text):
    """Yield (header, rows) for each markdown table in text."""
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        if lines[i].startswith("| ") and i + 1 < len(lines) and lines[i + 1].startswith("| ---"):
            head = [h.strip() for h in lines[i].strip("|").split("|")]
            rows, i = [], i + 2
            while i < len(lines) and lines[i].startswith("| "):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            yield head, rows
        else:
            i += 1


def main(path):
    stocks, changes = {}, {}
    for name, inp, text in results(path):
        if name.endswith("custom_scan"):
            for head, rows in tables(text):
                if head[:2] != ["Company", "Market cap"]:
                    continue
                for row in rows:
                    m = LINK.search(row[0])
                    if not m or len(row) != len(head):
                        continue
                    tk = urllib.parse.unquote(m.group(2))
                    rec = stocks.setdefault(tk, {"tk": tk, "name": m.group(1)})
                    for h, v in zip(head[1:], row[1:]):
                        col = COLS.get(h)
                        if not col:
                            continue
                        if col == "tw_stage":
                            rec[col] = STAGE.get(v, "")
                        elif col in TEXT:
                            rec[col] = "" if v == "—" else v
                        else:
                            x = num(v)
                            rec[col] = "" if x is None else x
        elif name.endswith("mutual_fund_portfolio"):
            code = str(inp.get("fund", ""))
            if not code.isdigit():
                continue
            fund = changes.setdefault(code, {"summary": None, "rows": []})
            m = re.search(r"This month: ([^\n]*)", text)
            if m:
                fund["summary"] = m.group(1).strip()
            for head, rows in tables(text):
                if head[:2] != ["Stock", "% of portfolio"] or len(rows) <= 1:
                    continue
                fund["rows"] = [{"name": r[0], "w": num(r[1]), "prev_w": num(r[2]),
                                 "chg": num(r[3]), "note": r[4]} for r in rows if len(r) == 5]

    cols = ["tk", "name", "mcap", "tw_stage", "tw_weeks", "tw_conf", "rs", "pe", "pe3", "pe5", "roe",
            "eps3", "pat3", "rev3", "roce", "brk_n", "brk_upside", "growth_signal", "promises_kept"]
    with open(RAW / "stocks_thewrap.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for tk in sorted(stocks):
            w.writerow(stocks[tk])
    json.dump(changes, open(RAW / "tw_portfolio_changes.json", "w"), indent=1, ensure_ascii=False)
    full = sum(1 for v in changes.values() if v["rows"])
    print(f"{len(stocks)} stocks -> stocks_thewrap.csv; {len(changes)} funds with activity lines, {full} with share changes")


if __name__ == "__main__":
    main(sys.argv[1])
