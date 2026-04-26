#!/usr/bin/env python3
import argparse
import csv
import os
import time
from pathlib import Path
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

import requests
from dotenv import load_dotenv


# =========================================================
# DEFAULTS
# =========================================================
DEFAULT_REGION_SLUG = "unknown"
DEFAULT_REGION_TITLE = "unknown"

CSV_ROOT_DIRNAME = "csv"     # users drop CSVs here
DOCS_DIRNAME = "docs"
KML_DIRNAME = "kml"

GENERATE_KML_DEFAULT = True
SLEEP_SECONDS_DEFAULT = 0.12

GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"

REGION_BIAS = "it"
LANGUAGE_BIAS = "it"


# =========================================================
# PATHS
# =========================================================
PROJECT_DIR = Path(__file__).resolve().parent
ENV_PATH = PROJECT_DIR / ".env"

CSV_ROOT = PROJECT_DIR / CSV_ROOT_DIRNAME
DOCS_DIR = PROJECT_DIR / DOCS_DIRNAME
KML_DIR = PROJECT_DIR / KML_DIRNAME


# =========================================================
# ENV
# =========================================================
def load_api_key() -> str:
    load_dotenv(dotenv_path=ENV_PATH)
    api_key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not api_key:
        raise SystemExit(
            "❌ Missing GOOGLE_MAPS_API_KEY.\n"
            f"   Check file: {ENV_PATH}\n"
            "   It must contain:\n"
            "   GOOGLE_MAPS_API_KEY=AIzaSy...\n"
        )
    return api_key


# =========================================================
# FILE + ENCODING HELPERS
# =========================================================
def read_text_with_fallback_encodings(path: Path) -> str:
    """
    Read a text file trying multiple encodings (to support various CSV exports).
    """
    encodings_to_try = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
    data = path.read_bytes()
    last_err = None
    for enc in encodings_to_try:
        try:
            return data.decode(enc)
        except UnicodeDecodeError as e:
            last_err = e
            continue
    raise SystemExit(f"❌ Unable to decode file {path} with common encodings. Last error: {last_err}")


def detect_delimiter(sample: str) -> str:
    """
    Try csv.Sniffer first, else fallback to ';' vs ','.
    """
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,")
        return dialect.delimiter
    except Exception:
        return ";" if sample.count(";") > sample.count(",") else ","


def find_csv_path(input_arg: str, region_slug: str) -> Path:
    """
    Resolve CSV path using these rules:
    1) If input_arg is a path and exists -> use it
    2) If exists under csv/<region_slug>/<input_arg> -> use it
    3) If exists under csv/<input_arg> -> use it
    """
    p = Path(input_arg)
    if p.is_file():
        return p

    candidate1 = CSV_ROOT / region_slug / input_arg
    if candidate1.is_file():
        return candidate1

    candidate2 = CSV_ROOT / input_arg
    if candidate2.is_file():
        return candidate2

    available = sorted([str(x.relative_to(CSV_ROOT)) for x in CSV_ROOT.rglob("*.csv")])
    raise SystemExit(
        f"❌ CSV not found: {input_arg}\n\n"
        f"Searched:\n"
        f"- {candidate1}\n"
        f"- {candidate2}\n\n"
        f"Available CSV files under '{CSV_ROOT_DIRNAME}/':\n" +
        "\n".join(f"- {x}" for x in available[:400])
    )


def list_region_csvs(region_slug: str) -> list:
    """
    Return all CSV files inside csv/<region_slug>/ (sorted).
    """
    region_dir = CSV_ROOT / region_slug
    if not region_dir.exists():
        available_regions = sorted([p.name for p in CSV_ROOT.iterdir() if p.is_dir()])
        raise SystemExit(
            f"❌ Region folder not found: {region_dir}\n\n"
            f"Available regions under '{CSV_ROOT_DIRNAME}/':\n" +
            "\n".join(f"- {r}" for r in available_regions)
        )
    return sorted(region_dir.glob("*.csv"))


# =========================================================
# CSV READER (Nome / Località)
# =========================================================
def read_places_csv(path: Path) -> list:
    """
    Reads CSV with headers:
      Nome;Località   OR   Nome,Località
    Returns list of dicts:
      { name: ..., localita: ... }
    """
    content = read_text_with_fallback_encodings(path)
    sample = content[:4096]
    delimiter = detect_delimiter(sample)

    reader = csv.DictReader(content.splitlines(), delimiter=delimiter)
    rows = []
    for raw in reader:
        nome = (raw.get("Nome") or raw.get("NOME") or "").strip()
        localita = (
            raw.get("Località")
            or raw.get("Localita")
            or raw.get("LOCALITÀ")
            or raw.get("LOCALITA")
            or ""
        ).strip()

        if not nome and not localita:
            continue

        rows.append({"name": nome, "localita": localita})
    return rows


# =========================================================
# GEOCODING + MAPS URL
# =========================================================
def ensure_context(query: str, context: str) -> str:
    if not query:
        return query
    if context and context.lower() in query.lower():
        return query
    return f"{query}, {context}" if context else query


def geocode(query: str, api_key: str) -> dict:
    params = {
        "address": query,
        "key": api_key,
        "region": REGION_BIAS,
        "language": LANGUAGE_BIAS,
    }
    r = requests.get(GEOCODE_URL, params=params, timeout=30)
    r.raise_for_status()
    data = r.json()

    status = data.get("status", "UNKNOWN")
    if status != "OK":
        return {"status": status, "error_message": data.get("error_message", "")}

    top = data["results"][0]
    loc = top["geometry"]["location"]
    return {
        "status": "OK",
        "formatted_address": top.get("formatted_address", ""),
        "lat": loc.get("lat"),
        "lng": loc.get("lng"),
        "place_id": top.get("place_id", ""),
    }


def build_open_in_google_maps_url(place_name: str, place_id: str, fallback_query: str) -> str:
    if place_id:
        q = quote_plus(place_name or fallback_query or "place")
        pid = quote_plus(place_id)
        return f"https://www.google.com/maps/search/?api=1&query={q}&query_place_id={pid}"
    q = quote_plus(fallback_query or place_name or "place")
    return f"https://www.google.com/maps/search/?api=1&query={q}"


# =========================================================
# DOCS (clickable links)
# =========================================================
def ensure_docs_root_index():
    """
    Root homepage for GitHub Pages (docs/index.md).
    GitHub Pages looks for index.md in the publishing folder (/docs). [2](https://www.tutorialpedia.org/blog/multiple-markers-google-maps-embed-api/)[1](https://www.telemaco.it/blog/google-my-maps-importazione-luoghi/)
    """
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    index_path = DOCS_DIR / "index.md"
    if index_path.exists():
        return

    index_path.write_text(
        "# Traveling With Kids\n\n"
        "Choose a region, then browse categories and tap **Open in Google Maps** to view the full place page "
        "(photos, reviews, opening hours, etc.).\n\n"
        "## Regions\n\n",
        encoding="utf-8",
    )


def upsert_region_link_in_root_index(region_slug: str, region_title: str):
    """
    Add region as a CLICKABLE Markdown link in docs/index.md.
    """
    index_path = DOCS_DIR / "index.md"
    content = index_path.read_text(encoding="utf-8")

    # clickable link to folder (folder serves index.md)
    line = f"- [{region_title}]({region_slug}/)\n"
    if line in content:
        return

    if not content.endswith("\n"):
        content += "\n"
    content += line
    index_path.write_text(content, encoding="utf-8")


def ensure_region_index(region_slug: str, region_title: str):
    region_dir = DOCS_DIR / region_slug
    region_dir.mkdir(parents=True, exist_ok=True)
    region_index = region_dir / "index.md"
    if region_index.exists():
        return

    region_index.write_text(
        f"# {region_title}\n\n"
        "[⬅ Back to regions](../index.md)\n\n"
        "## Categories\n\n",
        encoding="utf-8",
    )


def upsert_category_link_in_region_index(region_slug: str, category_md_filename: str, category_title: str):
    """
    Add category as a CLICKABLE Markdown link in docs/<region>/index.md.
    """
    region_index = DOCS_DIR / region_slug / "index.md"
    content = region_index.read_text(encoding="utf-8")

    line = f"- [{category_title}]({category_md_filename})\n"
    if line in content:
        return

    if not content.endswith("\n"):
        content += "\n"
    content += line
    region_index.write_text(content, encoding="utf-8")


def generate_category_markdown(region_slug: str, region_title: str, category_title: str, items: list, output_path: Path):
    lines = []
    lines.append(f"# {category_title} — {region_title}\n\n")
    lines.append(f"[⬅ Back to {region_title}](index.md)\n\n")
    lines.append("[⬅ Back to regions](../index.md)\n\n")
    lines.append("Tap **Open in Google Maps** to open the full place page (photos/reviews/etc.).\n\n")
    lines.append("---\n\n")

    items_sorted = sorted(items, key=lambda x: (x.get("name") or "").lower())

    for it in items_sorted:
        name = (it.get("name") or "").strip() or "(Unnamed)"
        loc = (it.get("localita") or "").strip()
        url = it.get("maps_url") or ""
        link = f"[Open in Google Maps]({url})" if url else ""

        if loc:
            lines.append(f"- **{name}** — {loc} — {link}\n")
        else:
            lines.append(f"- **{name}** — {link}\n")

    output_path.write_text("".join(lines), encoding="utf-8")


# =========================================================
# OPTIONAL: KML (per-region folder)
# =========================================================
def kml_text(parent: ET.Element, tag: str, text: str) -> ET.Element:
    el = ET.SubElement(parent, tag)
    el.text = text
    return el


def build_kml(items: list, document_name: str) -> ET.ElementTree:
    kml = ET.Element("kml", xmlns="http://www.opengis.net/kml/2.2")
    doc = ET.SubElement(kml, "Document")
    kml_text(doc, "name", document_name)

    folder = ET.SubElement(doc, "Folder")
    kml_text(folder, "name", "Places")

    for it in items:
        pm = ET.SubElement(folder, "Placemark")
        kml_text(pm, "name", it.get("name") or "Unnamed")

        desc_parts = []
        if it.get("localita"):
            desc_parts.append(f"Località: {it['localita']}")
        if it.get("formatted_address"):
            desc_parts.append(f"Address: {it['formatted_address']}")
        if it.get("maps_url"):
            desc_parts.append(f"Open in Google Maps: {it['maps_url']}")
        kml_text(pm, "description", "\n".join(desc_parts))

        point = ET.SubElement(pm, "Point")
        kml_text(point, "coordinates", f"{it['lng']},{it['lat']},0")  # lon,lat

    return ET.ElementTree(kml)


# =========================================================
# MAIN
# =========================================================
def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate GitHub Pages list-first markdown (and optional KML) from CSV files in ./csv/"
    )
    parser.add_argument("csv", nargs="?", default="", help="CSV file name (or relative path under ./csv/)")
    parser.add_argument("--region", default=DEFAULT_REGION_SLUG, help='Region folder slug (default: "unknown")')
    parser.add_argument("--region-title", default=DEFAULT_REGION_TITLE, help='Region title (default: "unknown")')
    parser.add_argument("--context", default="", help='Geocoding context override, e.g. "Veneto, Italy"')
    parser.add_argument("--no-kml", action="store_true", help="Disable KML generation")
    parser.add_argument("--sleep", type=float, default=SLEEP_SECONDS_DEFAULT, help="Delay between API calls (seconds)")
    parser.add_argument("--all", action="store_true", help="Process all CSV files in csv/<region>/")
    return parser.parse_args()


def compute_default_context(region_title: str, explicit_context: str) -> str:
    if explicit_context.strip():
        return explicit_context.strip()
    if region_title.strip().lower() == "unknown":
        return "Italy"
    return f"{region_title.strip()}, Italy"


def process_one_csv(api_key: str, region_slug: str, region_title: str, context: str,
                    csv_path: Path, sleep_s: float, generate_kml: bool):
    category_stem = csv_path.stem
    category_title = category_stem.replace("_", " ").replace("-", " ").title()

    (DOCS_DIR / region_slug).mkdir(parents=True, exist_ok=True)
    (KML_DIR / region_slug).mkdir(parents=True, exist_ok=True)

    docs_category_path = DOCS_DIR / region_slug / f"{category_stem}.md"
    log_path = KML_DIR / region_slug / f"{category_stem}_geocoded_log.csv"
    kml_path = KML_DIR / region_slug / f"{category_stem}.kml"

    print(f"\n=== {csv_path.name} -> {category_title} ===")

    rows = read_places_csv(csv_path)
    if not rows:
        print("⚠️ No valid rows found (check headers Nome/Località). Skipping.")
        return

    geocoded_log = []
    ok_items = []

    for i, row in enumerate(rows, start=1):
        name = row.get("name", "")
        localita = row.get("localita", "")

        query = f"{name}, {localita}" if (name and localita) else (name or localita)
        query_full = ensure_context(query, context)

        res = geocode(query_full, api_key)
        place_id = res.get("place_id", "")
        maps_url = build_open_in_google_maps_url(
            place_name=name or query,
            place_id=place_id,
            fallback_query=query_full
        )

        out = {
            "name": name,
            "localita": localita,
            "query": query_full,
            "status": res.get("status", ""),
            "formatted_address": res.get("formatted_address", ""),
            "lat": res.get("lat", ""),
            "lng": res.get("lng", ""),
            "place_id": place_id,
            "maps_url": maps_url,
            "error_message": res.get("error_message", ""),
        }

        geocoded_log.append(out)
        print(f"[{i}] {query_full} -> {out['status']}")

        if out["status"] == "OK":
            ok_items.append(out)

        time.sleep(sleep_s)

    # log
    with open(log_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(geocoded_log[0].keys()))
        w.writeheader()
        w.writerows(geocoded_log)

    # markdown pages
    generate_category_markdown(region_slug, region_title, category_title, ok_items, docs_category_path)
    upsert_category_link_in_region_index(region_slug, docs_category_path.name, category_title)

    # optional KML
    if generate_kml:
        kml_tree = build_kml(ok_items, document_name=f"{category_title} — {region_title}")
        kml_tree.write(kml_path, encoding="utf-8", xml_declaration=True)

    print(f"✅ docs: {docs_category_path}")
    print(f"📄 log:  {log_path}")
    if generate_kml:
        print(f"🗺️ kml:  {kml_path}")


def main():
    args = parse_args()
    api_key = load_api_key()

    region_slug = (args.region or "unknown").strip().lower() or "unknown"
    region_title = (args.region_title or "unknown").strip() or "unknown"
    context = compute_default_context(region_title, args.context)

    generate_kml = (not args.no_kml) and GENERATE_KML_DEFAULT

    # ensure base folders
    CSV_ROOT.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    KML_DIR.mkdir(parents=True, exist_ok=True)

    # ensure docs root and region indexes + CLICKABLE region link
    ensure_docs_root_index()
    upsert_region_link_in_root_index(region_slug, region_title)
    ensure_region_index(region_slug, region_title)

    if args.all:
        csv_files = list_region_csvs(region_slug)
        if not csv_files:
            raise SystemExit(f"❌ No CSV files found in {CSV_ROOT / region_slug}")
        for csv_path in csv_files:
            process_one_csv(api_key, region_slug, region_title, context, csv_path, args.sleep, generate_kml)
        print("\n🎉 Finished processing ALL CSVs for region.")
        return

    if not args.csv:
        raise SystemExit("❌ Please specify a CSV file name (or use --all).")

    csv_path = find_csv_path(args.csv, region_slug)
    process_one_csv(api_key, region_slug, region_title, context, csv_path, args.sleep, generate_kml)
    print("\n🎉 Done!")


if __name__ == "__main__":
    main()