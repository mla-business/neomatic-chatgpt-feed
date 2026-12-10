#!/usr/bin/env python3
"""Télécharge le XML, le convertit, contrôle le résultat, puis remplace l'ancien flux.

Usage : python3 -I update_feed.py [--accept-drop]
"""
import gzip
import json
import logging
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

URL = "https://www.neomatic.fr/storage/feeds/google-merchant.xml"
BASE = Path(__file__).resolve().parent
DATA, OUTPUT = BASE / "data", BASE / "output"
FINAL = OUTPUT / "chatgpt-products.jsonl.gz"
REQUIRED = ("item_id", "title", "description", "url", "brand", "seller_name",
            "image_url", "availability", "price", "target_countries", "store_country")
MAX_DROP = 0.10      # refus si 10 % de produits en moins que le dernier bon flux
MIN_COVERAGE = 0.95  # refus si moins de 95 % des références du XML sont converties


def count_lines(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return sum(1 for _ in f)


def source_ids(path):
    ids = set()
    for _, node in ET.iterparse(path):
        if node.tag == "item":
            ids.add((node.findtext("{http://base.google.com/ns/1.0}id") or "").strip())
            node.clear()
    return len(ids)


def check(path):
    seen = set()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            row = json.loads(line)
            missing = [k for k in REQUIRED if not row.get(k)]
            if missing:
                raise ValueError(f"ligne {number} : champs manquants {missing}")
            if row["item_id"] in seen:
                raise ValueError(f"ligne {number} : item_id en double")
            if not row["price"].endswith(" EUR") or row["store_country"] != "FR":
                raise ValueError(f"ligne {number} : prix hors EUR ou pays hors FR")
            seen.add(row["item_id"])
    return len(seen)


def run():
    DATA.mkdir(exist_ok=True)
    source, candidate = DATA / "google-merchant.xml", DATA / "candidate.jsonl.gz"
    candidate.unlink(missing_ok=True)

    request = urllib.request.Request(URL, headers={"User-Agent": "feed-updater"})
    with urllib.request.urlopen(request, timeout=120) as response, open(source, "wb") as out:
        logging.info("XML daté du : %s", response.headers.get("Last-Modified", "inconnu"))
        while chunk := response.read(1 << 20):
            out.write(chunk)

    result = subprocess.run(
        [sys.executable, "-I", str(BASE / "convert_feed.py"), str(source), str(candidate),
         "--country", "FR"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("conversion échouée : " + result.stderr.strip()[-500:])
    logging.info(result.stdout.strip())

    count, total = check(candidate), source_ids(source)
    logging.info("%d produits contrôlés pour %d références dans le XML", count, total)
    if count < total * MIN_COVERAGE:
        raise ValueError(f"seulement {count} produits sur {total} références du XML")
    if FINAL.exists() and "--accept-drop" not in sys.argv:
        previous = count_lines(FINAL)
        if count < previous * (1 - MAX_DROP):
            raise ValueError(f"chute du nombre de produits : {previous} -> {count}")
    candidate.replace(FINAL)  # remplacement atomique
    logging.info("OK : %s mis à jour", FINAL)


if __name__ == "__main__":
    OUTPUT.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(BASE / "feed.log"), logging.StreamHandler()])
    try:
        run()
    except Exception as error:
        logging.error("ÉCHEC, l'ancien flux est conservé : %s", error)
        if sys.platform == "darwin":
            subprocess.run(["osascript", "-e", 'display notification "Échec : voir feed.log" '
                            'with title "Flux ChatGPT"'])
        sys.exit(1)
