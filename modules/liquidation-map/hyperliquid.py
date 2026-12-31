"""Liquidation prices of open positions on Hyperliquid, added up by price. Public data, no key, read-only.

1. Reads the public leaderboard and picks accounts that traded this month, by account value, 30-day volume or both.
2. Asks the public info API for each account's open positions. Hyperliquid itself reports the liquidation price.
3. Adds up positions by price band, longs and shorts apart, and says what share of open interest it covered.

Account addresses are only held in memory for the requests. They are never printed or saved.

  python hyperliquid.py --coin BTC --accounts 600 --out hl_btc.png --json hl_btc.json
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

INFO = "https://api.hyperliquid.xyz/info"
LEADERBOARD = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
RANKS = {"size": "account value", "volume": "30-day volume", "both": "account value and 30-day volume, joined"}


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(t)))


def fetch(url: str, body: dict | None = None):
    """JSON from url. Waits and retries when rate limited or on a network error."""
    data = json.dumps(body).encode() if body else None
    headers = {"Content-Type": "application/json", "User-Agent": "liqmap/0.2"}
    for attempt in range(7):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=90) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(min(20, 1.5 * 2 ** attempt))
    raise RuntimeError(f"no answer from {url}")


def market(coin: str) -> tuple[float, float]:
    """(mark price, open interest in coins)."""
    meta, ctxs = fetch(INFO, {"type": "metaAndAssetCtxs"})
    for u, c in zip(meta["universe"], ctxs):
        if u["name"] == coin:
            return float(c["markPx"]), float(c["openInterest"])
    raise SystemExit(f"{coin} is not listed on Hyperliquid")


def pick_accounts(n: int, rank: str = "size") -> list[str]:
    """The first n active accounts by size or by volume. "both" joins the two lists without repeats: up to 2n."""
    volume = lambda r: float(dict(r["windowPerformances"])["month"]["vlm"])
    active = [r for r in fetch(LEADERBOARD)["leaderboardRows"] if volume(r) > 0]
    lists = {"size": sorted(active, key=lambda r: -float(r["accountValue"]))[:n],
             "volume": sorted(active, key=lambda r: -volume(r))[:n]}
    chosen = lists["size"] + lists["volume"] if rank == "both" else lists[rank]
    return list(dict.fromkeys(r["ethAddress"] for r in chosen))


def read(coin: str, n: int, rank: str = "size", pause: float = 0.12, progress=print) -> dict:
    """Open positions in `coin` of the accounts pick_accounts returns: [signed size, liquidation price or None]."""
    started = time.time()
    mark, oi = market(coin)
    accounts, positions, failed, times = pick_accounts(n, rank), [], 0, []
    for i, address in enumerate(accounts, 1):
        try:
            state = fetch(INFO, {"type": "clearinghouseState", "user": address})
        except (RuntimeError, urllib.error.HTTPError):
            failed += 1
            continue
        if state.get("time"):
            times.append(state["time"] / 1000)      # the source's own clock
        for p in (a["position"] for a in state["assetPositions"]):
            if p["coin"] == coin and float(p["szi"]) != 0:
                positions.append((float(p["szi"]), float(p["liquidationPx"]) if p["liquidationPx"] else None))
        if i % 100 == 0:
            progress(f"{i}/{len(accounts)} accounts, {len(positions)} {coin} positions")
        time.sleep(pause)
    return dict(coin=coin, rank=rank, mark=mark, oi=oi, accounts=len(accounts), failed=failed, positions=positions,
                started=started, updated=time.time(),
                observed=(min(times), max(times)) if times and len(times) == len(accounts) - failed else None)


def summarize(d: dict, span_pct: float = 30, min_accounts: int = 2, band_pct: float = 0.5) -> dict:
    """Adds positions up by band. Band sizes are USD at the liquidation price; an account has at most one position
    per coin, so positions in a band = accounts in it. Coverage compares values at the mark price, because
    positions without a liquidation price have no other value."""
    mark, step = d["mark"], d["mark"] * band_pct / 100
    bands: dict[int, list[float]] = {}
    no_price = far = 0
    drawn_value = 0.0
    for size, liq in d["positions"]:
        if liq is None or liq <= 0:
            no_price += 1
            continue
        if abs(liq / mark - 1) > span_pct / 100:
            far += 1
            continue
        b = bands.setdefault(int(liq // step), [0.0, 0.0, 0])
        b[0 if size > 0 else 1] += abs(size) * liq
        b[2] += 1
        drawn_value += abs(size) * mark
    sample_value = sum(abs(s) for s, _ in d["positions"]) * mark
    seen = d["observed"]
    longs = sum(s for s, _ in d["positions"] if s > 0)
    shorts = -sum(s for s, _ in d["positions"] if s < 0)
    return {"source": [INFO, LEADERBOARD], "updated_utc": iso(d["updated"]), "started_utc": iso(d["started"]),
            "observed_at_utc": iso(seen[0]) if seen else "unknown",
            "observed_until_utc": iso(seen[1]) if seen else "unknown",
            "fetched_at_utc": iso(d["updated"]),
            "unit": "USD", "estimated": False, "exchange": "hyperliquid", "coin": d["coin"], "mark_price": mark,
            "accounts_ranked_by": RANKS[d["rank"]],
            "coverage": {"accounts_read": d["accounts"] - d["failed"], "accounts_failed": d["failed"],
                         "positions": len(d["positions"]),
                         "positions_drawn": sum(b[2] for b in bands.values()),
                         "sample_value_usd": round(sample_value), "drawn_value_usd": round(drawn_value),
                         "bands": len(bands), "bands_with_one_account": sum(b[2] == 1 for b in bands.values()),
                         "share_of_long_open_interest": round(longs / d["oi"], 4) if d["oi"] else None,
                         "share_of_short_open_interest": round(shorts / d["oi"], 4) if d["oi"] else None,
                         "positions_without_liquidation_price": no_price,
                         "positions_out_of_range": far},
            "band_pct": band_pct, "range_pct": span_pct, "min_accounts_per_band": min_accounts,
            "bands_below_min_accounts": sum(b[2] < min_accounts for b in bands.values()),
            "bands": [{"from_price": round(k * step, 8), "to_price": round((k + 1) * step, 8),
                       "long_usd": round(v[0]), "short_usd": round(v[1]), "accounts": v[2],
                       "below_min_accounts": v[2] < min_accounts}
                      for k, v in sorted(bands.items())]}


def coverage_line(s: dict) -> str:
    c = s["coverage"]
    pct = f" ({c['drawn_value_usd'] / c['sample_value_usd']:.0%})" if c["sample_value_usd"] else ""
    return (f"Drawn: {c['positions_drawn']} of {c['positions']} positions in the sample, "
            f"USD {c['drawn_value_usd'] / 1e6:,.0f}M of {c['sample_value_usd'] / 1e6:,.0f}M{pct} at mark price. "
            f"{c['bands_with_one_account']} of {c['bands']} bands hold a single account.")


def draw(ax, s: dict) -> None:
    """Horizontal bars: longs in green, shorts in red. Hatched and faded: fewer accounts than the minimum."""
    for b in s["bands"]:
        y, h = b["from_price"], (b["to_price"] - b["from_price"]) * 0.85
        low = b["below_min_accounts"]
        for value, left, color in ((b["long_usd"], 0, "#1fd1a5"), (b["short_usd"], b["long_usd"], "#ff5d6c")):
            if value:
                ax.barh(y, value / 1e6, left=left / 1e6, height=h, align="edge", edgecolor=color, linewidth=0.8,
                        facecolor=(color, 0.15) if low else color, hatch="////" if low else None)
    step = s["mark_price"] * s["band_pct"] / 100
    ax.set_ylim(s["mark_price"] * (1 - s["range_pct"] / 100) - step, s["mark_price"] * (1 + s["range_pct"] / 100) + step)
    ax.axhline(s["mark_price"], color="white", linewidth=0.8, linestyle="--")
    c = s["coverage"]
    share = lambda x: "n/a" if x is None else f"{x:.0%}"
    ax.set_title(f"Hyperliquid {s['coin']}: open positions, reported liquidation price\n"
                 f"covers {share(c['share_of_long_open_interest'])} of longs, "
                 f"{share(c['share_of_short_open_interest'])} of shorts. "
                 f"Accounts by {s['accounts_ranked_by']}", fontsize=10)
    note = f"\nhatched: fewer than {s['min_accounts_per_band']} accounts" if s["min_accounts_per_band"] > 1 else ""
    ax.set_xlabel("million USD (green: longs, red: shorts)" + note)


def main() -> None:
    ap = argparse.ArgumentParser(description="Hyperliquid liquidation prices, added up by price band")
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--accounts", type=int, default=600, help="active accounts to read, per list")
    ap.add_argument("--rank", default="size", choices=list(RANKS),
                    help="pick accounts by account value, by 30-day volume, or both lists joined")
    ap.add_argument("--band", type=float, default=0.5, help="band width, percent of the price")
    ap.add_argument("--range", type=float, default=30, help="percent shown above and below the price")
    ap.add_argument("--min-accounts", type=int, default=2, help="mark bands with fewer accounts (1: mark none)")
    ap.add_argument("--out", default=None, help="PNG file")
    ap.add_argument("--json", default=None, help="JSON file")
    a = ap.parse_args()
    s = summarize(read(a.coin, a.accounts, a.rank), a.range, a.min_accounts, a.band)
    print(json.dumps({k: v for k, v in s.items() if k != "bands"}, indent=1))
    print(coverage_line(s))
    if a.json:
        Path(a.json).write_text(json.dumps(s, indent=1))
    if a.out:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.style.use("dark_background")
        fig, ax = plt.subplots(figsize=(9, 8), dpi=110)
        draw(ax, s)
        fig.text(0.01, 0.01, f"{coverage_line(s)}\nSource: Hyperliquid public info API. Observed {s['observed_at_utc']} to "
                             f"{s['observed_until_utc']}, fetched {s['fetched_at_utc']}", fontsize=8)
        fig.tight_layout(rect=(0, 0.05, 1, 1))
        fig.savefig(a.out)


if __name__ == "__main__":
    main()
