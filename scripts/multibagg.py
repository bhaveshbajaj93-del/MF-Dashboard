#!/usr/bin/env python3
"""Parse saved multibagg.ai fund pages (data/raw/multibagg/*.md, scraped with Firecrawl)
into data/raw/multibagg.json keyed by AMFI scheme code."""
import json, re, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "raw" / "multibagg"
CODES = {"hdfc-flexi": "118955", "parag-parikh": "122639", "kotak-flexi": "120166", "franklin-india": "118535",
         "sbi-flexi": "119718", "uti-flexi": "120662", "dsp-flexi": "119076", "hsbc-flexi": "120046",
         "bandhan-flexi": "118424", "union-flexi": "119292", "lic-mf": "120264", "jm-flexi": "120492"}


def num(s):
    s = s.replace(",", "").replace("₹", "").replace("%", "").replace("Cr", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def field(md, label):
    m = re.search(rf"\n{re.escape(label)}\n+([^\n]+)", md)
    return num(m.group(1)) if m else None


def parse(md):
    out = {k: field(md, lab) for k, lab in [("alpha", "Alpha"), ("beta", "Beta"), ("sharpe", "Sharpe"),
           ("std", "Standard Deviation"), ("r2", "R Squared"), ("treynor", "Treynor"),
           ("turnover", "Portfolio Turnover"), ("ter", "Expense Ratio")]}
    m = re.search(r"Fund Benchmark \[([^\]]+)\]", md)
    out["benchmark"] = m.group(1) if m else None
    m = re.search(r"\nInception Date\n+([^\n]+)", md)
    out["inception"] = m.group(1).strip() if m else None
    for k, lab in [("n_mgr", "No of Managers"), ("ten_long", "Longest Tenure"), ("ten_short", "Shortest Tenure"), ("ten_avg", "Average Tenure")]:
        m = re.search(rf"{lab}\s*([\d.]+)", md)
        out[k] = float(m.group(1)) if m else None
    bench = {}
    for p in ("1M", "3M", "6M", "1Y", "3Y", "5Y"):
        m = re.search(rf"\| {p} \| (-?[\d.]+)% \| (-?[\d.]+)% \| (-?[\d.]+)% \|", md)
        if m:
            bench[p] = {"fund": float(m.group(1)), "bm": float(m.group(2)), "diff": float(m.group(3))}
    out["vs_benchmark"] = bench
    m = re.search(r"\| Category average \| ([^|]+) \| ([^|]+) \| ([^|]+) \|", md)
    if m:
        out["cat_avg"] = dict(zip(("1Y", "3Y", "5Y"), (num(x) for x in m.groups())))
    m = re.search(r"\| Fund returns \| ([^|]+) \| ([^|]+) \| ([^|]+) \| ([^|]+) \|", md)
    if m:
        out["fund_ret"] = dict(zip(("1Y", "3Y", "5Y", "all"), (num(x) for x in m.groups())))
    alloc = {}
    sec = re.search(r"## Asset allocation(.*?)## Benchmark", md, re.S)
    if sec:
        for a, v in re.findall(r"\n([A-Za-z][^\n%]+)\n+(-?[\d.]+)%", sec.group(1)):
            alloc[a.strip()] = float(v)
    out["alloc"] = alloc
    m = re.search(r"## Holdings \((\d+)\)", md)
    out["n_holdings"] = int(m.group(1)) if m else None
    return out


res = {}
for f in sorted(SRC.glob("*.md")):
    code = next((c for k, c in CODES.items() if f.name.startswith(k)), None)
    if code:
        d = parse(f.read_text())
        d["url"] = "https://www.multibagg.ai/mutual-funds/" + f.stem
        res[code] = d
json.dump(res, open(ROOT / "data" / "raw" / "multibagg.json", "w"), indent=1, ensure_ascii=False)
for c, d in res.items():
    print(c, d["turnover"], d["r2"], d["benchmark"], d["vs_benchmark"].get("5Y"), d.get("cat_avg"), d["ten_long"], d["alloc"])
