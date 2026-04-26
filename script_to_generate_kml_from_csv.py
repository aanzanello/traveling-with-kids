#!/usr/bin/env python3
import csv
import os
import sys
import time
from pathlib import Path
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

import requests
from dotenv import load_dotenv


# =========================================================
# 1) CONFIG: CSV to process if you DO NOT pass one as CLI arg
# =========================================================
CSV_FILENAME = "laghi.csv"   # <-- change this OR run: python3 script_to_generate_kml_from_csv.py laghi.csv


# =========================================================
# 2) GOOGLE CONFIG (bias to reduce ambiguity)
# =========================================================
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
DEFAULT_CONTEXT = "Trentino Alto Adige, Italy"
REGION = "it"
LANGUAGE = "it"
SLEEP_SECONDS = 0.12


# =========================================================
# 3) PATHS: project root = directory where this script is located
# =========================================================
PROJECT_DIR = Path(__file__).resolve().parent
ENV_PATH = PROJECT_DIR / ".env"
KML_DIR = PROJECT_DIR / "kml"   # <-- requested output folder


def load_api_key() -> str:
    """Load GOOGLE_MAPS_API_KEY from .env in project root."""
    load_dotenv(dotenv_path=ENV_PATH)
    api_key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not api_key:
        raise SystemExit(
            "❌ Missing GOOGLE_MAPS_API_KEY.\n"
            f"   Check file: {ENV_PATH}\n"
            "   It must contain a line like:\n"
            "   GOOGLE_MAPS_API_KEY=AIzaSy....\n"
        )
    return api_key


def ensure_context(q: str) -> str:
    """Add Trentino Alto Adige context to reduce ambiguous results."""
    if not q:
        return q
    if DEFAULT_CONTEXT.lower() in q.lower():
        return q
    return f"{q}, {DEFAULT_CONTEXT}"


def geocode(query: str, api_key: str) -> dict:
    """Call Google Geocoding API and return basic info."""
    params = {
        "address": query,
        "key": api_key,
        "region": REGION,
        "language": LANGUAGE,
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


def build_google_maps_place_url(name: str, place_id: str) -> str:
    """
    Build a Google Maps URL that opens the specific place page (photos/reviews/etc.).
    Uses the official Maps URLs format with query + query_place_id. [1](https://developers.google.com/maps/documentation/javascript/advanced-markers/add-marker)[2](https://expertbeacon.com/marking-the-way-a-guide-to-google-maps-markers-with-javascript/)
    """
    q = quote_plus(name or "place")
    pid = quote_plus(place_id or "")
    return f"https://www.google.com/maps/search/?api=1&query={q}&query_place_id={pid}"


def kml_text(parent: ET.Element, tag: str, text: str) -> ET.Element:
    el = ET.SubElement(parent, tag)
    el.text = text
    return el


def add_placemark(parent: ET.Element, item: dict) -> None:
    pm = ET.SubElement(parent, "Placemark")
    display_name = item.get("name") or item.get("query") or "Unnamed"
    kml_text(pm, "name", display_name)

    # Build description as HTML (My Maps will show clickable links)
    desc_lines = []

    if item.get("localita"):
        desc_lines.append(f"<b>Località:</b> {item['localita']}<br/>")

    if item.get("formatted_address"):
        desc_lines.append(f"<b>Address:</b> {item['formatted_address']}<br/>")

    # Add "Open in Google Maps" link (full place card)
    place_id = item.get("place_id", "")
    if place_id:
        maps_url = build_google_maps_place_url(display_name, place_id)
        desc_lines.append(f'<a href="{maps_url}" target="_blank">Open in Google Maps</a><br/>')

    # If something went wrong, include error message
    if item.get("error_message"):
        desc_lines.append(f"<br/><b>Error:</b> {item['error_message']}")

    if desc_lines:
        # Wrap in CDATA to preserve HTML
        desc_html = "<![CDATA[" + "".join(desc_lines) + "]]>"
        kml_text(pm, "description", desc_html)

    point = ET.SubElement(pm, "Point")
    # KML uses lon,lat order
    kml_text(point, "coordinates", f"{item['lng']},{item['lat']},0")


def build_kml(items: list, document_name: str) -> ET.ElementTree:
    """
    Simple KML with one folder 'Places'.
    """
    kml = ET.Element("kml", xmlns="http://www.opengis.net/kml/2.2")
    doc = ET.SubElement(kml, "Document")
    kml_text(doc, "name", document_name)

    folder = ET.SubElement(doc, "Folder")
    kml_text(folder, "name", "Places")

    for it in items:
        add_placemark(folder, it)

    return ET.ElementTree(kml)


def read_places_csv(path: Path) -> list:
    """
    Reads CSV with headers:
      Nome;Località   OR   Nome,Località
    Auto-detect delimiter between ';' and ','.
    Returns a list of dict:
      { name: ..., localita: ... }
    """
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(4096)

    delimiter = ";" if sample.count(";") > sample.count(",") else ","

    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for raw in reader:
            nome = (raw.get("Nome") or raw.get("NOME") or "").strip()
            localita = (raw.get("Località") or raw.get("Localita") or raw.get("LOCALITÀ") or raw.get("LOCALITA") or "").strip()

            if not nome and not localita:
                continue

            rows.append({"name": nome, "localita": localita})

    return rows


def main():
    api_key = load_api_key()

    # Choose CSV:
    # - If passed as argument: python3 script.py laghi.csv
    # - Else use CSV_FILENAME above
    csv_name = sys.argv[1] if len(sys.argv) > 1 else CSV_FILENAME
    csv_path = PROJECT_DIR / csv_name

    if not csv_path.exists():
        available = sorted([p.name for p in PROJECT_DIR.glob("*.csv")])
        raise SystemExit(
            f"❌ File not found: {csv_path}\n"
            "📄 CSV files available in this directory:\n" +
            "\n".join(f" - {x}" for x in available[:300])
        )

    # Ensure output folder exists
    KML_DIR.mkdir(parents=True, exist_ok=True)

    # Output names: same base name as CSV
    out_kml = KML_DIR / f"{csv_path.stem}.kml"
    out_log = KML_DIR / f"{csv_path.stem}_geocoded_log.csv"

    print(f"📂 Project dir: {PROJECT_DIR}")
    print(f"📄 Input CSV:   {csv_path.name}")
    print(f"🗺️ Output KML:  {out_kml}  (saved under ./kml/)")
    print(f"📄 Output LOG:  {out_log}  (saved under ./kml/)")
    print("✅ Starting...")

    places = read_places_csv(csv_path)
    if not places:
        raise SystemExit("⚠️ No valid rows found (Nome/Località empty).")

    geocoded_log = []
    ok_items = []

    for i, row in enumerate(places, start=1):
        nome = row.get("name", "")
        localita = row.get("localita", "")

        # Query: "Nome, Località" or whichever is available
        if nome and localita:
            query = f"{nome}, {localita}"
        else:
            query = nome or localita

        query_full = ensure_context(query)
        res = geocode(query_full, api_key)

        out = {
            "name": nome,
            "localita": localita,
            "query": query_full,
            "status": res.get("status", ""),
            "formatted_address": res.get("formatted_address", ""),
            "lat": res.get("lat", ""),
            "lng": res.get("lng", ""),
            "place_id": res.get("place_id", ""),
            "error_message": res.get("error_message", ""),
        }

        geocoded_log.append(out)
        print(f"[{i}] {query_full} -> {out['status']}")

        if out["status"] == "OK":
            ok_items.append(out)

        time.sleep(SLEEP_SECONDS)

    # Save log CSV (in ./kml/)
    with open(out_log, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(geocoded_log[0].keys()))
        w.writeheader()
        w.writerows(geocoded_log)

    # Save KML with only OK items (in ./kml/)
    doc_name = csv_path.stem
    kml_tree = build_kml(ok_items, document_name=doc_name)
    kml_tree.write(out_kml, encoding="utf-8", xml_declaration=True)

    print("\n🎉 Done!")
    print(f"✅ KML created: {out_kml}")
    print(f"📄 Log created: {out_log}")
    print(f"📌 Total rows: {len(places)} | OK: {len(ok_items)} | Errors: {len(places) - len(ok_items)}")
    print("➡️ Import the KML into Google My Maps (Import → Upload).")


if __name__ == "__main__":
    main()