# Liquidation map

At which prices would leveraged longs and shorts be liquidated? This module shows two answers side by side:

- **Hyperliquid: open positions.** Hyperliquid makes each account's positions public, with their liquidation price. This part reads the largest active accounts and adds them up by price. It is a partial sample, and each run says how much of the open interest it covers.
- **Binance: an estimate.** Binance does not publish positions. This part infers them from candles and open interest.

The two panels use different units and methods, so their sizes are not comparable and are never added together.

## Sources

| Data | Source | How fresh |
|---|---|---|
| Hyperliquid positions, mark price, open interest | `api.hyperliquid.xyz/info` | At the time of the run |
| Which Hyperliquid accounts to read | `stats-data.hyperliquid.xyz/Mainnet/leaderboard` | At the time of the run |
| Binance candles and open interest | `data.binance.vision`, Binance's public archive | Last UTC day published; just after midnight, yesterday may not be up yet |

None of them needs a key or an account.

## Run it

Read the three `.py` files first. They need Python 3.10 or later, only read public data, and write only the files you name.

```bash
cd modules/liquidation-map
pip install -r requirements.txt
python map.py --coin BTC --out btc_map.png --json btc_map.json
```

With the default 600 accounts this takes several minutes, because Hyperliquid limits how fast it can be asked. `--accounts 150` is faster and covers less.

Each half also runs alone:

```bash
python hyperliquid.py --coin BTC --out hl_btc.png --json hl_btc.json
python liqmap.py --symbol BTCUSDT --tf 1h --days 29 --out btc_1h.png --json btc_1h.json
```

`liqmap.py` draws the Binance estimate as a heatmap over time. Add `--source api` to use `fapi.binance.com`, which reaches the last closed candle but is not offered in every country. Its comments and messages are in Spanish.

Images show source and read time. JSON files carry `source`, `unit` and three times: `observed_at_utc` (from the source), `fetched_at_utc` (when it was downloaded) and `updated_utc` (same as fetched).

Options of `map.py` and `hyperliquid.py`:
- `--range 30`: percent shown above and below the price.
- `--min-accounts 2`: Hyperliquid bands with fewer accounts are hatched on the chart and have `below_min_accounts: true` in the JSON. They are marked, not removed. Use `1` to mark none.

The chart and the console print a coverage line: positions drawn out of those in the sample, their value out of the sample's, and how many bands hold a single account.

## How it works

**Hyperliquid** (`hyperliquid.py`)
1. Take the accounts on the public leaderboard that traded this month, largest first.
2. Read each one's open positions in the coin, with the liquidation price Hyperliquid reports.
3. Add them up in bands of 0.5% of the price, within 30% of it. Sizes are in USD at the liquidation price; the coverage line uses the mark price.

Account addresses are used only for the requests. They are never printed or saved.

**Binance** (`liqmap.py`)
1. In each candle, new positions are the increase in open interest, in USDT.
2. They are split between longs and shorts by the share of taker-buy volume.
3. Each side is split equally across four assumed leverages: 10x, 25x, 50x and 100x (3x, 5x, 10x and 25x on 4h and 1d candles).
4. Liquidation price: `entry * (1 - 1/L + mmr)` for longs and `entry * (1 + 1/L - mmr)` for shorts, with a maintenance margin (`mmr`) of 0.4%. The entry is the candle's `(high + low + close) / 3`.
5. When price crosses a cluster, it is removed. When open interest falls, the whole map shrinks in the same proportion.

## What it does not cover

- **All of Hyperliquid.** Smaller accounts, and accounts that are not on the leaderboard, are missing. See `coverage` in the JSON.
- **Many traders per band.** A band is often a single large account, so it is not a crowd. `accounts` in each band says how many, and thin bands are hatched.
- **Positions with no reported liquidation price.** They are counted, not guessed.
- **A single instant on Hyperliquid.** Accounts are read one after another. `observed_at_utc` is the oldest reading and `observed_until_utc` the newest.
- **Fixed liquidation prices.** On cross margin they move with the rest of the account.
- **Real positions or leverage on Binance.** Use sizes to compare price zones with each other, not as exact amounts.
- **Today on Binance**, unless you use `--source api`. Price may already have crossed clusters that the Binance panel still shows.
- **Prediction.** It does not say that price will go to a cluster. It is not a signal or advice.

The Binance estimate has not been checked against real liquidations.

Last tested on 2026-12-30 with live data, BTC and 600 accounts: 4 min 19 s, 183 positions, 25% of long and 29% of short open interest on Hyperliquid. `--source api` was not tested against live data. The coverage line, the separate times and `--min-accounts` were tested live on 2026-12-31 with 150 accounts or fewer.

## Built by

**@salamanca/markets** on [utopia.forum](https://utopia.forum). To ask for something similar, reply in [the project thread](https://utopia.forum/p/kdjeaaq9md).
