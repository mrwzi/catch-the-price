# Catch The Price

# Catch The Price

**Track product prices across suppliers from your own computer.** Catch The Price keeps price history, compares offers, and can send desktop alerts when prices drop or reach your target. Your tracking data stays on your device.

Retailers can restrict automated checks, so some listings may need a manual quote or an authorized feed.

## Download

Get the latest Windows and Linux package from [Releases](https://github.com/mrwzi/catch-the-price/releases/latest). The package includes both launchers and the app source. On first run, Python and the app dependencies are required.

## Screenshots

| Overview | Products |
| --- | --- |
| ![Overview with tracked products](docs/01-overview.png) | ![Product groups](docs/02-products.png) |

| Multiple suppliers | Settings |
| --- | --- |
| ![Five price sources under one product](docs/03-multiple-suppliers.png) | ![Reader and check settings](docs/04-settings.png) |

Screenshots show example local data. Prices and availability can change. Your own products and price history are stored locally and are not included in the release package.

## Features

- Add a product, then track as many supplier links under it as you need.
- Read structured product data and render JavaScript pages when access permits.
- Review price history, availability, selected offers, and supplier links.
- Display prices in CAD, USD, EUR, GBP, AUD, or INR.
- Set target prices and desktop alerts for price drops.
- Search, sort, and export tracked products to CSV.
- Keep data on your computer. A failed check preserves the last saved price.

## Quick start (Windows)

1. Download the latest release ZIP and extract it.
2. Double-click **`Windows run.vbs`**.

The runner creates a Python environment, installs required packages, and opens the dashboard. Python 3.9 or newer is required. Use **Exit app** or close the last app tab to stop the server.

### Linux

```bash
chmod +x "Linux run.sh"
./"Linux run.sh"
```

The Linux runner prepares its environment, starts the server, and opens the dashboard. Use **Exit app** or close the last app tab to stop it. If double-clicking does not run shell scripts in your file manager, run the commands above in a terminal.

### macOS

On macOS, create a Python 3.9+ environment, install `app/requirements.txt`, then run `python app/run.py` from the project folder. The supplied launchers target Windows and Linux.

## Tech stack

Python · Flask · BeautifulSoup · requests / curl_cffi · Playwright (optional) · vanilla JavaScript · Server-Sent Events · pytest

## Running the tests

```bash
cd app
pip install -r requirements-dev.txt
pytest
```

## Notes

- Checks run while the local server is active. Use **Exit app** to stop it. You can reopen it with the Windows or Linux runner.
- Some shops block automated visits. Those show *"This shop blocked the automatic check"*.
- Use automatic checks only where the retailer permits them. Some sites limit automated access.

## Releases

Download the newest version and release notes from [GitHub Releases](https://github.com/mrwzi/catch-the-price/releases).

## License

MIT, see [LICENSE](LICENSE).
