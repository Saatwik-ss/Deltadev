# DeltaDesk

DeltaDesk combines the Indian markets terminal, read-only Upstox access, manual FYERS controls and a read-only research workspace. The Django service runs without OpenBB. Install the optional environment below for the OpenBB explorer, SDK, charts, API, CLI and MCP.

## Local research

Use Python 3.11.5 or a compatible later 3.11 release. Run these commands from this repository in PowerShell. The optional install is large. Build the OpenBB reference before starting Django, and rebuild after adding or removing extensions.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-research.txt
openbb-build
$env:DESK_DEV = '1'
$env:DESK_DEV_PORT = '8896'
python manage.py migrate
python workbench.py terminal
```

Open [DeltaDesk](http://127.0.0.1:8896/), select a stock in **Markets**, then open **Research**. The terminal starts in paper mode. Use `python workbench.py terminal` to serve both HTTP and WebSockets through Uvicorn and Django Channels. The launcher uses port 8896 by default. Open the exact loopback host and port shown, since the WebSocket validates the browser origin. Django's built-in WSGI development server cannot handle the live socket.

- **Backtest** compares the selected instrument with NIFTY 50 by default. Select another benchmark, change the strategy or edit the simulated costs, then run the test. Demo prices, dates, volume, open interest, earnings and option quotes are simulated. The demo uses consecutive calendar days. Connected mode requests daily broker history and drops today's bar before 15:30 IST. Coverage depends on the instrument and permissions.
- **Factors & events** shows signal scores, correlations, attribution and regime statistics. Enter events one per line such as `2025-06-10, Dividend`. You can also load calendar rows from the explorer. Review event dates and filter out unrelated companies first.
- **Portfolio** accepts 2–12 assets. Use Ctrl or Shift to select several. Enter relative market values and sector or asset group labels under Holdings & groups. The change column shows the target less the current weight. Positive trade values are purchases. These are research outputs only.
- **Options** reads the selected NIFTY or BANK NIFTY expiry. Choose a preset or edit signed quantities in the chain and price again. Demo mode uses a seven-day NIFTY chain. Use OpenBB for other underlyings and multi-expiry surfaces.
- **OpenBB** searches the installed catalog and builds forms from its declared fields. Try `technical.sma` with `@history` and chart enabled, or `extra.yahoo.historical` with `RELIANCE.NS,^NSEI` for a one-year adjusted price panel. Select **Use price history** to transfer results. Symbols follow each provider's conventions. Yahoo history accepts 6mo, 1y, 2y, 5y or 10y. Verify the latest bar is complete before running a study. With only one symbol the benchmark defaults to the same instrument.
- **Live signals** monitors NIFTY 50 and BANK NIFTY, records forward predictions, scores them after their target closes and reconciles today's broker executions. It requires a signed-in account. Demo mode leaves this view disconnected.
- **Journal** records each terminal paper fill and each distinct daily forecast in this tab's session storage, separated by broker grant or demo. It links to the account's live index records and executions. The existing Positions and Orders paper ledger remains in memory and clears on reload. Export and merge journal JSON to carry tab records between sessions. Restoring the journal does not restore positions or place orders. Do not merge unrelated accounts. Treat exports as private.

### Connect Upstox

Upstox is an optional, read-only broker for one configured account. It supports the watchlist, NSE and BSE cash markets, NSE derivatives, charts, depth, index options, holdings, positions, orders and today's fills. **Research → Live signals** uses the selected broker for NIFTY 50 and Bank Nifty ticks, closed candles, scoring and reconciliation. Paper fills stay local. The server rejects arming, previewing, sending or cancelling an order through Upstox even when FYERS trading is enabled.

1. Install `requirements.txt` and migrate as above. Upstox uses the main Python environment. Start the ASGI terminal with one worker and one replica. No separate FYERS SDK environment is needed for Upstox.
2. Register the exact redirect address shown under **Connect broker → Upstox** in your [Upstox OAuth app](https://upstox.com/developer/api-documentation/authentication/). For the default workbench it is `http://127.0.0.1:8896/oauth/callback`. Use your registered HTTPS origin for hosting.
3. Set `UPSTOX_CLIENT_ID` to the API key, `UPSTOX_CLIENT_SECRET` to the API secret and `UPSTOX_OWNER_ID` to the Upstox user ID returned by the [token API](https://upstox.com/developer/api-documentation/get-token/). Set these in the terminal server environment and restart it. Keep secrets out of the repository. Keep `LIVE_TRADING=disabled` for paper trading.
4. Select **Connect broker → Upstox → Continue to Upstox** and sign in with the broker. Disconnect before switching brokers. A new Upstox sign-in replaces the prior Upstox session. Sign in again after eight hours or the next 03:30 IST cutoff, whichever comes first. FYERS and Upstox forecasts use separate account identifiers.

**Transport and limits**

- The [Upstox V3 market feed](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/) uses one upstream socket shared across up to four tabs. The terminal uses binary LTPC subscriptions for the two indices and up to 21 extra symbols per tab, a maximum of 86 unique keys. Upstox documents two standard connections and up to 5,000 LTPC keys. Other applications also consume the account's allowance.
- Subscription changes send only additions and removals. The server forwards ticks immediately and coalesces pending updates for slow tabs. The browser paints on animation frames. There is no one-second REST price loop or guaranteed tick frequency. The socket handles ping/pong, reconnects with backoff and closes outside regular hours or after inactivity. The price feed is independent of candle and trade-book reads.
- The shared [Upstox REST budget](https://upstox.com/developer/api-documentation/rate-limiting/) limits this process to 8 reads per second, 120 per minute and 1,800 per rolling 30 minutes. A 429 pauses Upstox reads with the same countdown and automatic recovery used for FYERS. Historical and intraday candles are merged by start time. Prior sessions are cached for 30 minutes. Cached quotes and depth share a full quote request for identical symbol sets.
- Run `python manage.py test desk.test_upstox` for offline coverage. Set `DESK_TEST_BROKER=Upstox` when running `python live_check.py` against the demo to simulate Upstox data in Chrome.

### Live FYERS research

Use the Django environment from the setup above or install `requirements.txt` for the native terminal alone. The FYERS SDK pins dependencies that conflict with the web app. Install it in a second environment from the repository root, then migrate using the main environment.

```powershell
python -m venv .venv-feed
.\.venv-feed\Scripts\python.exe -m pip install -r requirements-feed.txt
.\.venv\Scripts\python.exe manage.py migrate
```

On Linux use `.venv-feed/bin/python` and `.venv/bin/python`. Set `FYERS_FEED_PYTHON` to an absolute executable path for a custom feed environment. The [FYERS data socket](https://fyers.in/api-docs/v3/api/websockets/data-socket/overview/) runs in an isolated SDK process for each connected grant. The ASGI process forwards ticks over `/ws/terminal`. Tabs sharing a grant reuse its subscription and research calculation. Use one ASGI worker because the feed registry is in memory. Multiple workers or replicas can open duplicate subscriptions.

1. Configure [FYERS authorization](#2-choose-a-fyers-app) on an approved origin. For one owner, use `FYERS_MODE=personal`, `FYERS_OWNER_ID`, `FYERS_CLIENT_ID` and `FYERS_APP_SECRET` in the server environment. Register the exact callback displayed under Settings. Keep secrets out of source control and use stable, separate `DJANGO_SECRET_KEY` and `BROKER_ENCRYPTION_KEY` values for continuity across restarts. Development defaults generate new keys on restart.
2. Keep `LIVE_TRADING=disabled`. Use **Connect broker → FYERS** and sign in through FYERS. The monitor needs market data, history and permission to read executions. It never arms trading or sends, changes or cancels orders. Missing trade-book access is reported separately from price data. No broker keys go to the Research UI.
3. Open **Research → Live signals**. The selected chart and paper positions receive ticks after sign-in. Opening Research also starts index predictions and reconciliation. Quotes and open paper points change as ticks arrive. The server pushes the full ledger about every 15 seconds, more often near a new minute or while waiting for data, and every 30 seconds outside regular hours. **Pause monitoring** pauses research for this tab. Market prices continue streaming for the chart and paper positions. Switching views keeps research active until paused. Closing all tabs stops the research loop. Missing decisions are never generated retrospectively.
4. Use **CSV** for the displayed forecasts, **Export fills CSV** for today's executions and **Save JSON** for both indices, outcomes, statistics and fills. These files contain private financial records. The monitor shows the most recent 120 decisions across the two indices. Run `python manage.py prune_sessions` daily to purge expired sessions and monitor records older than 30 days. Sign-out removes the grant. Reconnecting the same FYERS account restores its retained monitor history.

#### WebSocket behavior and deployment

- The browser uses one same-origin connection per signed-in tab. The server checks the host, origin, session and grant. Only instrument subscriptions and report refreshes are accepted. FYERS credentials remain server-side. Each tab watches both indices, the selected chart and up to 20 open paper instruments, with a limit of four tabs per grant. A slow tab receives the latest pending mark per symbol. Tick timing depends on FYERS and the network. See [FYERS pricing](https://support.fyers.in/portal/en/kb/articles/does-fyers-charge-any-subscription-fees-for-trading-api) and [subscription limits](https://support.fyers.in/portal/en/kb/articles/what-are-the-fyers-api-rate-limits-for-standard-and-prime-plans).
- The server rechecks the session and sends a heartbeat every ten seconds. The client reconnects after 25 seconds without a heartbeat, backs off on repeated failures and restores its subscriptions. Index calls are hidden after ten seconds without a fresh mark. Sign-out revokes the stream. The SDK process stops on expiry or after approximately 75 seconds of inactivity. The existing REST snapshots still supply watchlist data, quote details, history, depth, option chains, account records and fallback prices. Manual order checks remain independent.
- On a hosted service, enable WebSocket upgrades for `/ws/terminal` on the same HTTPS host. Preserve the original host and origin, forward the HTTPS scheme through a trusted proxy and allow idle connections longer than the heartbeat interval. Install the feed environment during build. After migration and static file collection, start the ASGI service with the following command in a POSIX shell.

```sh
python -m uvicorn desk.asgi:application --host 0.0.0.0 --port "$PORT" --workers 1 --ws websockets-sansio --ws-max-size 4096 --lifespan off --no-access-log
```

#### FYERS request limits and recovery

- Fresh WebSocket prices drive the selected chart, paper positions, live signals and watchlist. Both indices are always subscribed. Each tab assigns its 21 additional slots to the selected symbol and open paper positions first, then to visible watchlist entries. The market view checks for missing data every five seconds after the previous cycle completes. It batches up to 50 quotes, normally refreshing REST details for streamed symbols every two minutes. With no ticks, the selected quote becomes eligible after 12 seconds and other watchlist quotes after 19 seconds. Depth or the active option chain refreshes about every 15 seconds and chart history about once a minute.
- One ASGI process shares read budgets across tabs, views and research jobs for each FYERS account. DeltaDesk reserves headroom below the [FYERS Standard plan limits](https://support.fyers.in/portal/en/kb/articles/what-are-the-fyers-api-rate-limits-for-standard-and-prime-plans). Market data allows 4 reads per second, 45 per minute and 4,800 per IST day. Account reads allow 8, 160 and 90,000 respectively. Instrument directories have a separate shared budget. The counters and in-flight requests live in memory and reset on restart. Keep one worker and one replica. Requests from other applications still count toward the broker's own limits.
- Identical simultaneous reads share one request. Successful snapshots have short lifetimes of 8 seconds for quotes, 12 for depth, 15 for options and 45 for historical bars. One-minute history expires after 8 seconds or at the next decision boundary. Cached quotes retain their original receipt time.
- On HTTP 429 the affected group waits 5, 10, 20, 40, 80 and then 120 seconds on successive failures, or longer if FYERS specifies a longer wait. Local limits wait for capacity. The banner shows the remaining time. One read tests recovery after broker throttling. Active reads resume automatically. The app never retries order submissions or cancellations, and manual order checks bypass the snapshot cache.
- During a market data cooldown, last-known prices remain visible with **Stale** labels unless fresh ticks are available. Outside a cooldown a REST quote ages out after 25 seconds. Ticks older than ten seconds cannot drive new signals. Stale prices cannot be used for new paper fills or open paper P&L. Run `python live_check.py` against the demo to exercise the countdown, recovery and live tick handling with simulated data.

#### Live signal and reconciliation methodology

- **Timing.** The elapsed time is measured against the exchange feed timestamp. The model uses weekdays from 09:15 to 15:30 IST without a separate holiday or special-session calendar. It requires a tick from the current minute no more than ten seconds old, a completed previous bar and a decision in the first 30 seconds of the minute. The earliest call is 09:36 and the last is 15:25. A data gap, stale tick or missing feed can suppress a decision. A quote or imported series never substitutes for a missing live tick.
- **Estimation.** Each index has a separate ridge regression (`ridge-5m-v1`). The input is up to 1,200 completed one-minute closes from the last seven calendar days plus today. Features are one-, five- and twenty-minute returns, twenty-return volatility and deviation from the 21-close mean. Both feature and five-minute training windows must be contiguous within a session. At least 60 completed labels are required. Center and scale on training rows, clip standardized features to ±5 and solve with coefficient penalty 20. Rebase the estimated target level to the entry tick. Moves above +1 basis point are Up, below −1 are Down, otherwise Flat. This is a research estimate without a guarantee of predictive value.
- **Settlement.** A decision made at 11:00:06 targets 11:05:00. [FYERS timestamps candles at the start](https://support.fyers.in/portal/en/kb/articles/does-the-timestamp-in-the-history-api-for-each-candle-indicate-its-start-time), so the observation is the close of the 11:04 bar after 11:05:02. Only an exact match is accepted. Missing closes stay pending and are retried on subsequent updates for up to seven days. Once recorded, the result is final. The 30-day hit rate divides correctly signed moves by settled directional calls. An unchanged price misses. Flat and unresolved calls are excluded. The chart accumulates hits within the recent sample. Gross paper points use one virtual unit per call and can overlap. They exclude fees and slippage and do not measure executable portfolio returns.
- **Broker fills.** [FYERS trade book](https://fyers.in/api-docs/v3/api/trading/trade-book/get-trades/) reads are throttled to about 30 seconds during regular hours and five minutes otherwise. The service deduplicates partial fills by exchange, order, trade and symbol. It stores an encrypted daily snapshot and matches opposing quantities FIFO within each contract and product. Gross realized P&L and net quantity cover today's fills only. Overnight inventory and fees are excluded. Signed slippage in basis points is buy/sell sign × (fill / reviewed limit − 1) × 10,000 for known DeltaDesk submissions. Other fills show a blank. A derivative fill can show the latest earlier index call still within its horizon for context. Derivative prices never determine index accuracy. If a read fails, the last successful book stays visible with a warning.
- **Daily journal.** Every five minutes while monitoring, the tab checks pending FYERS daily forecasts against the next available completed daily candle, including today's close from 15:31 IST. It checks up to 20 symbols per batch. Simulated and imported studies stay separate. The connected account's intraday monitor records live on the server.

### Data, providers and research exports

The local explorer reads OpenBB's generated reference. Its contents depend on the extensions and their versions. In the tested environment it exposed 1,084 OpenBB commands and 38 additional feeds or calculations. Access depends on provider credentials, entitlements, licensing, coverage and rate limits. A missing provider, denied request or empty result is surfaced directly. FYERS data never substitutes for it.

The standard OpenBB install includes BLS, Cboe, CFTC, Deribit, ECB, Fama–French, Federal Reserve, FINRA, FRED, Government US, IMF, JODI, Nasdaq, OECD, SEC, TMX and US EIA. Set provider environment variables such as `FRED_API_KEY`, `BLS_API_KEY`, `CONGRESS_GOV_API_KEY` and `EIA_API_KEY` in the local process or use OpenBB's per-user settings. The additional FMP adapter reads `FMP_API_KEY` from the environment. Keep secrets outside the repository. The SDK reads its own layered `openbb.toml`, credentials, logging and entry points. Only install trusted extensions. The Django explorer requires development mode and a loopback client. Never put the development server behind a public proxy. The hosted service retains the native analysis tools without exposing local provider credentials.

| Area | Where to start |
| --- | --- |
| Fundamentals and estimates | `equity.fundamental`, `equity.estimates`, `equity.compare`, `sec` for financials, MD&A, segment revenue, compensation, filings and company facts. `extra.fmp` adds reported statements, revenue splits, headcount, ESG disclosures, transcripts, forward estimates, peer and sector data. `extra.yahoo` includes forward P/E and trailing dividend yield. |
| Ownership and discovery | `equity.ownership`, `equity.shorts`, `equity.darkpool.otc`, `equity.screener`, `equity.calendar`, `extra.finra.short_volume`, `extra.fmp` congressional trades, Yahoo holders, share statistics, corporate events and [predefined Yahoo screens](https://ranaroussi.github.io/yfinance/reference/api/yfinance.screen.html). |
| Macro and rates | `economy`, `economy.shipping`, `imf.portwatch`, `bls`, `fred`, `federal_reserve`, `fixedincome`, `ustreasury` and `finra.fixedincome`. Use `extra.model.svensson_curve` with at least six distinct positive tenors and corresponding yields. |
| Funds and indices | `etf` for search, history, holdings, N-PORT, country, sector and equity exposures. `index` for snapshots, price histories, sectors and constituents. |
| Derivatives | `derivatives.futures`, `derivatives.options`, `cboe.options`, `deribit.options`. Run a chain and pass `@last` to a compatible surface command. Yahoo unusual activity filters contracts with volume of at least 100 and at least twice positive OI. This is a screening rule. |
| Commodities, FX and crypto | `commodity`, `usda`, `eia`, `jodi`, `currency`, `crypto`, `extra.fmp.fx_snapshot` and `extra.fmp.crypto_search`. |
| Studies | `technical` includes overlays, channels, oscillators, volatility estimators, rotation, multi-symbol tools and signal detectors. `quantitative` includes performance ratios, rolling statistics, CAPM and factor tools. `econometrics` includes panel and OLS models, GARCH, unit-root, cointegration, causality and diagnostic tests. |
| News | `news.rss_providers`, `news.rss_feeds`, `news.rss` with optional article-body extraction, `news.company` and `extra.fmp.world_news`. View records as text, including any Markdown supplied by OpenBB. |

Some datasets need user-supplied observations. In `extra.model`, paste a JSON array into **data**. `top_retail` ranks supplied `symbol,buys,sells` rows by net purchases. `dark_pool_prints` ranks licensed off-exchange prints by `price × size` and filters by symbol. `sp500_multiples` divides aggregate market cap by total earnings, revenue and book value for supplied constituents. The caller supplies membership and comparable statement dates. These tools do not include a live retail or dark-pool feed or an official S&P valuation series. For `svensson_curve` use `tenor` in years and `yield` in a consistent unit. The fitted grid spans the observed tenors.

Use `@history` in a dataset field for daily observations, `@last` for the preceding result in the same explorer session, or paste JSON in the exact schema expected by the selected command. For regressions and panels provide all required dependent, explanatory, time and entity fields. The explorer renders returned Plotly figures in a separate frame and offers a numeric plot for tabular results. Only the first 500 rows are rendered. Exports include the full result. Settings, arbitrary URL/file parameters and download commands are excluded from the web adapter. Use the local SDK directly for capabilities outside that boundary.

**CSV input** uses a simple unquoted comma-separated file, one row per symbol per session, ISO dates and no thousands separators. Provide at least 81 common dates. Open and close must be positive. High, low, volume, OI and point-in-time EPS are optional for the backtester. Some indicators require all OHLCV fields. Use a consistent adjustment convention and avoid filling history with today's EPS. Prices in different currencies need conversion before comparison. Research requests are capped at 2 MiB and 3,000 daily bars per instrument.

```csv
symbol,date,open,high,low,close,volume,oi,eps
ABC,2025-01-02,100,103,99,102,24000,,4.1
INDEX,2025-01-02,22000,22300,21950,22100,100000,,
```

**Save JSON** preserves the original inputs, data source, parameters and results for native studies. The Backtest and Portfolio views can reload price snapshots through Imported data. CSV saves the active ledger, attribution, target weights, chain, journal or explorer results. Export filtered watchlist includes the current market filter and available marks. Spreadsheet exports prefix formula-like text for safety. Use JSON to reproduce calculations. The following commands replay the same functions through the SDK and open the [example notebook](examples/research.ipynb).

```powershell
python workbench.py replay .\deltadesk-strategy.json
python -m pip install jupyterlab
python workbench.py lab
```

### Methodology

1. **Alignment and labels.** Intersect session dates across the required series and sort chronologically. Use 20 initial observations for features. At close t, forecast the next common session's open-to-close return. Train first after 61 closes on 40 completed labels and refit every 20 sessions on all prior labels available at the decision close. The same schedule runs on the final bar. No random train/test shuffle. See [time-ordered evaluation](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html). Changing the sample start changes the refit calendar. Repeated parameter tuning on the same sample can overfit.
2. **Factors and signals.** Momentum is the 20-session return divided by 20-day realized risk. Reversal negates the five-session return and scales by five-day risk. Low volatility compares 20- and up-to-60-session daily volatility. Volume and OI compare current levels with the preceding 20 sessions and use the latest return sign. Value is ten times earnings yield. Scores are clipped to ±4. Missing inputs receive zero. Ridge centers and scales within each training window, multiplies by the selected weights and fits an unpenalized intercept with penalty 10 on coefficients. The threshold is a symmetric dead band in basis points. The weighted blend uses the sign of the weighted score. Momentum, reversal and the 5/20 SMA crossover are fixed alternatives. Negative weights reverse a blend input. In ridge the fitted coefficient can change sign, so weights primarily control feature scaling and shrinkage.
3. **Attribution and regimes.** IC is the full-sample Pearson correlation of each available score with the next return. Ridge contributions plus the intercept equal the raw forecast. On executed trades the notional-weighted contributions, intercept, prediction residual and negative costs sum to net P&L. This accounting decomposition cannot establish causation. High volatility means 20-session volatility exceeds 1.4 times trailing volatility. Otherwise normalized momentum above +1 or below −1 indicates a trend. Other sessions are sideways. The event study uses the first common session on or after a date, measures from the prior close through days 0, 1 and 5, and subtracts the benchmark move. Missing or future windows remain blank.
4. **Execution.** Only Up enters a whole-unit long at the next open, using affordable capital including fees. Exit at that close. Down and Flat stay in cash. Apply adverse slippage at each fill and proportional brokerage and taxes on each side. Defaults of 1, 1 and 2 basis points for brokerage, taxes and slippage are illustrative. Replace them with the relevant expense assumptions. No borrowing, margin, liquidity, exchange lots, partial fills, corporate action processing, holidays or market impact beyond the entered assumptions. The reference is frictionless close-to-close buy-and-hold, which includes overnight exposure. Index trades are hypothetical. No research result arms or submits a broker order.
5. **Performance.** Compound daily returns including cash sessions. Use 252 sessions per year, sample standard deviation for Sharpe, zero-target downside RMS for strategy Sortino, positive excess divided by absolute negative excess for Omega, and running-peak drawdown. Profit factor divides gross winning P&L by gross losing magnitude after modeled costs. Win rate counts profitable executed trades. Direction accuracy covers all non-flat calls, including Down. Undefined ratios display a dash. The strategy cash rate is zero. Estimates are experimental and do not demonstrate future performance.
6. **Portfolio.** Long-only weights sum to one. Use historical arithmetic means and sample covariance with SLSQP for maximum Sharpe or minimum variance. Equal weights provide a baseline. The annual cash rate adjusts excess returns. Target weights, correlation and component variance shares use the full panel. Historical rebalancing begins after 60 returns, estimates weights on expanding prior data, allows fractional weights to drift between rebalances and excludes costs. Historical 95% one-session VaR is the 95th percentile of losses. CVaR averages losses at or above that cutoff.
7. **Options.** Solve the European Black–Scholes price for implied volatility by bisection up to 500% annualized with continuous interest, zero dividends and a 365-day year. Unsolvable quotes remain blank. Delta and gamma measure spot sensitivity, theta is per calendar day and vega per one percentage point. See [OIC on option sensitivities](https://www.optionseducation.org/advancedconcepts/understanding-options-greeks). PCR uses put OI divided by call OI. Max pain minimizes OI-weighted intrinsic payout over loaded strikes only. Expiry P&L uses signed intrinsic value less premium per unit before fees and lot multipliers.
8. **Journal.** Paper fills use the review price with no simulated friction. Journal slippage measures adverse difference from the available quote at fill, in basis points. Opposing fills match FIFO for journal returns. The positions screen continues to use average cost. In addition to automatic FYERS scoring, you can rerun a forecast on matching history with the next completed bar or reconcile manually. The daily comparison uses user-entered long entry, exit and unit costs against the modeled per-unit execution for the same session. The live monitor reconciles broker fills separately. Simulated or retrospectively imported observations are not evidence of forward performance.

### OpenBB tools and verification

The optional package registers `obb.deltadesk.backtest`, `portfolio` and `options` via `openbb_core_extension`. Each accepts `payload=snapshot["input"]` from a native export and returns an OBBject. Use `.to_dataframe()` for rows and `.extra` for the report. The same extension appears in the OpenBB FastAPI, CLI and MCP surfaces. None exposes Django's trading functions. Run each service separately and keep it local.

```powershell
python workbench.py api --host 127.0.0.1 --port 6900
python workbench.py mcp --transport stdio --tool-discovery
python workbench.py cli -i
python workbench.py cli --batch
python workbench.py cli --generate-spec --server http://127.0.0.1:6900 --output local.spec
python workbench.py cli --spec local.spec --describe deltadesk.backtest
python workbench.py api --spec local.spec
```

OpenBB supplies the Workspace widgets builder, middleware hooks, CLI JSON and NDJSON modes, extension generation, API specification proxy, and MCP discovery, pipelines, prompts and skills. Use `python workbench.py cli --help` and `python workbench.py mcp --help` for version-specific flags, including HTTP and SSE transports. Review local authentication and logging before using sensitive data.

For the optional upstream resources set `OPENBB_SOURCE` to an existing OpenBB checkout. It defaults to `~/Downloads/OpenBB-develop`. The commands below launch the original resources from that directory. The Tauri/React desktop launcher owns its own Miniforge/Conda environments and service settings. Install the DeltaDesk extension in the environment it manages if you want those commands there. The desktop source needs Rust, Node, OpenSSL and its npm dependencies. Streamlit, JupyterLab and Apache Beam have separate dependencies listed in the checkout. Use isolated environments for those samples. The desktop and example projects are external to this repository.

```powershell
python workbench.py desktop
python workbench.py examples
python workbench.py news
python workbench.py beam
```

For local verification run `python manage.py test` and `python openbb_check.py` in development mode. With the separate SDK installed, the Django suite exercises socket callbacks and subscription changes with a synthetic transport. For browser tests, install Playwright and Chrome, run the demo with live trading disabled, and run `python browser_check.py`, `python research_check.py` and `python live_check.py` with the same `DESK_DEV_PORT`. The live check simulates browser socket messages and disconnects. Run `python socket_check.py` from the Django environment with Playwright installed to exercise a real loopback WebSocket through Chrome, Uvicorn and Channels. It uses a temporary database and synthetic broker data. No test requires FYERS credentials.

## DeltaDesk on Render

The [Blueprint](render.yaml) describes the existing free Python web service in Singapore. It runs a single Uvicorn worker from the repository root. PostgreSQL is supplied separately through `DATABASE_URL`. All environment values stay in Render.

## 1. Deploy and verify the service

1. For the existing service, deploy the connected branch and set **Settings → Health Checks → Health Check Path** to `/readyz` after the route is live. Services managed manually need this setting in the dashboard even when the repository includes a Blueprint.
2. For a fresh installation, configure PostgreSQL and run `python manage.py migrate` against the intended database before first use. Start with `FYERS_MODE=off` and `LIVE_TRADING=off`. Keep local environments, credentials and private data out of source control.
3. Check `/readyz` for an HTTP 200 from Django, then `/healthz` for database connectivity. Open the homepage in a fresh browser session and confirm `/api/status` shows no connection. Verify stock search, the chart and the paper ledger.
4. Keep `DJANGO_SECRET_KEY` and `BROKER_ENCRYPTION_KEY` private, stable, backed up securely and different. Do not regenerate these values on routine deploys. The second key protects application credentials, broker tokens and stable account identifiers. Changing it requires planned re-encryption and migration of account history. Loss of the key prevents recovery of stored credentials.
5. For a custom domain, configure TLS and set `DESK_DOMAIN` to the exact hostname without scheme, slash or port. Use a single canonical host. HTTPS, host checks, session cookies, OAuth and CSRF all depend on that hostname.

### Waking from idle

[Render Free](https://render.com/docs/free#spinning-down-on-idle) sleeps after 15 minutes without inbound traffic. A new visit can take about a minute. The [HTTP probe](https://render.com/docs/health-checks) checks Django without opening a database connection on every probe. Use `/healthz` separately to diagnose database problems.

After a successful visit on `*.onrender.com`, browsers supporting service workers can retry a plain `GET /` navigation on 502 or 504. The worker waits a total of at most 60 seconds between retries and never stores responses. It leaves API requests, query strings, OAuth callbacks and order actions alone. Run `node --test tests/wake.test.cjs` for the retry tests.

For a cold-start check, close active terminal tabs and wait for shutdown in Render's logs. Open the homepage first, then check both probes. If a gateway error persists, record the request ID and time and compare them with the Uvicorn startup messages in Render.

## 2. Choose a FYERS app

For a website serving multiple clients, use the [FYERS third-party application process](https://fyers.in/api-docs/v3/getting-started/create-an-app/third-party-app/). Obtain relevant approvals and market data permissions before opening access. Review [FYERS API terms](https://fyers.in/terms-and-conditions-api). A personal app is for its owner's use. Do not solicit customers' passwords, app secrets, PINs or TOTP seeds, redistribute quote feeds, or route these prices into another broker. The app does not post to other brokers.

Set the exact registered redirect URI to `https://YOUR-HOST/oauth/callback`, without a trailing slash. Enable profile and the approved market data and transaction scopes required for each feature. Confirm with FYERS which app configuration supports those permissions. Follow the [OAuth guide](https://fyers.in/api-docs/v3/api/authentication/third-party-app/). FYERS handles client sign-in. Each visitor grants their own session and can disconnect under Settings. No real quotes are public. The account is identified using the profile returned by FYERS after exchanging the one-time code. Each authorization expires locally after eight hours or earlier if the broker revokes it. Reconnect when needed.

Select **one** of the following ways to configure the app. Use Render's environment settings, never source control.

- **Render secrets.** Set `FYERS_CLIENT_ID` to the full app ID and `FYERS_APP_SECRET` to the registered app secret. This avoids enabling web configuration.
- **Owner web form.** In Render Shell run `python manage.py createsuperuser`. Choose a strong unique password. Generate a random base32 TOTP seed in a trusted password manager, enroll your authenticator and set `OWNER_TOTP_SECRET` in Render. Open Settings → Owner · FYERS application keys and enter the owner username, password, current six-digit code, app ID and app secret. The site encrypts the app credentials in PostgreSQL using AES-GCM. Five owner attempts are allowed per 15-minute bucket. Disable the form after setup by removing `OWNER_TOTP_SECRET`. Saved app settings override environment app keys and replacing them invalidates existing grants. No Django admin site is exposed.

For an approved public app, set `FYERS_MODE=partner`. For a private single-user deployment, set `FYERS_MODE=personal` and `FYERS_OWNER_ID` to the owner's exact FYERS profile ID. Other accounts will be refused. The default `off` disables FYERS access. Review the environment values in Render on every Blueprint sync. Restart or redeploy after changes.

## 3. Validate account data before trading

Use Connect broker → FYERS. Compare the account suffix and displayed values with FYERS. Search the NSE cash, BSE cash and NSE derivatives directories by name or symbol. Search selects the instrument and adds it to a 20-symbol session watchlist. Only instruments supplied by the FYERS directories are available. Some instruments have no depth or intraday trading permissions. The Nifty and Bank Nifty option chains show nearby strikes and expiries. See [FYERS request limits and recovery](#fyers-request-limits-and-recovery) for refresh timing. A REST receipt timestamp records when DeltaDesk received the snapshot. Trades may have occurred earlier.

Test separate users in separate browser profiles. Check account views, order status, manual disconnection, expired tokens and permission failures. Paper orders stay in memory and clear on reload. Paper prices exclude fees, slippage, liquidity and margin. If a subscription, throttle or network failure pauses updates, select the instrument again or reconnect.

## 4. Live mode is a separate release decision

Do not enable it until the service, authorization, FYERS app, IP registration and exchange requirements have been reviewed and verified. Check [Render outbound IPs](https://render.com/docs/outbound-ip-addresses). Shared address ranges cannot be assumed to be the registered static trading address. Arrange an approved egress configuration and confirm it with FYERS. The Blueprint does not buy a dedicated IP. Keep the broker's own terminal accessible. Use a staging environment and authorized broker testing before production.

All four limits are required positive integers supplied through Render. Each applies independently to each FYERS identity.

| Setting | Meaning |
| --- | --- |
| MAX_UNITS | Maximum underlying units per order, including the lot multiplier |
| MAX_VALUE | Maximum limit price times quantity in INR. For options this is premium |
| MAX_ORDERS | Maximum submission attempts per IST day |
| MAX_LOSS | Guard using negative total reported positions P&L in INR |

Only after verification set `LIVE_TRADING=enabled`. The browser starts in paper mode. Under Settings type LIVE to unlock for ten minutes. Review the symbol, side, quantity and price and type SEND to submit a manual intraday DAY limit order. The server checks the current lot, tick, trading window, limits, recent reported trade time, order book and 2% price collar. Reviews expire after 30 seconds. Order changes require a fresh review. The service records an attempt before sending, enforces a five-second cooldown and blocks further attempts that day on an unknown response. Check the broker order book directly before taking further action. Acceptance is not a fill.

Only today's submitted orders from this service are eligible for cancellation in the active live Orders view. Returning to paper, disabling the service or disconnecting does not cancel orders or close positions. The checks may block exits. Use FYERS directly to manage risk if a guard triggers, a request times out, or there is any discrepancy. The order value is not a maximum loss estimate. There is no suitability check, portfolio margin model, automatic exit, uncovered option protection or independent holiday calendar.

## Operations and verification

- Before public launch, arrange security review, privacy notice and consent, data retention and incident procedures, rate limits at the edge, alerts and encrypted backup restoration tests. Restrict Render access and enable MFA. Keep access logs, request analytics and error reporting from capturing OAuth callback queries, authorization headers or request bodies.
- Run `python manage.py prune_sessions` daily in Render Shell or a scheduled job with the same database and secret configuration. Expired grants are refused even before cleanup. The command removes expired encrypted grants, sessions, rate-limit counters and old unused reviews. It retains order attempts for reconciliation. Set an appropriate retention policy for these records.
- Validate a production configuration with `python manage.py check --deploy`. The browser HSTS preload opt-in is deliberately off. Render terminates TLS. Never use the development server in production.
- The tests use isolated synthetic broker responses. They do not certify live execution or compliance. Run them on a developer machine using Python 3.11 and the commands below. Use a separate test database and never point test tooling at the live service.

```powershell
cd hosted
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:DESK_DEV = '1'
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
$env:DESK_DEV_PORT = '8877'
.\.venv\Scripts\python.exe workbench.py terminal
```

Open [the local preview](http://127.0.0.1:8877/). The optional `python browser_check.py` smoke test requires Playwright and Chrome in a separate development environment. Development uses SQLite, ephemeral secrets and disabled live orders. Render uses PostgreSQL. The two databases must remain separate.
