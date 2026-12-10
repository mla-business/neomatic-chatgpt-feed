#!/usr/bin/env python3
"""Convertit le flux Google Merchant (XML) en flux produits ChatGPT (.jsonl.gz).

Usage :
    python3 convert_feed.py google-merchant.xml chatgpt-products.jsonl.gz --country FR

Aucune dépendance externe. --country doit correspondre au marché confirmé par
OpenAI (au 30/11/2026, l'import standard ne cible officiellement que les US).
"""
import argparse
import gzip
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter

G = "{http://base.google.com/ns/1.0}"
AVAILABILITY = {"in_stock", "out_of_stock", "pre_order", "backorder", "unknown"}
AVAILABILITY_ALIASES = {"preorder": "pre_order", "in stock": "in_stock", "out of stock": "out_of_stock"}
MONEY = re.compile(r"^\d+(\.\d{1,2})? [A-Z]{3}$")


def text(node, tag):
    value = node.findtext(tag)
    return " ".join(value.split()) if value else ""


def valid_gtin(code):
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in code]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits[:-1])))
    return (10 - total % 10) % 10 == digits[-1]


def positive_money(value):
    return bool(MONEY.match(value)) and float(value.split()[0]) > 0


def convert(item, country):
    """Retourne (ligne, None) ou (None, motif du rejet)."""
    availability = text(item, G + "availability")
    availability = AVAILABILITY_ALIASES.get(availability, availability)
    row = {
        "item_id": text(item, G + "id"),
        "title": text(item, "title")[:150],
        "description": text(item, "description")[:5000],
        "url": text(item, "link"),
        "brand": text(item, G + "brand"),
        "seller_name": "Neomatic",
        "image_url": text(item, G + "image_link"),
        "availability": availability,
        "price": text(item, G + "price"),
        "target_countries": [country],
        "store_country": country,
    }
    for key, value in row.items():
        if not value:
            return None, f"champ obligatoire vide : {key}"
    if availability not in AVAILABILITY:
        return None, "disponibilité non reconnue"
    if not positive_money(row["price"]):
        return None, "prix invalide ou nul"
    for key in ("url", "image_url"):
        if not row[key].startswith(("https://", "http://")):
            return None, f"{key} non absolue"

    row["seller_url"] = "https://www.neomatic.fr"
    row["is_eligible_search"] = True

    gtin = text(item, G + "gtin")
    if valid_gtin(gtin):
        row["gtin"] = gtin
    optional = {
        "mpn": text(item, G + "mpn"),
        "condition": text(item, G + "condition"),
        "group_id": text(item, G + "item_group_id"),
        "product_category": text(item, G + "product_type"),
    }
    row.update({k: v for k, v in optional.items() if v and not (k == "group_id" and v == row["item_id"])})

    sale = text(item, G + "sale_price")
    if positive_money(sale) and sale.split()[1] == row["price"].split()[1]:
        if float(sale.split()[0]) < float(row["price"].split()[0]):
            row["sale_price"] = sale

    for shipping in item.findall(G + "shipping"):
        cost = text(shipping, G + "price")
        if text(shipping, G + "country") == country and MONEY.match(cost):
            row["shipping_price"] = cost
            break
    return row, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("output")
    parser.add_argument("--country", required=True, help="code ISO à 2 lettres, ex. FR")
    args = parser.parse_args()

    # Un même item_id peut apparaître deux fois : on garde l'entrée au titre
    # le plus complet (en général celle qui contient la dimension).
    best, rejected = {}, Counter()
    for _, node in ET.iterparse(args.source):
        if node.tag != "item":
            continue
        row, reason = convert(node, args.country)
        if row:
            current = best.get(row["item_id"])
            if current:
                rejected["item_id en double"] += 1
            if not current or len(row["title"]) > len(current["title"]):
                best[row["item_id"]] = row
        else:
            rejected[reason] += 1
        node.clear()

    written = len(best)
    tmp = args.output + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as out:
        for row in best.values():
            out.write(json.dumps(row, ensure_ascii=False) + "\n")

    if not written:
        os.remove(tmp)
        sys.exit("Aucun produit converti : l'ancien fichier est conservé.")
    os.replace(tmp, args.output)  # remplacement atomique : jamais de fichier à moitié écrit
    print(f"{written} produits écrits, {sum(rejected.values())} rejetés")
    for reason, count in rejected.most_common():
        print(f"  {count}  {reason}")


if __name__ == "__main__":
    main()
