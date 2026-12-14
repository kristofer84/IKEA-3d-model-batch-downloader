#!/usr/bin/env python3
"""IKEA 3D model batch downloader - current IKEA endpoints (Dec 2026).

The approach in ikea-glb-downloader.py (selenium + a `#pip-xr-viewer-model`
script tag) no longer works: that element is gone from ikea.com product pages.
What exists today:

  * listing:  POST https://sik.search.blue.cdtapps.com/<m>/<l>/search?c=listaf&v=...
              body carries {"searchParameters":{"input":"<catKey>","type":"CATEGORY"},
              "components":[{"window":{"offset":0,"size":1000}}]} -> full category,
              paginated by offset; `allVariants` toggles colour variants.
  * models:   https://web-api.ikea.com/<m>/<l>/rotera/static/models/<itemNo>-mini.glb
              200 + model/gltf-binary when the product has a 3D model, 404 otherwise.

No browser needed. Stages, all resumable:

    python ikea3d.py cats       # BFS the /cat/ tree  -> state/categories.txt
    python ikea3d.py list       # SIK listing         -> state/products.jsonl
    python ikea3d.py download   # models              -> OUT_DIR/<name> (<itemNo>).glb
"""
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin

import requests

HOST = "https://www.ikea.com"
MARKET = os.environ.get("IKEA_MARKET", "se")
LANG = os.environ.get("IKEA_LANG", "sv")
STATE = os.environ.get("IKEA_STATE", "state")
OUT_DIR = os.environ.get("IKEA_OUT", "downloaded-files")
SIK_VERSION = os.environ.get("IKEA_SIK_VERSION", "20260727")
SIK = f"https://sik.search.blue.cdtapps.com/{MARKET}/{LANG}/search?c=listaf&v={SIK_VERSION}"
MODEL = f"https://web-api.ikea.com/{MARKET}/{LANG}/rotera/static/models/{{}}-mini.glb"
BASE = f"{HOST}/{MARKET}/{LANG}"
CAT_RE = re.compile(rf"/{MARKET}/{LANG}/cat/([a-z0-9-]+)/")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")

WORKERS = int(os.environ.get("IKEA_WORKERS", "4"))
RATE = float(os.environ.get("IKEA_RATE", "3.0"))  # requests per second, global

lock = threading.Lock()
tl = threading.local()
_next_slot = [0.0]


def throttle():
    """Global pacing: keep the whole run under RATE requests/second."""
    with lock:
        now = time.monotonic()
        wait = max(0.0, _next_slot[0] - now)
        _next_slot[0] = max(now, _next_slot[0]) + 1.0 / RATE
    if wait:
        time.sleep(wait)


def sess():
    if not hasattr(tl, "s"):
        x = requests.Session()
        x.headers.update({"User-Agent": UA, "Accept-Language": "sv-SE,sv;q=0.9",
                          "Content-Type": "application/json"})
        tl.s = x
    return tl.s


def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [l.rstrip("\n") for l in f if l.strip()]


def append_lines(path, rows):
    with lock, open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(r + "\n")


# ----------------------------------------------------------------- categories
def crawl_categories():
    os.makedirs(STATE, exist_ok=True)
    path = os.path.join(STATE, "categories.txt")
    seen = set(read_lines(path))
    if not seen:
        seen.add(BASE + "/")
        append_lines(path, [BASE + "/"])
    queue = list(seen)
    done = 0
    while queue:
        url = queue.pop(0)
        done += 1
        try:
            r = sess().get(url, timeout=30)
        except requests.RequestException:
            continue
        new = []
        for slug in set(CAT_RE.findall(r.text)):
            u = urljoin(HOST, f"/{MARKET}/{LANG}/cat/{slug}/")
            if u not in seen:
                seen.add(u)
                new.append(u)
        if new:
            append_lines(path, new)
            queue.extend(new)
    print(f"categories: {len(seen)} ({done} fetched)")


# --------------------------------------------------------------------- listing
def cat_key(url):
    """SIK wants the bare category key: the trailing segment of the slug
    (soffor-fu003 -> fu003, trofast-stommar-och-hyllor-700559 -> 700559)."""
    m = CAT_RE.search(url)
    return m.group(1).rsplit("-", 1)[-1] if m else None


def sik_page(input_, typ, offset, size, variants=False, tries=3):
    body = {
        "searchParameters": {"input": input_, "type": typ},
        "isUserLoggedIn": False, "isB2B": False,
        "components": [{
            "component": "PRIMARY_AREA", "columns": 4,
            "types": {"main": "PRODUCT", "breakouts": []},
            "filterConfig": {"max-num-filters": 5},
            "window": {"offset": offset, "size": size},
            "allVariants": variants,
        }],
    }
    for i in range(tries):
        try:
            r = sess().post(SIK, json=body, timeout=120)
            if r.status_code == 200:
                return r.json()
        except requests.RequestException:
            pass
        time.sleep(2 * (i + 1))
    return None


def list_products():
    os.makedirs(STATE, exist_ok=True)
    out = os.path.join(STATE, "products.jsonl")
    done_cats_path = os.path.join(STATE, "cats_listed.txt")
    have = set()
    for line in read_lines(out):
        have.add(json.loads(line)["itemNo"])
    done_cats = set(read_lines(done_cats_path))
    cats = [c for c in read_lines(os.path.join(STATE, "categories.txt"))
            if cat_key(c) and c not in done_cats]
    print(f"categories to list: {len(cats)} | products so far: {len(have)}", flush=True)

    def job(cat):
        key = cat_key(cat)
        rows, total = [], 0
        off = 0
        while True:
            d = sik_page(key, "CATEGORY", off, 1000)
            if not d or not d.get("results"):
                break
            res = d["results"][0]
            items = res["items"]
            md = res.get("metadata", {})
            total = md.get("max", 0)
            for it in items:
                if it.get("type") != "PRODUCT":
                    continue
                p = it["product"]
                no = p.get("itemNo")
                if not no:
                    continue
                rows.append(json.dumps({
                    "itemNo": no,
                    "name": p.get("name") or "",
                    "type": p.get("typeName") or "",
                    "category": ((p.get("categoryPath") or [{}])[0].get("name") or ""),
                    "measure": p.get("itemMeasureReferenceText") or "",
                    "colors": [c.get("name") for c in (p.get("colors") or []) if c.get("name")],
                    "pipUrl": p.get("pipUrl") or "",
                }, ensure_ascii=False))
            off += len(items)
            if not items or md.get("end", 0) >= total:
                break
        return cat, rows, total

    with ThreadPoolExecutor(6) as ex:
        futs = {ex.submit(job, c): c for c in cats}
        for i, f in enumerate(as_completed(futs), 1):
            cat, rows, total = f.result()
            fresh = []
            for line in rows:
                no = json.loads(line)["itemNo"]
                if no not in have:
                    have.add(no)
                    fresh.append(line)
            append_lines(out, fresh)
            append_lines(done_cats_path, [cat])
            print(f"[{i}/{len(cats)}] {total:>5} listed  +{len(fresh):<5} total={len(have):<6} {cat}", flush=True)
    print(f"products: {len(have)}")


# -------------------------------------------------------------------- download
def slug(text, fallback="ovrigt"):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "")
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:80] or fallback


def filename(p):
    parts = [p["name"].strip(), p["type"].strip()]
    stem = " ".join(x for x in parts if x)
    colour = ", ".join(p.get("colors") or [])
    if colour:
        stem += f" - {colour}"
    if p.get("measure"):
        stem += f" {p['measure']}"
    stem += f" ({p['itemNo']})"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", stem).strip()[:180]


def download(limit=None):
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(STATE, exist_ok=True)
    prods = [json.loads(l) for l in read_lines(os.path.join(STATE, "products.jsonl"))]
    done_path = os.path.join(STATE, "downloaded.txt")
    none_path = os.path.join(STATE, "no_model.txt")
    bad_path = os.path.join(STATE, "errors.txt")
    done, none = set(read_lines(done_path)), set(read_lines(none_path))
    if os.environ.get("IKEA_RECHECK"):  # IKEA adds models over time -> re-ask about 404s
        none = set()
        open(none_path, "w").close()
    todo = [p for p in prods if p["itemNo"] not in done and p["itemNo"] not in none]
    if limit:
        todo = todo[:limit]
    print(f"products={len(prods)} files={len(done)} no_model={len(none)} todo={len(todo)}", flush=True)

    def job(p):
        url = MODEL.format(p["itemNo"])
        r = None
        for attempt in range(8):
            throttle()
            try:
                r = sess().get(url, timeout=90, stream=True)
            except requests.RequestException:
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429:  # cloudflare rate limit, honours retry-after
                wait = float(r.headers.get("retry-after") or 1)
                r.close()
                time.sleep(min(wait, 15) + 0.5 * attempt)
                continue
            break
        else:
            return p, None, "network"
        if r.status_code == 404:
            r.close()
            return p, None, "no-model"
        if r.status_code != 200:
            code = r.status_code
            r.close()
            return p, None, f"http-{code}"
        path = os.path.join(OUT_DIR, slug(p.get("category")), filename(p) + ".glb")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".part"
        size = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                size += len(chunk)
        os.replace(tmp, path)
        return p, size, None

    ok = fails = 0
    t0 = time.time()
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(job, p): p for p in todo}
        for i, f in enumerate(as_completed(futs), 1):
            p, size, err = f.result()
            if err == "no-model":
                none.add(p["itemNo"])
                append_lines(none_path, [p["itemNo"]])
            elif err:
                fails += 1
                append_lines(bad_path, [f"{err} {p['itemNo']} {p['pipUrl']}"])
            else:
                ok += 1
                append_lines(done_path, [p["itemNo"]])
                print(f"[{i}/{len(todo)}] {(size or 0)/1e6:6.1f} MB  "
                      f"{slug(p.get('category'))}/{filename(p)}", flush=True)
            if i % 100 == 0:
                print(f"--- {i}/{len(todo)} ({i/max(time.time()-t0,1):.1f}/s) "
                      f"saved={ok} no_model={len(none)} errors={fails}", flush=True)
    print(f"done: saved={ok} errors={fails} no_model={len(none)} files_total={len(read_lines(done_path))}")


if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else "download"
    if stage == "download":
        download(int(sys.argv[2]) if len(sys.argv) > 2 else None)
    else:
        {"cats": crawl_categories, "list": list_products}[stage]()
