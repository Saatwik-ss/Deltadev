# DeltaDesk on Render

This is a standalone FYERS web service. Deploy the supplied ZIP contents from a **private** repository with `render.yaml` at its root and this directory named `hosted`. The local Windows terminal and research directories are not part of this deployment.

## 1. Publish the demo first

1. Extract the ZIP and upload the extracted files to a new private Git repository. Keep the directory structure and dotfiles. Do not upload local environments, a database, credentials, or private market data.
2. In Render choose **New → Blueprint**, connect the repository, select the branch and review [the Blueprint](../render.yaml). It provisions a **paid** Starter web service and Basic PostgreSQL in Singapore. Review pricing and region before confirming. Automatic deployment is off. The default release has simulated data and paper fills only.
3. Open the generated HTTPS URL. Check `/healthz` returns a successful database check and `/api/status` shows no connection. Verify the stock search, chart, depth, paper order and ledger. Failed health checks, authentication or price requests do not authorize trades.
4. Keep `DJANGO_SECRET_KEY` and `BROKER_ENCRYPTION_KEY` private, stable, backed up securely and different. Render generates them on first deploy. Do not regenerate these values on routine deploys. The second key protects application credentials, broker tokens and stable account identifiers. Changing it requires planned re-encryption and migration of account history. Loss of the key prevents recovery of stored credentials.
5. For a custom domain, configure TLS and set `DESK_DOMAIN` to the exact hostname without scheme, slash or port. Use a single canonical host. HTTPS, host checks, session cookies, OAuth and CSRF all depend on that hostname.

## 2. Choose a FYERS app

For a website serving multiple clients, use the [FYERS third-party application process](https://fyers.in/api-docs/v3/getting-started/create-an-app/third-party-app/). Obtain relevant approvals and market data permissions before opening access. Review [FYERS API terms](https://fyers.in/terms-and-conditions-api). A personal app is for its owner's use. Do not solicit customers' passwords, app secrets, PINs or TOTP seeds, redistribute quote feeds, or route these prices into another broker. The app does not post to other brokers.

Set the exact registered redirect URI to `https://YOUR-HOST/oauth/callback`, without a trailing slash. Enable profile and the approved market data and transaction scopes required for each feature. Confirm with FYERS which app configuration supports those permissions. Follow the [OAuth guide](https://fyers.in/api-docs/v3/api/authentication/third-party-app/). FYERS handles client sign-in. Each visitor grants their own session and can disconnect under Settings. No real quotes are public. The account is identified using the profile returned by FYERS after exchanging the one-time code. Each authorization expires locally after eight hours or earlier if the broker revokes it. Reconnect when needed.

Select **one** of the following ways to configure the app. Use Render's environment settings, never source control.

- **Render secrets.** Set `FYERS_CLIENT_ID` to the full app ID and `FYERS_APP_SECRET` to the registered app secret. This avoids enabling web configuration.
- **Owner web form.** In Render Shell run `python manage.py createsuperuser`. Choose a strong unique password. Generate a random base32 TOTP seed in a trusted password manager, enroll your authenticator and set `OWNER_TOTP_SECRET` in Render. Open Settings → Owner · FYERS application keys and enter the owner username, password, current six-digit code, app ID and app secret. The site encrypts the app credentials in PostgreSQL using AES-GCM. Five owner attempts are allowed per 15-minute bucket. Disable the form after setup by removing `OWNER_TOTP_SECRET`. Saved app settings override environment app keys and replacing them invalidates existing grants. No Django admin site is exposed.

For an approved public app, set `FYERS_MODE=partner`. For a private single-user deployment, set `FYERS_MODE=personal` and `FYERS_OWNER_ID` to the owner's exact FYERS profile ID. Other accounts will be refused. The default `off` disables broker access. The Blueprint starts both feature flags off; review their values on every Blueprint sync. Restart or redeploy after changes.

## 3. Validate account data before trading

Use Connect FYERS. Compare the account suffix and displayed values with FYERS. Search the NSE cash, BSE cash and NSE derivatives directories by name or symbol. Search selects the instrument and adds it to a 20-symbol session watchlist. Only instruments supplied by the FYERS directories are available. Some instruments have no depth or intraday trading permissions. The Nifty and Bank Nifty option chains show nearby strikes and expiries. The market screen requests snapshots every 3.2 seconds after each response and refreshes candle history about once per minute. The displayed receipt time is not a guaranteed last-trade time. This is REST polling and can miss intervening ticks. Quotes can be delayed, stale or unavailable. There is no tick-by-tick streaming guarantee.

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
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8877 --noreload
```

Open [the local preview](http://127.0.0.1:8877/). The optional `python browser_check.py` smoke test requires Playwright and Chrome in a separate development environment. Development uses SQLite, ephemeral secrets and disabled live orders. Render uses PostgreSQL. The two databases must remain separate.
