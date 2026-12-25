# Catch The Price

Track product prices from supported shops, see changes in a clean dashboard, and get an alert when a price drops. Retailers may restrict automated checks.
Runs on your own computer: no account, no subscription, your data stays with you.

![Catch The Price dashboard](docs/promo-feature.png)

![Catch The Price source code](docs/promo-source-code.png)

## Screenshots

| Overview | Products |
| --- | --- |
| ![Overview with tracked products](docs/01-overview.png) | ![Product groups](docs/02-products.png) |

| Multiple suppliers | Settings |
| --- | --- |
| ![Five price sources under one product](docs/03-multiple-suppliers.png) | ![Reader and check settings](docs/04-settings.png) |

Screenshots show local observations at capture time. Prices, availability, and retailer access can change. Your own products and history stay in `data/` and are excluded from Git.

## Features

- **Checks supported product pages.** Reads structured product data, visible current offers and common price elements. Some retailers restrict automatic checks.
- **Select the page price.** When a page shows several prices, open Price details and choose the one to track. Verify the selected product, seller and variant before using a quote.
- **Live currency switch.** Show every price in CAD, USD, EUR, GBP, AUD or INR using live exchange rates, with the shop's own price shown underneath.
- **Smart deal insights.** "Lowest price since…", "8% below its usual price", or "above usual, maybe wait".
- **Alerts that matter.** Desktop pop-ups for price drops (with a minimum % you choose), target prices and items coming back in stock.
- **Live dashboard.** Watch each product being checked in real time, with history charts, search, sorting and CSV export.
- **Runs itself.** Checks daily at your chosen time, and catches up if your computer was off.
- **Multiple page readers.** Reads structured data and can render JavaScript pages where automatic access is permitted. Some shops restrict automated checks.
- **Keeps your history.** A failed check does not erase the previous observation. Review freshness before comparing prices.

## Quick start (Windows)

1. Download this repository (**Code → Download ZIP**) and unzip it.
2. Double-click **`Windows run.vbs`**.

The runner opens the dashboard without a terminal window. On first start it creates a Python environment and installs the required packages. If Python 3.9 or newer is missing, it shows a clear message. Use **Exit app** or close the last Catch The Price browser tab to stop the background server. The optional page reader can be installed from Settings.

### Linux

```bash
chmod +x "Linux run.sh"
./"Linux run.sh"
```

The Linux runner prepares its own environment, starts the server in the background and opens the dashboard. Use **Exit app** or close the last app tab to stop it. If your file manager does not run shell scripts by double-click, use the two commands above in a terminal.

### macOS

Use `python3 -m venv .venv-mac`, install `app/requirements.txt` in it, then run `python app/run.py`. The two one-click runners above target Windows and Linux.

## How it works

```
 Browser dashboard  ◄──live updates (SSE)──  Flask server (app/tracker/server.py)
                                                   │
                                         Tracker service (service.py)
                          queue · daily scheduler · change detection · alerts
                                 │                  │                │
                        fetcher.py           parser.py         currency.py
                   remembered method per   JSON-LD → meta →   live rates (ECB),
                   site: direct → headless elements → text    cached hourly
                         browser
                                 │
                        data/tracker.json  (products + price history)
```

## Project structure

```
price-tracker/
├── Windows run.vbs         quiet Windows launcher
├── Linux run.sh            Linux launcher
├── app/
│   ├── launcher_windows.ps1  Windows setup helper
│   ├── run.py                starts the app
│   ├── requirements*.txt     Python dependencies
│   ├── tests/                isolated offline and browser tests
│   ├── web/                  dashboard
│   └── tracker/
│       ├── config.py         paths and settings
│       ├── fetcher.py        downloads permitted pages
│       ├── parser.py         finds title, price, currency and stock
│       ├── currency.py       live exchange rates
│       ├── service.py        check queue, scheduler and alerts
│       ├── storage.py        saves data safely to JSON
│       ├── notifier.py       desktop notifications
│       └── server.py         web API and live event stream
├── docs/                   screenshots and website handoff
└── data/                   your products and history (not committed)
```

## Tech stack

Python · Flask · BeautifulSoup · requests / curl_cffi · Playwright (optional) · vanilla JavaScript · Server-Sent Events · pytest

## Running the tests

```bash
cd app
pip install -r requirements-dev.txt
pytest
```

## Roadmap

- [ ] Phone alerts via Telegram or email
- [x] Group supplier links under a named product
- [ ] Tray icon and single-file Windows `.exe`
- [ ] Cloud version that runs 24/7

## Good to know

- Checks run while the local server is active. Use **Exit app** to stop it. You can reopen it with the Windows or Linux runner.
- Some shops block automated visits. Those show *"This shop blocked the automatic check"*.
- Please use it responsibly: one check a day per product is gentle on shops, and some sites' terms limit automated access.

## License

MIT, see [LICENSE](LICENSE).
