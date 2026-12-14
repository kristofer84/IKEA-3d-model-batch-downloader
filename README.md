# IKEA 3D Model Batch Downloader

This script batch downloads 3D model files (GLB format) from IKEA product pages, which you can open in 3D software like Blender. It has been tested only on the Finnish IKEA website (https://www.ikea.com/fi/en).

<p align="left">
  <img src="https://raw.githubusercontent.com/apinanaivot/IKEA-3d-model-batch-downloader/main/sample.jpg" width="550" title="IKEA 3D Model Batch Downloader">
</p>
Sofa downloaded from the IKEA website rendered inside Blender

-----

NOTE: If you don't need to download entire cataloques of models at the time, or running this script is too complicated for you, check out my other script that adds download buttons directly on the IKEA website: https://github.com/apinanaivot/IKEA-3D-Model-Download-Button

## Installation

1. Install Python:
   - Download Python 3.7 or later from [python.org](https://www.python.org/downloads/)
   - During installation, make sure to check the box that says "Add Python to PATH"

2. Download the script:
   - Download `ikea-glb-downloader.py` from this repository
   - Save it to a folder of your choice (e.g., `C:\IKEA-Downloader`)

3. Install required packages:
   - Open the folder where you saved `ikea-glb-downloader.py`
   - Hold Shift and right-click in the folder, then select "Open PowerShell window here" or "Open command window here"
   - In the opened window, type the following command and press Enter:
     ```
     pip install requests beautifulsoup4 tqdm selenium webdriver_manager
     ```

## Usage

1. Run the script:
   - In the same folder as before, hold Shift and right-click, then select "Open PowerShell window here" or "Open command window here"
   - Type the following command and press Enter:
     ```
     python ikea-glb-downloader.py
     ```

2. Follow the prompts:
   - Enter the IKEA category URL when asked (e.g., [https://www.ikea.com/fi/fi/cat/chairs-fu002/](https://www.ikea.com/fi/en/cat/sofas-fu003/)), this would download all the sofas from the IKEA website.
   - Choose whether to download all color variants by typing 'y' or 'n'

3. The script will:
   - Scrape product links from the provided category page
   - Extract 3D model URLs for each product
   - Download GLB files
   - Store product information in an SQLite database

Downloaded files are saved in the `downloaded-files` directory within the script's folder.

## Additional Information

- The script won't download the same file twice, even if run multiple times
- You can run the script again with different category URLs to download more 3D models
- If you encounter any issues, make sure you have a stable internet connection and try running the script again

## ikea3d.py - current IKEA endpoints (2026)

`ikea-glb-downloader.py` no longer finds anything: the `#pip-xr-viewer-model`
script tag it scrapes is gone from IKEA product pages, and `?page=N` on a
category URL returns the same first 115 products every time. `ikea3d.py` does
the same job against the endpoints IKEA actually uses, with plain `requests`
and no browser:

- listing: `POST https://sik.search.blue.cdtapps.com/<market>/<lang>/search?c=listaf&v=<version>`
  with `{"searchParameters":{"input":"<categoryKey>","type":"CATEGORY"},
  "components":[{"component":"PRIMARY_AREA","types":{"main":"PRODUCT"},
  "window":{"offset":N,"size":1000}}]}` - a whole category per request, paged by `offset`.
- 3D model: `https://web-api.ikea.com/<market>/<lang>/rotera/static/models/<itemNo>-mini.glb`
  - `200` + `model/gltf-binary` if the product has a model, `404` if not.

Usage, resumable and idempotent (state lives in `<out-dir>/state`):

```sh
./run.sh /mnt/readynas/other/ikea-3d-models
```

which runs the three stages in order:

| stage | what it does | writes |
|---|---|---|
| `cats` | BFS of the `/<market>/<lang>/cat/` tree | `state/categories.txt` |
| `list` | one SIK request per category, deduped by itemNo | `state/products.jsonl` |
| `download` | GET the rotera URL, save `<out>/<Category>/<name> <type> - <colour> (<itemNo>).glb` | `state/downloaded.txt`, `state/no_model.txt` |

Re-running `./run.sh <out-dir>` re-crawls the categories and fetches only
products not already in `downloaded.txt` or `no_model.txt`, so it picks up new
products and new models. `IKEA_RECHECK=1 ./run.sh <out-dir>` also re-asks about
products that had no model before.

Environment: `IKEA_MARKET` (default `se`), `IKEA_LANG` (`sv`), `IKEA_WORKERS`
(4), `IKEA_RATE` (3 requests/s, global), `IKEA_SIK_VERSION` (the `v=` value,
default `20260727`), `IKEA_RECHECK`.

Notes from the 2026-12-14 Swedish run: 1399 categories, 12790 products, 6604
with a model (1.5 GB), 6186 without. `web-api.ikea.com` sits behind
Cloudflare; more than ~3 req/s gets `429` with `retry-after`, which the download
stage honours and backs off on, so keep `IKEA_WORKERS` low.
