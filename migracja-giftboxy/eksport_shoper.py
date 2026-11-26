#!/usr/bin/env python3
"""Eksport danych sklepu giftboxy.pl z Shoper REST API (TYLKO ODCZYT - wyłącznie GET).

Użycie:  python3 eksport_shoper.py            # pełny eksport
         python3 eksport_shoper.py --test     # jedno zapytanie GET /products?limit=1

Token: SHOPER_TOKEN z pliku .env lub zmiennej środowiskowej. Jeśli jest pusty,
skrypt wysyła atrapę w nagłówku, a proxy środowiska podmienia ją na sekret
sieciowy zapisany dla giftboxy.pl. Wartość tokenu nigdy nie jest wypisywana.
"""
import csv
import json
import os
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://giftboxy.pl/webapi/rest/"
ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "eksport"
ZIP_PATH = ROOT / "giftboxy_shoper_eksport.zip"
LIMIT = 50
MAX_RETRIES = 8
TIMEOUT = 60

# (nazwa zasobu, endpoint, czy paginowany)
RESOURCES = [
    ("products", "products", True),
    ("product-stocks", "product-stocks", True),
    ("product-images", "product-images", True),
    ("attributes", "attributes", True),
    ("attribute-groups", "attribute-groups", True),
    ("categories", "categories", True),
    ("categories-tree", "categories-tree", False),
    ("collections", "collections", True),
    ("producers", "producers", True),
    ("availabilities", "availabilities", True),
    ("units", "units", True),
    ("taxes", "taxes", True),
    ("aboutpages", "aboutpages", True),
    ("news", "news", True),
    ("news-categories", "news-categories", True),
    ("news-tags", "news-tags", True),
    ("redirects", "redirects", True),
]

# pola tłumaczeń pl_PL, których obecność raportujemy (dane i tak zapisujemy w całości)
PL_FIELDS = {
    "products": ["name", "description", "short_description", "seo_title",
                 "seo_description", "seo_keywords", "permalink", "seo_url"],
    "categories": ["name", "description", "seo_title", "seo_description",
                   "seo_keywords", "seo_url", "permalink"],
}


def load_env():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class ShoperReadOnlyClient:
    def __init__(self, token):
        self.session = requests.Session()
        # pusty token -> atrapa podmieniana przez proxy na sekret sieciowy
        self.session.headers["Authorization"] = f"Bearer {token or 'proxy-injected'}"
        self.session.headers["Accept"] = "application/json"
        self.calls = 0

    def get(self, endpoint, params=None):
        url = BASE_URL + endpoint.lstrip("/")
        backoff = 2.0
        for attempt in range(1, MAX_RETRIES + 1):
            # Klient obsługuje wyłącznie GET - brak metod POST/PUT/DELETE.
            try:
                r = self.session.request("GET", url, params=params, timeout=TIMEOUT)
            except requests.RequestException as e:
                if attempt == MAX_RETRIES:
                    raise ApiError(None, f"błąd sieci: {type(e).__name__}")
                time.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            self.calls += 1
            if r.status_code == 429 or r.status_code >= 500:
                wait = r.headers.get("Retry-After")
                try:
                    wait = float(wait) if wait else backoff
                except ValueError:
                    wait = backoff
                print(f"  HTTP {r.status_code} dla {endpoint} (próba {attempt}), czekam {wait:.0f}s")
                time.sleep(wait)
                backoff = min(backoff * 2, 60)
                continue
            if r.status_code != 200:
                detail = ""
                try:
                    body = r.json()
                    detail = body.get("error_description") or body.get("error") or ""
                except ValueError:
                    pass
                raise ApiError(r.status_code, f"HTTP {r.status_code} {detail}".strip())
            self._throttle(r)
            return r.json()
        raise ApiError(429, "przekroczono liczbę ponowień (429/5xx)")

    @staticmethod
    def _throttle(r):
        """Shoper: leaky bucket. Zwalniamy, gdy kubełek jest prawie pełny."""
        try:
            used = int(r.headers.get("X-Shop-Api-Calls", 0))
            limit = int(r.headers.get("X-Shop-Api-Limit", 0))
        except ValueError:
            return
        if limit and used >= limit - 2:
            time.sleep(1.0)


def fetch_resource(client, endpoint, paginated):
    if not paginated:
        data = client.get(endpoint)
        records = data if isinstance(data, list) else data.get("list", data)
        count = len(records) if isinstance(records, list) else 1
        return {"records": records, "page_meta": [], "api_count": None, "raw": data}, count

    records, meta = [], []
    page, pages, api_count = 1, 1, None
    while page <= pages:
        data = client.get(endpoint, params={"limit": LIMIT, "page": page})
        if isinstance(data, list):  # zasób bez paginacji
            return {"records": data, "page_meta": [], "api_count": len(data)}, len(data)
        pages = int(data.get("pages") or 1)
        api_count = int(data.get("count") or 0)
        records.extend(data.get("list") or [])
        meta.append({k: v for k, v in data.items() if k != "list"})
        print(f"  {endpoint}: strona {page}/{pages}, rekordów {len(records)}/{api_count}")
        page += 1
    return {"records": records, "page_meta": meta, "api_count": api_count}, len(records)


def pl_coverage(name, records):
    fields = PL_FIELDS.get(name)
    if not fields or not isinstance(records, list):
        return ""
    with_pl = [r for r in records if isinstance(r, dict)
               and isinstance(r.get("translations"), dict) and "pl_PL" in r["translations"]]
    present = set()
    for r in with_pl:
        present |= {f for f in fields if f in r["translations"]["pl_PL"]}
    missing = [f for f in fields if f not in present]
    note = f"pl_PL w {len(with_pl)}/{len(records)} rekordów"
    if missing and with_pl:
        note += f"; brak pól: {', '.join(missing)}"
    return note


def run_test(client):
    try:
        data = client.get("products", params={"limit": 1})
    except ApiError as e:
        print(f"TEST: {e}")
        return 1
    print(f"TEST OK: products count={data.get('count')}, pages={data.get('pages')}")
    return 0


def main():
    load_env()
    client = ShoperReadOnlyClient(os.environ.get("SHOPER_TOKEN", ""))
    if "--test" in sys.argv:
        return run_test(client)

    OUT_DIR.mkdir(exist_ok=True)
    summary = []
    for name, endpoint, paginated in RESOURCES:
        print(f"[{name}]")
        try:
            payload, count = fetch_resource(client, endpoint, paginated)
            status = "OK"
            if payload.get("api_count") not in (None, count):
                status = f"OK (API count={payload['api_count']}, pobrano {count})"
            note = pl_coverage(name, payload["records"])
            if note:
                status += f"; {note}"
        except ApiError as e:
            payload, count = {"error": str(e), "http_status": e.status}, 0
            status = "BRAK ENDPOINTU (404)" if e.status == 404 else f"BŁĄD: {e}"
            if e.status == 401:
                print("  401 - token nieprawidłowy lub brak uprawnień; przerywam.")
                summary.append((name, 0, status))
                break
        doc = {
            "resource": name,
            "endpoint": BASE_URL + endpoint,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        (OUT_DIR / f"{name}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        summary.append((name, count, status))
        print(f"  -> {count} rekordów, {status}")

    with open(OUT_DIR / "podsumowanie.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["zasob", "liczba_rekordow", "status"])
        w.writerows(summary)

    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(OUT_DIR.rglob("*")):
            if p.is_file() and p.name != ".env":
                z.write(p, Path("eksport") / p.relative_to(OUT_DIR))
    print(f"\nZapytań GET: {client.calls}. ZIP: {ZIP_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
