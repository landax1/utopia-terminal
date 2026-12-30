"""Liquidation prices of open positions on Hyperliquid, added up by price. Public data, no key, read-only.

1. Reads the public leaderboard and keeps the largest accounts that traded this month.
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


def largest_accounts(n: int) -> list[str]:
    rows = fetch(LEADERBOARD)["leaderboardRows"]
    active = [r for r in rows if float(dict(r["windowPerformances"])["month"]["vlm"]) > 0]
    active.sort(key=lambda r: -float(r["accountValue"]))
    return [r["ethAddress"] for r in active[:n]]


def read(coin: str, n: int, pause: float = 0.12, progress=print) -> dict:
    """Open positions in `coin` of the n largest active accounts: [signed size, liquidation price or None]."""
    started = time.time()
    mark, oi = market(coin)
    accounts, positions, failed = largest_accounts(n), [], 0
    for i, address in enumerate(accounts, 1):
        try:
            state = fetch(INFO, {"type": "clearinghouseState", "user": address})
        except (RuntimeError, urllib.error.HTTPError):
            failed += 1
            continue
        for p in (a["position"] for a in state["assetPositions"]):
            if p["coin"] == coin and float(p["szi"]) != 0:
                positions.append((float(p["szi"]), float(p["liquidationPx"]) if p["liquidationPx"] else None))
        if i % 100 == 0:
            progress(f"{i}/{len(accounts)} accounts, {len(positions)} {coin} positions")
        time.sleep(pause)
    return dict(coin=coin, mark=mark, oi=oi, accounts=len(accounts), failed=failed, positions=positions,
                started=started, updated=time.time())


def summarize(d: dict, band_pct: float = 0.5, span_pct: float = 30) -> dict:
    """Adds positions up by band. Sizes are USD at the liquidation price."""
    mark, step = d["mark"], d["mark"] * band_pct / 100
    bands: dict[int, list[float]] = {}
    no_price = far = 0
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
    longs = sum(s for s, _ in d["positions"] if s > 0)
    shorts = -sum(s for s, _ in d["positions"] if s < 0)
    return {"source": [INFO, LEADERBOARD], "updated_utc": iso(d["updated"]), "started_utc": iso(d["started"]),
            "unit": "USD", "estimated": False, "exchange": "hyperliquid", "coin": d["coin"], "mark_price": mark,
            "coverage": {"accounts_read": d["accounts"] - d["failed"], "accounts_failed": d["failed"],
                         "positions": len(d["positions"]),
                         "share_of_long_open_interest": round(longs / d["oi"], 4) if d["oi"] else None,
                         "share_of_short_open_interest": round(shorts / d["oi"], 4) if d["oi"] else None,
                         "positions_without_liquidation_price": no_price,
                         f"positions_beyond_{span_pct:g}_pct": far},
            "bands": [{"from_price": round(k * step, 8), "to_price": round((k + 1) * step, 8),
                       "long_usd": round(v[0]), "short_usd": round(v[1]), "positions": v[2]}
                      for k, v in sorted(bands.items())]}


def draw(ax, s: dict) -> None:
    """Horizontal bars: longs in green, shorts in red."""
    for b in s["bands"]:
        y, h = b["from_price"], (b["to_price"] - b["from_price"]) * 0.85
        ax.barh(y, b["long_usd"] / 1e6, height=h, align="edge", color="#1fd1a5")
        ax.barh(y, b["short_usd"] / 1e6, left=b["long_usd"] / 1e6, height=h, align="edge", color="#ff5d6c")
    ax.axhline(s["mark_price"], color="white", linewidth=0.8, linestyle="--")
    c = s["coverage"]
    share = lambda x: "n/a" if x is None else f"{x:.0%}"
    ax.set_title(f"Hyperliquid {s['coin']}: open positions, reported liquidation price\n"
                 f"covers {share(c['share_of_long_open_interest'])} of longs, "
                 f"{share(c['share_of_short_open_interest'])} of shorts", fontsize=10)
    ax.set_xlabel("million USD (green: longs, red: shorts)")


def main() -> None:
    ap = argparse.ArgumentParser(description="Hyperliquid liquidation prices, added up by price band")
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--accounts", type=int, default=600, help="largest active accounts to read")
    ap.add_argument("--out", default=None, help="PNG file")
    ap.add_argument("--json", default=None, help="JSON file")
    a = ap.parse_args()
    s = summarize(read(a.coin, a.accounts))
    print(json.dumps({k: v for k, v in s.items() if k != "bands"}, indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps(s, indent=1))
    if a.out:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.style.use("dark_background")
        fig, ax = plt.subplots(figsize=(9, 8), dpi=110)
        draw(ax, s)
        fig.text(0.01, 0.01, f"Source: Hyperliquid public info API. Read {s['started_utc']} to {s['updated_utc']}", fontsize=8)
        fig.tight_layout(rect=(0, 0.03, 1, 1))
        fig.savefig(a.out)


if __name__ == "__main__":
    main()
