"""Turn StockScans guidance reports (getCompanyReport reportType=guidance) into walk-the-talk scores.

Usage: python3 scripts/stockscans_guidance_extract.py <session transcript.jsonl>

Each report lists management promises with a verdict: Delivered, Partial, Missed, On track, Pending.
Walk-the-talk = (Delivered + 0.5 x Partial) / (Delivered + Partial + Missed), on promises whose
outcome is known. On track / Pending are counted but not scored. Responses cut at 40k characters
still count the promises that arrived; a stock needs at least 6 resolved promises to get a score.
Writes data/raw/stocks_guidance_wtt.csv.
"""
import csv, json, re, sys, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data/raw/stocks_guidance_wtt.csv"
VERDICTS = ("Delivered", "Partial", "Missed", "On track", "Pending")


def texts(path):
    for line in open(path):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        content = (ev.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for c in content:
            if c.get("type") != "tool_result":
                continue
            body = c.get("content")
            if isinstance(body, list):
                body = "".join(x.get("text", "") for x in body if isinstance(x, dict))
            if isinstance(body, str) and "## Guidance Report" in body:
                yield body


def main(path):
    rows = {}
    for t in texts(path):
        names = {m.group(2).strip(): m.group(3) for m in re.finditer(r'"([^"]+)" → (.+?) \(companyKey \d+, ([^)]+)\)', t)}
        parts = re.split(r"^## Guidance Report — (.+?) \[\d+\]\s*$", t, flags=re.M)
        for i in range(1, len(parts), 2):
            name, body = parts[i].strip(), parts[i + 1]
            tk = names.get(name)
            if not tk:
                continue
            n = {v: len(re.findall(r"`%s`" % v, body)) for v in VERDICTS}
            res = n["Delivered"] + n["Partial"] + n["Missed"]
            wtt = round(100 * (n["Delivered"] + 0.5 * n["Partial"]) / res, 1) if res >= 6 else None
            row = {"tk": tk, "name": name, **{k.lower().replace(" ", "_"): v for k, v in n.items()},
                   "resolved": res, "wtt": wtt, "truncated": int("[Truncated" in body)}
            if tk not in rows or row["resolved"] > rows[tk]["resolved"]:
                rows[tk] = row
    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(next(iter(rows.values())).keys()))
        w.writeheader(); w.writerows(sorted(rows.values(), key=lambda r: r["tk"]))
    for r in sorted(rows.values(), key=lambda r: -(r["wtt"] or 0)):
        print(f'{r["tk"]:12} wtt {r["wtt"]}  D{r["delivered"]} P{r["partial"]} M{r["missed"]} OT{r["on_track"]} Pe{r["pending"]}{"  (cut)" if r["truncated"] else ""}')
    print(len(rows), "stocks ->", OUT.relative_to(ROOT))


if __name__ == "__main__":
    main(sys.argv[1])
