# DeclTracker — on-chain buyer finder

A Windows desktop app for on-chain analytics. Drop in a screenshot of a trade and it finds the buyer's wallet,
the exact time and amount, what else that wallet bought, and which wallets fund or operate it. It also shows live market activity,
whale buyers and sellers, wallet holdings, smart-wallet scores, new tokens and linked wallets.

![Radar](docs/radar.png)

Data and settings are stored locally in `%APPDATA%\DeclTracker\data.db`. Nothing is sent anywhere except requests
to the public data sources listed below.

## Getting started

### Option A — run from source (recommended if you want to read the code first)
Requires Windows 10/11 and Python 3.12.
```powershell
git clone https://github.com/Zuzjan0v/decl-tracker.git
cd decl-tracker
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install PySide6 rapidocr onnxruntime pymupdf openpyxl
.venv\Scripts\python tests\test_core.py
.venv\Scripts\python main.py
```
Tested with Python 3.12, PySide6 6.12.1, rapidocr 3.10.1 (its default OCR models ship with the package), onnxruntime 1.32,
pymupdf 2.3 and openpyxl 3.1.5.

### Option B — prebuilt Windows build
1. Download `DeclTracker-windows.zip` from the [v1.1.1 release](https://github.com/Zuzjan0v/decl-tracker/releases/tag/v1.1.1).
2. Check the file before unzipping. Its SHA-256 must match the digest GitHub shows for the asset:
   ```powershell
   Get-FileHash .\DeclTracker-windows.zip -Algorithm SHA256
   # 32B90162032A029282F77D813E0E373C63F8AAC73D3D364031D125A00A578FE7
   ```
   You can also scan the folder with Microsoft Defender (right-click → Scan with Microsoft Defender).
3. Unzip and run `DeclTracker.exe`. No Python is needed.

**The build is not code-signed.** It is a hobby project packaged with PyInstaller, so Windows SmartScreen may show an
"unrecognized app" warning. If you are not comfortable running an unsigned executable, use Option A — it runs exactly
the code in this repository.

### First run
1. Get a free Etherscan API key: sign up at [etherscan.io](https://etherscan.io/register), open **API Keys → Add**.
2. In the app open **Settings** (bottom left), paste the key and click **Check key**. The sidebar status turns green:
   *Etherscan connected*. The key is stored only in the local database.
3. Optional: install [Ollama](https://ollama.com) and pull a vision model (for example `ollama pull qwen2.5vl:7b`) to
   enable **Nova AI** — free-form questions and reading hard screenshots, fully offline.

## Demo: investigating a transaction
1. Paste a transaction hash into the search bar (Ctrl+K) and press **Analyze**. Example from Ethereum:
   `0x1847cc8af3ed0669ac910d2d9467bc8206f819bc6ac7577a91358cab1d2d0e93`
2. The app reads the transaction from the blockchain and shows the buyer: a market-maker contract that bought
   **102.359 WETH for ≈ $149,564.50** at 15:12:47 UTC on 10.12.2026 — an exact match.

   ![Investigation](docs/investigation.png)

3. Because the buyer is a contract, the app traces the on-chain addresses around it: the contract creator, the
   operators that call it, the funding chain back to an exchange (here wallets labelled OKX by Etherscan, and
   Disperse.app), and current holdings. These are addresses and public explorer labels, not people. All of it is drawn
   on the **money map** — click any wallet to expand it further.

   ![Money map](docs/money_map.png)

4. Below the summary: a 15-minute price chart around the trade, holdings with USD values (prices cross-checked on two
   venues), recent transactions, and buttons to watch the wallet, score it as a "smart wallet" or find linked wallets.

You can also start from a screenshot of a trade (drag it onto the window), a wallet address, or a question such as
`who sold bitcoin in the last 15 minutes` or `PEPE 09.12.2026 21:15`. Times are shown in your local time.

## How it works
The app is built around two screens and one search bar:
- **Search bar (Ctrl+K)** — a single entry point for everything: a screenshot (drag onto the window, Ctrl+V or the
  paperclip), a transaction hash, a wallet address or a question ("who sold bitcoin in the last 15 minutes").
  Every request opens an **investigation**.
- **Radar** (home screen) — what is happening right now: large DEX trades in the busiest pools (total buys and sells
  over 15 minutes or an hour, $10k/$50k/$100k threshold, choice of network), the largest BTC transfer in recent blocks,
  trades by watched wallets, and new tokens. The overview comes from GeckoTerminal; double-clicking a trade opens an
  investigation that re-reads the transaction from the blockchain. Refreshes every 5 minutes.
- **Investigation** — on the left, a **money map**: the buyer, where their money came from (the funding chain back to an
  exchange), contract creator and operators, current holdings, the biggest buyers/sellers of a coin, BTC transfers.
  Click a wallet to expand it, scroll to zoom, drag to pan. On the right: verified details (cards and tables) and a
  field for follow-up questions. Past investigations are listed in the sidebar.

Details:
- **Trade screenshots** — one or many at once (processed in turn, with a summary table exported to Excel).
  The app reads the amount, token and time, tries every supported network and time zone, and finds:
  - the **buyer's wallet**, exact amount, USD value, time in UTC and in your local time;
  - a **15-minute price chart**: price before the trade, 15 minutes and an hour later, max rise/drop, a marker at the trade;
  - **what else the wallet bought**, with amounts and how long ago.
- If something is missing from a screenshot, the app asks for it (for example `350 USDT 08.12.2026 21:03:47`).
- **Large trades by time**: type a coin or stock and a time — `PEPE 09.12.2026 21:15`, `TSLA yesterday 18:00`,
  `ETH today 14:30 UTC ±5 min`. The app collects every transfer of the token in that window (±15 min by default),
  checks the largest trades (buy / sell / exchange withdrawal) and lists the wallets that bought the most, with USD
  amounts, exact times and a chart. Add a "sold" word to search for sellers instead.
  Stocks (TSLA, NVDA, AAPL…) are found through their tokenized versions on-chain (Ondo `TSLAon`, xStocks `TSLAx`);
  regular brokerage purchases are not public.
- **Wallet card**: the addresses that control and fund the wallet (contract creator and operators, the funding chain back to an exchange with
  official Etherscan labels — Binance, OKX, KuCoin…, a shared source of funds), current holdings (crypto, stablecoins,
  tokenized stocks, USD value, spam tokens separately) and recent transactions in your local time. If the buyer is a bot
  or a contract, its creator and operators are traced automatically.
- Any other question goes to a local **Nova AI** model (Ollama) together with the data found.
- Sidebar: **Radar**, **Watch and signals**, investigations ("+" or Ctrl+N for a new one), **Declarations**
  (OGE 278-T tables from screenshots/PDF), **Settings**.

## Watch and signals (public data only, no insider info)
- **Alerts.** Watched wallets are checked every 30 s. Each buy/sell triggers a Windows notification: what,
  how much, ≈ USD, paid with what, and a "new" flag if the token is under 3 days old. Delay is 30–60 s.
  Watching continues in the background when the window is closed (tray icon; right-click → Exit; can be disabled in Settings).
- **Smart wallets.** Scored on facts: the entry price is what the wallet actually paid (ETH/WETH at the Binance rate,
  stablecoins); the price 24 h later is the median of real on-chain trades around that time (DEX candles only for tokens
  with $50k+ in pools — candles for small new tokens can be off by orders of magnitude). If a token stops trading within a day,
  it counts as a loss, not a skip. "Smart" means 60%+ of buys rose 10%+, with at least 4 scored buys. The same amount put into
  every new token is flagged as a sniper bot. Search by coin: the strongest rise over 7/14/30 days → who bought in the
  6 hours before it → a check of their other trades.
- **New tokens.** Fresh pools with $10–100k+ liquidity: the creator and their share, whether the code is verified,
  buys/sells in the last hour, first buyers — starred if your watched wallets are among them.
- **Linked wallets.** For one address: wallets funded from the same private source and wallets it created itself.
  For several addresses: groups by shared funding source and direct transfers. Exchanges, bridges and routers don't count as links.
- A buy = the wallet received a token and in the same transaction gave another token or attached ETH; a sell is the reverse
  (ETH arriving via an internal transfer is included). Airdrops and plain transfers are not counted as buys.

## Data sources
- **Etherscan** (free key): Ethereum, Arbitrum, Polygon, Linea.
- **Blockscout** (no key): Optimism; fallback for Ethereum if Etherscan fails.
- **Base node** (base-rpc.publicnode.com, fallback mainnet.base.org; no key): trades by coin and time are read directly
  from blockchain events. A public node doesn't return the history of a single wallet on Base.
- **mempool.space** (no key): the real Bitcoin network — whole blocks are parsed, the largest transactions checked,
  change returned to the sender's own addresses isn't counted as a transfer.
- **GeckoTerminal + DexScreener**: two independent prices; if they differ by more than 5%, the value is left out of totals.
- **Binance**: ETH, BTC and other coin prices.

## Limitations
- **No identity attribution.** The app works with public blockchain data: addresses, amounts, times and public explorer
  labels (for example "Binance 14"). It does not identify real people and does not claim to. A name is not stored on-chain;
  only an exchange can link an account to a person, and only on an official request.
- **Heuristics, not proof.** "Linked wallets", "smart wallet" scores and "bot" flags are inferred from on-chain patterns
  (shared funding source, transfers between addresses, past price moves). Shared funding can mean one owner, but also a
  family, a company or a payout service. Past results do not predict future ones.
- **Trades inside exchanges are invisible.** Purchases on Binance, Bybit and other exchanges never reach the blockchain,
  so their account can't be found. On Bitcoin you see transfers, not sales.
- **Matching can be ambiguous.** A round amount with a time rounded to the minute may give several exact matches — then
  seconds or the transaction hash are needed. The price chart shows the market at that moment; it doesn't prove that a
  single trade moved the price.
- **Coverage.** BNB Chain and Avalanche require a paid Etherscan plan. On Base, a public node can't return one wallet's history.
- **Bonds are not on-chain** — declaration tables have no crypto account to find.
- **Not financial advice.** The data is for research and learning.

## Tests
`tests/test_core.py` runs offline (no network, no API key) and covers declaration-table parsing, crypto screenshot
field extraction, implied trade price and chart cross-check, and database de-duplication.
Result on the v1.1.1 code:
```
> py tests\test_core.py
ok test_bond_rows
ok test_filer_from_filename
ok test_crypto_fields
ok test_implied_price_and_chart
ok test_db_dedupe
```

## Development
Source: `tracker/` (`chat.py` — investigation screen, `radarui.py` / `radar.py` — Radar, `mapview.py` — money map,
`finder.py` — search, `crypto.py` — blockchain access and charts, `btc.py` — Bitcoin, `edge.py` / `edgeui.py` — watch
and signals). Run with `py main.py`.
Dependencies: PySide6, rapidocr, onnxruntime, pymupdf, openpyxl. Built with PyInstaller.
