#!/usr/bin/env python3
"""Build the MF dashboard data model and the self-contained HTML page.

Inputs (data/raw/):
  flexicap_universe.json - every Flexi Cap direct-growth fund (AMFI code -> name)
  holdings/<code>.json   - full holdings + month activity from multibagg.ai (scripts/mb_holdings.py)
  stocks_thewrap.csv     - TheWrap stage, valuation, growth, broker and call figures for every
                           held stock (scripts/thewrap_extract.py)
  tw_portfolio_changes.json - TheWrap share changes for the funds pulled stock by stock
  funds.json             - hand-curated fund registry (HDFC: disclosure dates, exits)
  portfolio_hdfc_flexi.csv, ratios_hdfc_flexi.csv, thewrap_*_hdfc_flexi.csv
                         - the original HDFC pulls; they add fields (52w high, FII/DII flows,
                           call tone, broker revisions) for stocks HDFC holds
  guidance_*.json        - condensed management guidance + forward EPS growth estimate; applied
                           to that stock in every fund that holds it

Outputs:
  data/funds/<fund>.json - computed model per fund
  site/index.html        - dashboard with all fund models embedded
"""
import csv, json, math, re, statistics, pathlib, datetime as dt

ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "funds"
SITE = ROOT / "site"

NUM = ["mcap", "close", "sma10w", "sma30w", "sma40w", "gc", "crs26", "rs", "h52", "r6m", "r1y",
       "pe", "pe3", "pe5", "pe10", "indpe", "pb", "evebitda", "roe", "roce", "rev3", "pat3",
       "epsttm", "eps3", "patyoy", "de", "cfopat", "fii1y", "dii1y"]
FIN_SECTORS = {"Banks", "Insurance", "Finance", "Financial Services", "Stock/ Commodity Brokers"}
# For cyclicals a low P/E vs history usually means peak earnings, not cheapness: no re-rating upside.
CYCLICAL_SECTORS = {"Steel", "Refineries", "Cement", "Mining & Mineral products", "Trading",
                    "Non Ferrous Metals", "Crude Oil & Natural Gas", "Sugar", "Paper"}
HDFC = "hdfc_flexi"
HDFC_CODE = "118955"


def f(v):
    v = (v or "").strip()
    return float(v) if v not in ("", "—") else None


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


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


def norm_name(n):
    n = (n or "").lower().replace("&", " and ")
    n = re.sub(r"\b(limited|ltd|the|india|co|company|corporation|corp|inc)\b", " ", n)
    return re.sub(r"[^a-z0-9]", "", n)


def load_stocks():
    """One record per NSE ticker, shared by every fund so the same stock scores the same.
    TheWrap scan figures (Dec 22-23) win; the older HDFC pulls only fill fields the scan lacks."""
    ratios = load_csv(RAW / f"ratios_{HDFC}.csv")
    tw_old = load_csv(RAW / f"thewrap_stage_street_{HDFC}.csv")
    calls_old = load_csv(RAW / f"thewrap_calls_{HDFC}.csv")
    scan = load_csv(RAW / "stocks_thewrap.csv")
    wtt = load_csv(RAW / "stocks_guidance_wtt.csv")
    guide = {}
    for gp in sorted(RAW.glob("guidance_*.json")):
        guide.update(json.load(open(gp)))
    sectors = {}
    for hp in sorted((RAW / "holdings").glob("*.json")):
        for h in json.load(open(hp))["holdings"]:
            if h.get("nseSymbol") and h.get("industryName"):
                sectors.setdefault(h["nseSymbol"], h["industryName"])
    stocks = {}
    for tk in set(ratios) | set(scan) | set(tw_old):
        raw, sc, t, c = ratios.get(tk, {}), scan.get(tk, {}), dict(tw_old.get(tk, {})), dict(calls_old.get(tk, {}))
        r = {k: f(raw.get(k)) for k in NUM}
        for k in ("mcap", "rs", "pe", "pe3", "pe5", "roe", "eps3", "pat3", "rev3", "roce"):
            if f(sc.get(k)) is not None:
                r[k] = f(sc.get(k))
        if sc:
            t.update({k: sc.get(k, "") for k in ("tw_stage", "tw_weeks", "tw_conf", "brk_n", "brk_upside")})
            c.update({k: sc.get(k, "") for k in ("growth_signal", "promises_kept")})
        r["sector"] = sectors.get(tk) or raw.get("sector", "")
        r["industry"] = raw.get("industry", "") or r["sector"]
        r["tw_name"] = sc.get("name", "")
        # Walk-the-talk: StockScans guidance verdicts where we have them, else TheWrap promises kept.
        w = wtt.get(tk, {})
        if f(w.get("wtt")) is not None:
            r["wtt"], r["wtt_src"] = f(w["wtt"]), "StockScans"
            r["wtt_detail"] = {k: int(w[k]) for k in ("delivered", "partial", "missed", "on_track", "pending")}
        elif f(c.get("promises_kept")) is not None:
            r["wtt"], r["wtt_src"], r["wtt_detail"] = f(c["promises_kept"]), "TheWrap", None
        else:
            r["wtt"] = r["wtt_src"] = r["wtt_detail"] = None
        stocks[tk] = (r, t, c)
    return stocks, guide


def tw_changes_index(stocks, mb_hold):
    """Name -> ticker index for TheWrap portfolio tables (which list company names only)."""
    idx = {}
    for tk, (r, _, _) in stocks.items():
        if r["tw_name"]:
            idx[norm_name(r["tw_name"])] = tk
    for h in mb_hold:
        if h.get("nseSymbol"):
            for n in (h.get("companyName"), h.get("instrumentName")):
                idx.setdefault(norm_name(n), h["nseSymbol"])
    return idx


def positions(slug, code, stocks):
    """Holdings of one fund as dicts: tk, name, weight, value_cr, shares, chg_shares (None = unknown),
    action, plus the exits list and a one-line month summary when TheWrap has one."""
    if slug == HDFC:
        out = []
        for p in csv.DictReader(open(RAW / f"portfolio_{HDFC}.csv")):
            chg, sh = int(p["chg_shares"]), int(p["shares"])
            out.append({"tk": p["tk"], "name": p["name"], "weight": float(p["weight"]),
                        "value_cr": float(p["value_cr"]), "shares": sh, "chg_shares": chg})
        return out, None, None
    d = json.load(open(RAW / "holdings" / f"{code}.json"))
    merged = {}
    for h in d["holdings"]:
        if h["assetType"] not in ("Equity", "Foreign Equity") or not h.get("percHold"):
            continue
        tk = h.get("nseSymbol") or ("~" + (h.get("companyName") or h.get("instrumentName")))
        m = merged.setdefault(tk, {"tk": tk, "name": h.get("companyName") or h.get("instrumentName"),
                                   "weight": 0.0, "value_cr": 0.0, "shares": 0, "chg_shares": None,
                                   "foreign": h["assetType"] == "Foreign Equity"})
        m["weight"] += h["percHold"]
        m["value_cr"] += h.get("mktValue") or 0
        m["shares"] += int(h.get("noShares") or 0)
    act_in = {a["tk"] for a in d["activity"] if a["act"] == "IN"}
    exits = [{"tk": a["tk"], "name": a["name"], "value_cr": round(a.get("value") or 0)}
             for a in d["activity"] if a["act"] == "OUT" and a.get("type") == "Equity"]
    twc = json.load(open(RAW / "tw_portfolio_changes.json")).get(code, {})
    if twc.get("rows"):
        idx = tw_changes_index(stocks, d["holdings"])
        for row in twc["rows"]:
            tk = idx.get(norm_name(row["name"]))
            if tk in merged and row["chg"] is not None and row["w"]:
                merged[tk]["chg_shares"] = int(row["chg"])
    for m in merged.values():
        if m["chg_shares"] is None and m["tk"] in act_in:
            m["chg_shares"] = m["shares"]  # new position: all shares bought this month
    return list(merged.values()), exits, twc.get("summary")


def build_fund(slug, meta, stocks, guide):
    port, mb_exits, month_line = positions(slug, meta.get("code"), stocks)
    total_w = sum(p["weight"] for p in port)

    holdings = []
    for p in port:
        tk = p["tk"]
        base, t, c = stocks.get(tk, ({k: None for k in NUM}, {}, {}))
        r = {k: base.get(k) for k in NUM}
        r.update(tk=tk, name=p["name"], sector=base.get("sector") or ("Foreign equity" if p.get("foreign") else ""),
                 industry=base.get("industry") or "")
        r.update({k: base.get(k) for k in ("wtt", "wtt_src", "wtt_detail")})
        r["weight"] = round(p["weight"], 3)
        r["value_cr"] = round(p["value_cr"], 1)
        r["shares"] = p["shares"]
        r["chg_shares"] = p["chg_shares"]
        if r["chg_shares"] is None:
            r["chg_pct"], r["action"] = None, "HELD"  # disclosure gives no share change for this fund
        else:
            prev = r["shares"] - r["chg_shares"]
            r["chg_pct"] = None if prev <= 0 else round(100 * r["chg_shares"] / prev, 1)
            r["action"] = ("NEW" if prev <= 0 else "ADD" if r["chg_shares"] > 0
                           else "TRIM" if r["chg_shares"] < 0 else "HOLD")
        # Stage: TheWrap's weekly Weinstein classification (NA where TheWrap has none)
        r["stage"] = TW_STAGE.get(t.get("tw_stage", ""), "NA")
        r["stage_weeks"] = int(float(t["tw_weeks"])) if t.get("tw_weeks") else None
        r["stage_conf"] = t.get("tw_conf") or None
        r["momentum"] = t.get("tw_mom") or None
        # Street (sell-side) view from TheWrap broker-report digests
        bn = f(t.get("brk_n"))
        r["brk_n"] = int(bn) if bn else 0
        r["brk_target"] = f(t.get("brk_target"))
        r["brk_upside"] = f(t.get("brk_upside")) if r["brk_n"] else None
        r["brk_raised"] = int(f(t.get("brk_raised90")) or 0)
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
            # Probability-weighted: p = walk-the-talk share. Hit = growth as estimated (before the
            # promises haircut, which p replaces); miss = half that growth. Re-rating is the same.
            g_full = r["g"] / 0.85 if any(n.startswith("promises kept") for n in r["g_notes"]) else r["g"]
            if r.get("wtt") is not None:
                p = r["wtt"] / 100
                g_miss = g_full / 2 if g_full > 0 else g_full
                hit, miss = 100 * ((1 + g_full / 100) * rerate - 1), 100 * ((1 + g_miss / 100) * rerate - 1)
                r["exp_hit"], r["exp_miss"] = round(hit, 1), round(miss, 1)
                r["exp_pw"] = round(p * hit + (1 - p) * miss, 1)
            else:
                r["exp_hit"] = r["exp_miss"] = r["exp_pw"] = None
        else:
            r["exp3y"] = r["rerate"] = r["exp_hit"] = r["exp_miss"] = r["exp_pw"] = None

        # Composite score (0-100): trend 20, RS 10, valuation 20, growth 20, quality 15, street 15
        trend = {"S2": 20, "S1": 10, "S3": 5, "S4": 0, "NA": 8}[r["stage"]]
        if r["stage"] == "S2" and r["stage_conf"] == "Mature":
            trend = 16  # late-stage advance: less runway left
        rs = 10 * r["rs"] / 100 if r["rs"] is not None else 5
        val = (20 * clamp((50 - r["pe_gap"]) / 80, 0, 1)) if r["pe_gap"] is not None else 6
        gro = 20 * clamp(((r["g"] if r["g"] is not None else 5) + 5) / 35, 0, 1)
        q = (r["roe"] if r["roe"] is not None else -99) if r["fin"] else max(r["roe"] or -99, r["roce"] or -99)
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

    stages = {}
    for h in holdings:
        stages[h["stage"]] = round(stages.get(h["stage"], 0) + h["weight"], 2)
    tw_w = sum(h["weight"] for h in holdings if h["stage"] != "NA")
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
    wtt_avg, wtt_cov = wsum(lambda h: h.get("wtt"))
    _, wtt_ss_cov = wsum(lambda h: h["wtt"] if h.get("wtt_src") == "StockScans" else None)
    pw_avg, pw_cov = wsum(lambda h: h.get("exp_pw"))
    hit_avg, _ = wsum(lambda h: h.get("exp_hit"))
    miss_avg, _ = wsum(lambda h: h.get("exp_miss"))
    fii, _ = wsum(lambda h: h["fii1y"])
    dii, _ = wsum(lambda h: h["dii1y"])
    near_high, _ = wsum(lambda h: None if h["h52"] is None else (100.0 if h["h52"] <= 10 else 0.0))
    r1y, r1y_cov = wsum(lambda h: h["r1y"])
    ranked = sorted(holdings, key=lambda h: -h["weight"])

    def rd(x, n=1):
        return None if x is None else round(x, n)

    summary = {
        "listed_weight": round(total_w, 2),
        "n_stocks": len(holdings),
        "top10": round(sum(h["weight"] for h in ranked[:10]), 2),
        "top20": round(sum(h["weight"] for h in ranked[:20]), 2),
        "stage_weights": stages,
        "stage2_share": round(100 * stages.get("S2", 0) / total_w, 1),
        "sector_weights": dict(sorted(sectors.items(), key=lambda kv: -kv[1])),
        "pe": rd(fund_pe), "npe": rd(fund_npe), "pe_coverage": round(pe_cov, 1),
        "pe_gap": rd(100 * (fund_pe / fund_npe - 1)) if fund_pe and fund_npe else None,
        "g": rd(g_avg), "g_coverage": round(g_cov, 1),
        "exp3y": rd(exp_avg), "exp_coverage": round(exp_cov, 1),
        "wtt": rd(wtt_avg), "wtt_coverage": round(wtt_cov, 1), "wtt_ss_coverage": round(wtt_ss_cov, 1),
        "exp_pw": rd(pw_avg), "exp_pw_coverage": round(pw_cov, 1), "exp_hit": rd(hit_avg), "exp_miss": rd(miss_avg),
        "roe": rd(roe_avg), "score": rd(score_avg),
        "fii1y": rd(fii, 2), "dii1y": rd(dii, 2),
        "near_high_share": rd(near_high),
        "holdings_r1y": rd(r1y), "r1y_coverage": round(r1y_cov, 1),
        "guidance_coverage": round(sum(h["weight"] for h in holdings if h["g_src"] == "guidance"), 1),
        "stage_src_coverage": round(tw_w, 1),
        "s2_avg_weeks": rd(s2_wk),
        "street_upside": rd(up_avg),
        "street_coverage": round(up_cov, 1),
        "street_rev_net": rd(rev_net, 2),
        "tone_weights": tones,
        "promises_kept": rd(pk_avg), "promises_coverage": round(pk_cov, 1),
        "chg_known": round(sum(h["weight"] for h in holdings if h["action"] != "HELD"), 1),
    }
    flow = lambda h: (h["chg_shares"] or 0) * (h["value_cr"] / h["shares"] if h["shares"] else 0)
    activity = {
        "new": [h["tk"] for h in holdings if h["action"] == "NEW"],
        "adds": [h["tk"] for h in sorted(holdings, key=lambda h: -flow(h)) if h["action"] == "ADD"][:10],
        "trims": [h["tk"] for h in sorted(holdings, key=flow) if h["action"] == "TRIM"][:10],
        "exits": meta.get("exits") if mb_exits is None else mb_exits,
        "month": month_line,
    }
    return {"slug": slug, **{k: v for k, v in meta.items() if k != "exits"},
            "summary": summary, "activity": activity, "holdings": holdings}


def registry():
    """HDFC from funds.json, every other Flexi Cap fund from the universe + its holdings file."""
    reg = json.load(open(RAW / "funds.json"))
    reg[HDFC]["code"] = HDFC_CODE
    uni = json.load(open(RAW / "flexicap_universe.json"))
    for code, u in uni.items():
        if code == HDFC_CODE or not (RAW / "holdings" / f"{code}.json").exists():
            continue
        d = json.load(open(RAW / "holdings" / f"{code}.json"))
        # multibagg stores the IST month-end disclosure date as the previous day in UTC
        as_of = (dt.date.fromisoformat(d["as_of"]) + dt.timedelta(days=1)).isoformat()
        prev = (dt.date.fromisoformat(as_of).replace(day=1) - dt.timedelta(days=1)).isoformat()
        eq = sum(h.get("mktValue") or 0 for h in d["holdings"] if h["assetType"] in ("Equity", "Foreign Equity"))
        reg[f"mf{code}"] = {
            "name": u["name"] + " Fund", "code": code, "amc": u["name"].split(" Flexi")[0],
            "category": "Flexi Cap", "as_of": as_of, "prev_disclosure": prev,
            "prices_as_of": "2026-12-22", "equity_value_cr": round(eq),
            "sources": ["multibagg.ai fund page (full monthly holdings, new entries and exits)",
                        "TheWrap stage, valuation, growth, broker and earnings-call figures"],
        }
    return reg


def main():
    reg = registry()
    stocks, guide = load_stocks()
    OUT.mkdir(parents=True, exist_ok=True)
    SITE.mkdir(parents=True, exist_ok=True)
    funds = []
    for slug, meta in reg.items():
        model = build_fund(slug, meta, stocks, guide)
        json.dump(model, open(OUT / f"{slug}.json", "w"), indent=1, ensure_ascii=False)
        funds.append(model)
        s = model["summary"]
        print(f"{meta['name']}: {s['n_stocks']} stocks | PE {s['pe']} vs normalized {s['npe']} | "
              f"Stage2 {s['stage2_share']}% | Stage4 {s['stage_weights'].get('S4', 0)}% | "
              f"street {s['street_upside']}% | g {s['g']}% | exp3y {s['exp3y']}% | score {s['score']}")
    tpl = (ROOT / "web" / "template.html").read_text()
    payload = json.dumps(funds, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    navp = RAW / "nav_metrics.json"
    nav = json.load(open(navp)) if navp.exists() else None
    mgrp = RAW / "managers.json"
    if nav and mgrp.exists():
        mgr = json.load(open(mgrp))
        for code, fd in nav["funds"].items():
            fd["slug"] = next((s for s, m in reg.items() if m.get("code") == code), None)
            if code in mgr:
                fd["mgr"] = mgr[code]
    mbp = RAW / "multibagg.json"
    if nav and mbp.exists():
        mb = json.load(open(mbp))
        for code, fd in nav["funds"].items():
            if code in mb:
                fd["mb"] = mb[code]
    nav_payload = json.dumps(nav, separators=(",", ":")).replace("</", "<\\/")
    (SITE / "index.html").write_text(tpl.replace("/*__DATA__*/[]", payload).replace("/*__NAV__*/null", nav_payload))
    print("wrote site/index.html")


if __name__ == "__main__":
    main()
