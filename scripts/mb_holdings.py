"""Parse full holdings + latest-month activity from multibagg raw HTML (embedded Next.js data)."""
import json, re, sys
OBJ = re.compile(r'\{[^{}]*\}')

def objects(html):
    s = html.replace('\\"', '"').replace('\\\\', '\\')
    for m in OBJ.finditer(s):
        t = m.group(0)
        if '"nseSymbol"' not in t and '"instrumentName"' not in t:
            continue
        try:
            yield json.loads(t)
        except Exception:
            pass

def parse(html):
    hold, act, seen = [], [], set()
    for o in objects(html):
        if "activity" in o:
            act.append(o)
        elif "instrumentName" in o and "percHold" in o:
            k = (o.get("instrumentName"), o.get("percHold"))
            if k not in seen:
                seen.add(k); hold.append(o)
    return hold, act

if __name__ == "__main__":
    h, a = parse(open(sys.argv[1]).read())
    print(len(h), "holdings;", len(a), "activity")
    print({x["activity"] for x in a}, sorted({x["portfolioDate"] for x in a})[-3:])
    print(a[0])
    print(sum(x["percHold"] for x in h if x.get("assetType") == "Equity"))


def extract_job(job_path, out_dir):
    """Firecrawl job export (rawHtml per fund, tag = AMFI code) -> data/raw/holdings/<code>.json"""
    import pathlib
    out = pathlib.Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    rows = json.load(open(job_path))["rows"]
    for row in rows:
        html = json.loads(row["content"])["rawHtml"]
        hold, act = parse(html)
        dates = sorted({a["portfolioDate"] for a in act})
        latest = dates[-1] if dates else None
        keep = ("companyName", "instrumentName", "nseSymbol", "percHold", "mktValue", "noShares",
                "assetType", "industryName", "mcapType")
        rec = {"holdings": [{k: h.get(k) for k in keep} for h in hold],
               "activity": [{"act": a["activity"], "tk": a.get("nseSymbol"), "name": a.get("companyName"),
                             "w": a.get("percHold"), "value": a.get("mktValue"), "shares": a.get("noShares"),
                             "type": a.get("assetType")}
                            for a in act if a["portfolioDate"] == latest],
               "as_of": (latest or "").replace("$D", "")[:10]}
        json.dump(rec, open(out / f"{row['tag']}.json", "w"), separators=(",", ":"))
        eq = [h for h in hold if h.get("assetType") == "Equity"]
        print(row["tag"], len(hold), "holdings,", len(eq), "equity,",
              sum(1 for h in eq if not h.get("nseSymbol")), "no-NSE,", len(rec["activity"]), "acts", rec["as_of"])
