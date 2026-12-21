#!/usr/bin/env python3
"""Fetch daily NAVs (api.mfapi.in, sourced from AMFI) for a fund and its category peers,
and compute return/risk metrics against a Nifty 500 index fund proxy.

Writes data/raw/nav_metrics.json. Run before scripts/build.py.
"""
import json, math, pathlib, statistics, urllib.request, datetime as dt

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "raw" / "nav_metrics.json"
RF = 0.065  # risk-free rate (approx. 1Y T-bill), annual
BENCH = (147625, "Nifty 500 (Motilal Oswal index fund proxy)")
PEERS = {  # Flexi Cap category, direct-growth plans
    118955: "HDFC Flexi Cap", 122639: "Parag Parikh Flexi Cap", 120166: "Kotak Flexi Cap",
    118535: "Franklin India Flexi Cap", 119718: "SBI Flexicap", 120662: "UTI Flexi Cap",
    119076: "DSP Flexi Cap", 120046: "HSBC Flexi Cap", 118424: "Bandhan Flexi Cap",
    119292: "Union Flexi Cap", 120264: "LIC MF Flexi Cap", 120492: "JM Flexi Cap",
}
FUND_SLUGS = {118955: "hdfc_flexi"}


def fetch(code):
    with urllib.request.urlopen(f"https://api.mfapi.in/mf/{code}", timeout=60) as r:
        d = json.load(r)
    pts = [(dt.datetime.strptime(x["date"], "%d-%m-%Y").date(), float(x["nav"])) for x in d["data"]]
    pts.sort()
    return d["meta"], pts


def at(series, day):
    """NAV on or before `day`."""
    lo, hi = 0, len(series) - 1
    if series[0][0] > day:
        return None
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if series[mid][0] <= day:
            lo = mid
        else:
            hi = mid - 1
    return series[lo][1]


def cagr(series, years):
    end_d, end_v = series[-1]
    start = at(series, end_d - dt.timedelta(days=round(365.25 * years)))
    if start is None:
        return None
    return (end_v / start) ** (1 / years) - 1 if years >= 1 else end_v / start - 1


def monthly(series):
    """Month-end NAVs -> list of (yyyy-mm, nav)."""
    m = {}
    for d, v in series:
        m[(d.year, d.month)] = v
    keys = sorted(m)[:-1] if series[-1][0].day < 25 else sorted(m)  # drop a partial last month
    return [(k, m[k]) for k in keys]


def rets(ms):
    return {ms[i][0]: ms[i][1] / ms[i - 1][1] - 1 for i in range(1, len(ms))}


def metrics(series, bench_m, years=5):
    end = series[-1][0]
    cut = end - dt.timedelta(days=round(365.25 * years))
    ser = [p for p in series if p[0] >= cut]
    mr = rets(monthly(ser))
    keys = [k for k in mr if k in bench_m]
    f = [mr[k] for k in keys]
    b = [bench_m[k] for k in keys]
    out = {"months": len(keys)}
    if len(f) < 24:
        return out
    rf_m = (1 + RF) ** (1 / 12) - 1
    vol = statistics.stdev(f) * math.sqrt(12)
    ann = (math.prod(1 + x for x in f)) ** (12 / len(f)) - 1
    down = [min(0, x - rf_m) for x in f]
    dd = math.sqrt(sum(x * x for x in down) / len(down)) * math.sqrt(12)
    mb = statistics.mean(b)
    mf = statistics.mean(f)
    cov = sum((x - mf) * (y - mb) for x, y in zip(f, b)) / (len(f) - 1)
    beta = cov / statistics.variance(b)
    bann = (math.prod(1 + y for y in b)) ** (12 / len(b)) - 1
    alpha = ann - (RF + beta * (bann - RF))
    te = statistics.stdev([x - y for x, y in zip(f, b)]) * math.sqrt(12)
    up = [(x, y) for x, y in zip(f, b) if y > 0]
    dn = [(x, y) for x, y in zip(f, b) if y < 0]
    cap = lambda pairs: 100 * statistics.mean(x for x, _ in pairs) / statistics.mean(y for _, y in pairs) if pairs else None
    # max drawdown on daily NAV over the window
    peak, mdd = 0, 0
    for _, v in ser:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    out.update(ann=ann, vol=vol, sharpe=(ann - RF) / vol, sortino=(ann - RF) / dd if dd else None,
               beta=beta, alpha=alpha, info_ratio=(ann - bann) / te if te else None,
               up_capture=cap(up), down_capture=cap(dn), max_dd=mdd, bench_ann=bann,
               hit_rate=100 * sum(1 for x, y in zip(f, b) if x > y) / len(f))
    return out


def rolling(series, years=3, step_days=30):
    """Rolling `years` CAGRs sampled monthly over the full history."""
    vals, d = [], series[0][0] + dt.timedelta(days=round(365.25 * years))
    while d <= series[-1][0]:
        a, z = at(series, d - dt.timedelta(days=round(365.25 * years))), at(series, d)
        if a and z:
            vals.append((d.isoformat(), (z / a) ** (1 / years) - 1))
        d += dt.timedelta(days=step_days)
    return vals


def main():
    _, bench = fetch(BENCH[0])
    bench_m = rets(monthly(bench))
    funds = {}
    for code, name in PEERS.items():
        meta, s = fetch(code)
        m = metrics(s, bench_m, years=5)
        roll = rolling(s, 3)
        rv = [v for _, v in roll]
        funds[str(code)] = {
            "name": name, "scheme": meta.get("scheme_name"), "slug": FUND_SLUGS.get(code),
            "nav": s[-1][1], "nav_date": s[-1][0].isoformat(), "inception": s[0][0].isoformat(),
            "r1y": cagr(s, 1), "r3y": cagr(s, 3), "r5y": cagr(s, 5), "r10y": cagr(s, 10),
            **{k: v for k, v in m.items()},
            "roll3y_median": statistics.median(rv) if rv else None,
            "roll3y_min": min(rv) if rv else None,
            "roll3y_pct_above12": 100 * sum(v > 0.12 for v in rv) / len(rv) if rv else None,
            "roll3y": roll[-60:] if code in FUND_SLUGS else None,
            "nav_series": [(d.isoformat(), v) for d, v in s if d >= s[-1][0] - dt.timedelta(days=round(365.25 * 5))][::5] if code in FUND_SLUGS else None,
        }
        print(f"{name:26} 1Y {funds[str(code)]['r1y']:.1%}  3Y {funds[str(code)]['r3y'] or 0:.1%}  "
              f"5Y {funds[str(code)]['r5y'] or 0:.1%}  Sharpe {m.get('sharpe', 0):.2f}  alpha {m.get('alpha', 0):.1%}")
    bm = {"name": BENCH[1], "r1y": cagr(bench, 1), "r3y": cagr(bench, 3), "r5y": cagr(bench, 5),
          "nav_series": [(d.isoformat(), v) for d, v in bench if d >= bench[-1][0] - dt.timedelta(days=round(365.25 * 5))][::5]}
    json.dump({"rf": RF, "benchmark": bm, "funds": funds, "fetched": dt.date.today().isoformat()},
              open(OUT, "w"), indent=1)
    print("wrote", OUT.relative_to(ROOT))


if __name__ == "__main__":
    main()
