#!/usr/bin/env python3
"""Build the MF dashboard data model and the self-contained HTML page.

Inputs (data/raw/):
  portfolio_<fund>.csv  - holdings, weights and share changes (fund disclosure)
  ratios_<fund>.csv     - per-stock metrics (StockScans getRatios)
  guidance_<fund>.json  - condensed management guidance + our forward EPS growth estimate
  funds.json            - fund registry (name, category, disclosure dates, exits)

Outputs:
  data/funds/<fund>.json - computed model per fund
  site/index.html        - dashboard with all fund models embedded
"""
import csv, json, math, statistics, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "funds"
SITE = ROOT / "site"

NUM = ["mcap", "close", "sma10w", "sma30w", "sma40w", "gc", "crs26", "rs", "h52", "r6m", "r1y",
       "pe", "pe3", "pe5", "pe10", "indpe", "pb", "evebitda", "roe", "roce", "rev3", "pat3",
       "epsttm", "eps3", "patyoy", "de", "cfopat", "fii1y", "dii1y"]
FIN_SECTORS = {"Banks", "Insurance", "Finance", "Financial Services"}
# For cyclicals a low P/E vs history usually means peak earnings, not cheapness: no re-rating upside.
CYCLICAL_SECTORS = {"Steel", "Refineries", "Cement", "Mining & Mineral products", "Trading"}


def f(v):
    v = (v or "").strip()
    return float(v) if v not in ("", "—") else None


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def stage(r):
    """Weinstein stage from weekly averages (StockScans 'Stage Analysis' conditions).
    S2  : close > 30W, 30W > 40W, 10/30W golden cross in force, outperforming Nifty 500 (26W)
    S2L : uptrend structure but lagging the market / no cross (early or weak Stage 2)
    S1  : price back above a flat-or-falling 30W (basing / recovery attempt)
    S3  : price slipped below a still-rising 30W (topping / distribution)
    S4  : price below a falling 30W (declining)
    """
    c, s30, s40 = r["close"], r["sma30w"], r["sma40w"]
    if None in (c, s30, s40):
        return "NA"
    gc, crs = r["gc"], r["crs26"]
    if c > s30 and s30 > s40:
        return "S2" if (gc and gc >= 1 and crs is not None and crs > 0) else "S2L"
    if c < s30 and s30 < s40:
        return "S4"
    if c >= s30:
        return "S1"
    return "S3"


def normalized_pe(r):
    """Average of the 3Y and 5Y median P/E (recent regimes); fall back to the 10Y median."""
    meds = [r[k] for k in ("pe3", "pe5") if r[k] and r[k] > 0]
    if not meds and r["pe10"] and r["pe10"] > 0:
        meds = [r["pe10"]]
    return sum(meds) / len(meds) if meds else None


def base_growth(r):
    """Fallback forward EPS growth when no guidance was read: median of the
    3Y EPS CAGR, 3Y PAT CAGR and (clipped) TTM EPS growth, capped by revenue growth."""
    vals = [r["eps3"], r["pat3"]]
    if r["epsttm"] is not None:
        vals.append(clamp(r["epsttm"], -30, 60))
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    g = statistics.median(vals)
    if r["rev3"] is not None:
        g = min(g, max(r["rev3"], 0) * 1.5 + 5)
    # history fades: haircut positive extrapolation by 20% and cap at 25%
    return clamp(g * 0.8 if g > 0 else g, -5, 25)


def build_fund(slug, meta):
    port = list(csv.DictReader(open(RAW / f"portfolio_{slug}.csv")))
    ratios = {row["tk"]: row for row in csv.DictReader(open(RAW / f"ratios_{slug}.csv"))}
    guide = json.load(open(RAW / f"guidance_{slug}.json"))
    total_w = sum(float(p["weight"]) for p in port)

    holdings = []
    for p in port:
        tk = p["tk"]
        raw = ratios.get(tk, {})
        r = {k: f(raw.get(k)) for k in NUM}
        r.update(tk=tk, name=p["name"], sector=raw.get("sector", ""), industry=raw.get("industry", ""))
        r["weight"] = float(p["weight"])
        r["value_cr"] = float(p["value_cr"])
        r["shares"] = int(p["shares"])
        r["chg_shares"] = int(p["chg_shares"])
        prev = r["shares"] - r["chg_shares"]
        r["chg_pct"] = None if prev <= 0 else round(100 * r["chg_shares"] / prev, 1)
        r["action"] = ("NEW" if prev <= 0 else "ADD" if r["chg_shares"] > 0
                       else "TRIM" if r["chg_shares"] < 0 else "HOLD")
        r["stage"] = stage(r)
        r["fin"] = r["sector"] in FIN_SECTORS

        npe = normalized_pe(r)
        r["npe"] = round(npe, 1) if npe else None
        pe_ok = r["pe"] is not None and 0 < r["pe"] < 200 and npe is not None and npe < 200
        r["val_ok"] = pe_ok
        r["pe_gap"] = round(100 * (r["pe"] / npe - 1), 1) if pe_ok else None

        g_info = guide.get(tk)
        if g_info:
            r["g"], r["g_src"] = g_info["g"], "guidance"
            r["guidance"] = {k: g_info[k] for k in ("src", "tone", "points", "watch")}
        else:
            bg = base_growth(r)
            r["g"], r["g_src"] = (round(bg, 1) if bg is not None else None), "history"
            r["guidance"] = None

        # Expected 3Y CAGR = earnings growth x annualised P/E reversion to normalized P/E.
        if pe_ok and r["g"] is not None:
            rerate = clamp((npe / r["pe"]) ** (1 / 3), 0.85, 1.12)
            if r["sector"] in CYCLICAL_SECTORS:
                rerate = min(rerate, 1.0)
            r["cyclical"] = r["sector"] in CYCLICAL_SECTORS
            r["exp3y"] = round(100 * ((1 + r["g"] / 100) * rerate - 1), 1)
            r["rerate"] = round(100 * (rerate - 1), 1)
        else:
            r["exp3y"] = r["rerate"] = None

        # Composite score (0-100): trend 25, relative strength 15, valuation 20, growth 25, quality 15
        trend = {"S2": 25, "S2L": 15, "S1": 12, "S3": 6, "S4": 0, "NA": 10}[r["stage"]]
        rs = 15 * r["rs"] / 100 if r["rs"] is not None else 7.5
        val = (20 * clamp((50 - r["pe_gap"]) / 80, 0, 1)) if r["pe_gap"] is not None else 6
        gro = 25 * clamp(((r["g"] if r["g"] is not None else 5) + 5) / 35, 0, 1)
        q = r["roe"] if r["fin"] else max(r["roe"] or -99, r["roce"] or -99)
        qual = 15 * clamp((q if q > -99 else 10) / 30, 0, 1)
        r["score"] = round(trend + rs + val + gro + qual)
        r["score_parts"] = {"trend": round(trend, 1), "rs": round(rs, 1), "valuation": round(val, 1),
                            "growth": round(gro, 1), "quality": round(qual, 1)}
        holdings.append(r)

    # ---------- fund aggregates ----------
    def wsum(fn, pool=None):
        pool = pool if pool is not None else holdings
        num = den = 0.0
        for h in pool:
            v = fn(h)
            if v is not None:
                num += h["weight"] * v
                den += h["weight"]
        return (num / den if den else None), den

    def harmonic(key):
        num = den = 0.0
        for h in holdings:
            v = h[key] if key != "npe" else (h["npe"] if h["val_ok"] else None)
            if key == "pe" and not h["val_ok"]:
                v = None
            if v and v > 0:
                num += h["weight"]
                den += h["weight"] / v
        return num / den if den else None, num

    stages = {}
    for h in holdings:
        stages[h["stage"]] = round(stages.get(h["stage"], 0) + h["weight"], 2)
    sectors = {}
    for h in holdings:
        sectors[h["sector"] or "Unclassified"] = round(sectors.get(h["sector"] or "Unclassified", 0) + h["weight"], 2)
    fund_pe, pe_cov = harmonic("pe")
    fund_npe, _ = harmonic("npe")
    g_avg, g_cov = wsum(lambda h: h["g"])
    exp_avg, exp_cov = wsum(lambda h: h["exp3y"])
    roe_avg, _ = wsum(lambda h: h["roe"])
    score_avg, _ = wsum(lambda h: h["score"])
    fii, _ = wsum(lambda h: h["fii1y"])
    dii, _ = wsum(lambda h: h["dii1y"])
    near_high, _ = wsum(lambda h: None if h["h52"] is None else (100.0 if h["h52"] <= 10 else 0.0))
    r1y, r1y_cov = wsum(lambda h: h["r1y"])
    ranked = sorted(holdings, key=lambda h: -h["weight"])

    summary = {
        "listed_weight": round(total_w, 2),
        "n_stocks": len(holdings),
        "top10": round(sum(h["weight"] for h in ranked[:10]), 2),
        "top20": round(sum(h["weight"] for h in ranked[:20]), 2),
        "stage_weights": stages,
        "stage2_share": round(100 * stages.get("S2", 0) / total_w, 1),
        "sector_weights": dict(sorted(sectors.items(), key=lambda kv: -kv[1])),
        "pe": round(fund_pe, 1), "npe": round(fund_npe, 1), "pe_coverage": round(pe_cov, 1),
        "pe_gap": round(100 * (fund_pe / fund_npe - 1), 1),
        "g": round(g_avg, 1), "g_coverage": round(g_cov, 1),
        "exp3y": round(exp_avg, 1), "exp_coverage": round(exp_cov, 1),
        "roe": round(roe_avg, 1), "score": round(score_avg, 1),
        "fii1y": round(fii, 2), "dii1y": round(dii, 2),
        "near_high_share": round(near_high, 1),
        "holdings_r1y": round(r1y, 1), "r1y_coverage": round(r1y_cov, 1),
        "guidance_coverage": round(sum(h["weight"] for h in holdings if h["g_src"] == "guidance"), 1),
    }
    activity = {
        "new": [h["tk"] for h in holdings if h["action"] == "NEW"],
        "adds": [h["tk"] for h in sorted(holdings, key=lambda h: -h["chg_shares"] * (h["close"] or 0)) if h["action"] == "ADD"][:10],
        "trims": [h["tk"] for h in sorted(holdings, key=lambda h: h["chg_shares"] * (h["close"] or 0)) if h["action"] == "TRIM"][:10],
        "exits": meta.get("exits", []),
    }
    return {"slug": slug, **{k: v for k, v in meta.items() if k != "exits"},
            "summary": summary, "activity": activity, "holdings": holdings}


def main():
    registry = json.load(open(RAW / "funds.json"))
    OUT.mkdir(parents=True, exist_ok=True)
    SITE.mkdir(parents=True, exist_ok=True)
    funds = []
    for slug, meta in registry.items():
        model = build_fund(slug, meta)
        json.dump(model, open(OUT / f"{slug}.json", "w"), indent=1, ensure_ascii=False)
        funds.append(model)
        s = model["summary"]
        print(f"{meta['name']}: {s['n_stocks']} stocks | PE {s['pe']} vs normalized {s['npe']} | "
              f"Stage2 {s['stage2_share']}% | g {s['g']}% | exp3y {s['exp3y']}% | score {s['score']}")
    tpl = (ROOT / "web" / "template.html").read_text()
    payload = json.dumps(funds, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    navp = RAW / "nav_metrics.json"
    nav = json.load(open(navp)) if navp.exists() else None
    nav_payload = json.dumps(nav, separators=(",", ":")).replace("</", "<\\/")
    (SITE / "index.html").write_text(tpl.replace("/*__DATA__*/[]", payload).replace("/*__NAV__*/null", nav_payload))
    print("wrote site/index.html")


if __name__ == "__main__":
    main()
