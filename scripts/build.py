#!/usr/bin/env python3
"""Build the MF dashboard data model and the self-contained HTML page.

Inputs (data/raw/):
  portfolio_<fund>.csv  - holdings, weights and share changes (fund disclosure)
  ratios_<fund>.csv     - per-stock metrics (StockScans getRatios)
  guidance_<fund>.json  - condensed management guidance + our forward EPS growth estimate
  funds.json            - fund registry (name, category, disclosure dates, exits)
  thewrap_stage_street_<fund>.csv - TheWrap stage (weeks, confidence, momentum) + broker targets
  thewrap_calls_<fund>.csv        - TheWrap earnings-call signals (tone, guidance, promises kept)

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


TW_STAGE = {"1": "S1", "2": "S2", "3": "S3", "4": "S4"}
STAGE_FAMILY = {"S2L": "S2"}


def load_csv(path):
    return {row["tk"]: row for row in csv.DictReader(open(path))} if path.exists() else {}


def credibility_adjust(g, src, calls):
    """Adjust growth for what the latest earnings call says. Our own guidance reads already
    reflect tone, so only history-based estimates get the tone/trend nudge; every estimate gets
    a haircut when management has kept fewer than 60% of its due promises."""
    notes = []
    if g is None or not calls:
        return g, notes
    if src == "history":
        sig = calls.get("growth_signal") or ""
        d = {"Accelerating": 1.5, "Turning up": 1.0, "Slowing": -1.5, "Turning down": -2.5}.get(sig, 0)
        if d:
            g += d; notes.append(f"call trend '{sig}' {d:+.1f}pp")
        if calls.get("tone") == "Negative":
            g -= 2; notes.append("negative call tone -2pp")
        if calls.get("guide_change") == "Cut":
            g -= 2; notes.append("revenue guidance cut -2pp")
        elif calls.get("guide_change") == "Raised":
            g += 1; notes.append("revenue guidance raised +1pp")
    pk = calls.get("promises_kept")
    if pk is not None and pk < 60 and g > 0:
        g *= 0.85; notes.append(f"promises kept {pk:.0f}% -> growth x0.85")
    return clamp(g, -5, 40), notes


def build_fund(slug, meta):
    port = list(csv.DictReader(open(RAW / f"portfolio_{slug}.csv")))
    ratios = {row["tk"]: row for row in csv.DictReader(open(RAW / f"ratios_{slug}.csv"))}
    guide = json.load(open(RAW / f"guidance_{slug}.json"))
    tw = load_csv(RAW / f"thewrap_stage_street_{slug}.csv")
    twc = load_csv(RAW / f"thewrap_calls_{slug}.csv")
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
        # Stage: TheWrap's weekly classification is primary; our price-structure model is the
        # cross-check and the fallback where TheWrap has no stage.
        t = tw.get(tk, {})
        r["stage_tech"] = stage(r)
        if TW_STAGE.get(t.get("tw_stage", "")):
            r["stage"], r["stage_src"] = TW_STAGE[t["tw_stage"]], "TheWrap"
            r["stage_weeks"] = int(t["tw_weeks"]) if t.get("tw_weeks") else None
            r["stage_conf"] = t.get("tw_conf") or None
            r["momentum"] = t.get("tw_mom") or None
            r["stage_agree"] = STAGE_FAMILY.get(r["stage_tech"], r["stage_tech"]) == r["stage"]
        else:
            r["stage"], r["stage_src"] = r["stage_tech"], "price model"
            r["stage_weeks"] = r["stage_conf"] = None
            r["momentum"] = t.get("tw_mom") or None
            r["stage_agree"] = None
        # Street (sell-side) view from TheWrap broker-report digests
        bn = f(t.get("brk_n"))
        r["brk_n"] = int(bn) if bn else 0
        r["brk_target"] = f(t.get("brk_target"))
        r["brk_upside"] = f(t.get("brk_upside")) if r["brk_n"] else None
        r["brk_raised"] = int(f(t.get("brk_raised90")) or 0)
        c = twc.get(tk, {})
        r["brk_cut"] = int(f(c.get("brk_cut90")) or 0)
        r["calls"] = {k: (c.get(k) or None) for k in ("tone", "guide_change", "margin_change", "growth_signal")}
        for k in ("guided_growth", "promises_kept", "profit_growth"):
            r["calls"][k] = f(c.get(k))
        if not any(v is not None for v in r["calls"].values()):
            r["calls"] = None
        r["fin"] = r["sector"] in FIN_SECTORS

        npe = normalized_pe(r)
        r["npe"] = round(npe, 1) if npe else None
        pe_ok = r["pe"] is not None and 0 < r["pe"] < 200 and npe is not None and npe < 200
        r["val_ok"] = pe_ok
        r["pe_gap"] = round(100 * (r["pe"] / npe - 1), 1) if pe_ok else None

        g_info = guide.get(tk)
        calls = r["calls"]
        if g_info:
            r["g"], r["g_src"] = g_info["g"], "guidance"
            r["guidance"] = {k: g_info[k] for k in ("src", "tone", "points", "watch")}
        else:
            bg = base_growth(r)
            r["g"], r["g_src"] = (round(bg, 1) if bg is not None else None), "history"
            r["guidance"] = None
        r["g_base"] = r["g"]
        g_adj, r["g_notes"] = credibility_adjust(r["g"], r["g_src"], calls)
        r["g"] = round(g_adj, 1) if g_adj is not None else None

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

        # Composite score (0-100): trend 20, RS 10, valuation 20, growth 20, quality 15, street 15
        trend = {"S2": 20, "S2L": 13, "S1": 10, "S3": 5, "S4": 0, "NA": 8}[r["stage"]]
        if r["stage"] == "S2" and r["stage_conf"] == "Mature":
            trend = 16  # late-stage advance: less runway left
        rs = 10 * r["rs"] / 100 if r["rs"] is not None else 5
        val = (20 * clamp((50 - r["pe_gap"]) / 80, 0, 1)) if r["pe_gap"] is not None else 6
        gro = 20 * clamp(((r["g"] if r["g"] is not None else 5) + 5) / 35, 0, 1)
        q = r["roe"] if r["fin"] else max(r["roe"] or -99, r["roce"] or -99)
        qual = 15 * clamp((q if q > -99 else 10) / 30, 0, 1)
        if r["brk_upside"] is not None:
            street = 11 * clamp((r["brk_upside"] + 10) / 40, 0, 1) + 4 * clamp((r["brk_raised"] - r["brk_cut"] + 4) / 8, 0, 1)
        else:
            street = 7.5
        r["score"] = round(trend + rs + val + gro + qual + street)
        r["score_parts"] = {"trend": round(trend, 1), "rs": round(rs, 1), "valuation": round(val, 1),
                            "growth": round(gro, 1), "quality": round(qual, 1), "street": round(street, 1)}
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

    stages, stages_tech = {}, {}
    for h in holdings:
        stages[h["stage"]] = round(stages.get(h["stage"], 0) + h["weight"], 2)
        stages_tech[h["stage_tech"]] = round(stages_tech.get(h["stage_tech"], 0) + h["weight"], 2)
    tw_cov = [h for h in holdings if h["stage_src"] == "TheWrap"]
    tw_w = sum(h["weight"] for h in tw_cov)
    agree_w = sum(h["weight"] for h in tw_cov if h["stage_agree"])
    up_avg, up_cov = wsum(lambda h: clamp(h["brk_upside"], -30, 60) if h["brk_upside"] is not None else None)
    rev_net, _ = wsum(lambda h: (h["brk_raised"] - h["brk_cut"]) if h["brk_n"] else None)
    tones = {}
    for h in holdings:
        t = (h["calls"] or {}).get("tone") or "n/a"
        tones[t] = round(tones.get(t, 0) + h["weight"], 2)
    pk_avg, pk_cov = wsum(lambda h: (h["calls"] or {}).get("promises_kept"))
    s2_wk, _ = wsum(lambda h: h["stage_weeks"] if h["stage"] == "S2" else None)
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
        "stage_src_coverage": round(tw_w, 1),
        "stage_weights_tech": stages_tech,
        "stage2_share_tech": round(100 * stages_tech.get("S2", 0) / total_w, 1),
        "stage_agree_share": round(100 * agree_w / tw_w, 1) if tw_w else None,
        "s2_avg_weeks": round(s2_wk, 1) if s2_wk else None,
        "street_upside": round(up_avg, 1) if up_avg is not None else None,
        "street_coverage": round(up_cov, 1),
        "street_rev_net": round(rev_net, 2) if rev_net is not None else None,
        "tone_weights": tones,
        "promises_kept": round(pk_avg, 1) if pk_avg is not None else None, "promises_coverage": round(pk_cov, 1),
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
              f"Stage2 {s['stage2_share']}% (price model {s['stage2_share_tech']}%, agree {s['stage_agree_share']}%) | "
              f"street {s['street_upside']}% | g {s['g']}% | exp3y {s['exp3y']}% | score {s['score']}")
    tpl = (ROOT / "web" / "template.html").read_text()
    payload = json.dumps(funds, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    navp = RAW / "nav_metrics.json"
    nav = json.load(open(navp)) if navp.exists() else None
    mgrp = RAW / "managers.json"
    if nav and mgrp.exists():
        mgr = json.load(open(mgrp))
        for code, fd in nav["funds"].items():
            if code in mgr:
                fd["mgr"] = mgr[code]
    nav_payload = json.dumps(nav, separators=(",", ":")).replace("</", "<\\/")
    (SITE / "index.html").write_text(tpl.replace("/*__DATA__*/[]", payload).replace("/*__NAV__*/null", nav_payload))
    print("wrote site/index.html")


if __name__ == "__main__":
    main()
