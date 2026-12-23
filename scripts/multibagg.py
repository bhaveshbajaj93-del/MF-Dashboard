#!/usr/bin/env python3
"""Parse saved multibagg.ai fund pages (data/raw/multibagg/*.md, scraped with Firecrawl)
into data/raw/multibagg.json keyed by AMFI scheme code."""
import json, re, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "raw" / "multibagg"
UNIVERSE = json.load(open(ROOT / "data" / "raw" / "flexicap_universe.json"))
SLUG2CODE = {v["mb"]: k for k, v in UNIVERSE.items()}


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
           ("turnover", "Portfolio Turnover"), ("ter", "Expense Ratio"), ("aum", "Fund Size")]}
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
    code = SLUG2CODE.get(f.stem)
    if code:
        d = parse(f.read_text())
        d["url"] = "https://www.multibagg.ai/mutual-funds/" + f.stem
        res[code] = d
json.dump(res, open(ROOT / "data" / "raw" / "multibagg.json", "w"), indent=1, ensure_ascii=False)
missing = sorted(set(UNIVERSE) - set(res))
print(f"parsed {len(res)} of {len(UNIVERSE)} funds; missing pages: {missing or 'none'}")
for c, d in res.items():
    gaps = [k for k in ("turnover", "r2", "benchmark", "n_mgr") if d.get(k) is None]
    if gaps or not d["alloc"]:
        print("  incomplete", c, UNIVERSE[c]["name"], gaps, "no alloc" if not d["alloc"] else "")
