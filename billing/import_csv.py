#!/usr/bin/env python3
"""
Batch CSV importer for baseline and historical meter readings.
Accepts both DD/MM/YYYY and YYYY-MM-DD dates and normalizes to ISO YYYY-MM-DD.
"""
import csv
import os
import sqlite3
import sys

BASE_DIR = os.getenv("PROPERTY_BILLING_DIR", os.path.dirname(os.path.abspath(__file__)))


def resolve_db_path() -> str:
    explicit = os.getenv("PROPERTY_BILLING_DB")
    if explicit:
        return explicit if os.path.isabs(explicit) else os.path.join(BASE_DIR, explicit)
    primary = os.path.join(BASE_DIR, "property_billing.db")
    demo = os.path.join(BASE_DIR, "demo.db")
    if os.path.exists(primary):
        return primary
    if os.path.exists(demo):
        return demo
    return primary


DB_PATH = resolve_db_path()
CSV_PATH = sys.argv[1] if len(sys.argv) > 1 else os.path.join(BASE_DIR, "baseline_readings.csv")

if not os.path.exists(CSV_PATH):
    sys.exit(f"File not found: {CSV_PATH}")

if not os.path.exists(DB_PATH):
    sys.exit(f"Database not found: {DB_PATH}")

conn = sqlite3.connect(DB_PATH, timeout=15.0)
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA busy_timeout=15000")
cur = conn.cursor()

valid_units = {r[0] for r in cur.execute("SELECT unit_id FROM units")}


def parse_date(raw: str) -> str:
    raw = raw.strip()
    parts = raw.split("/")
    if len(parts) == 3:
        return f"{parts[2]}-{int(parts[1]):02d}-{int(parts[0]):02d}"
    return raw


count = 0
with open(CSV_PATH, "r", encoding="utf-8") as f:
    reader = csv.reader(f)
    header = next(reader, None)
    for row in reader:
        if not row or not row[0] or row[0].startswith("#"):
            continue
        unit = row[0].strip()
        if unit not in valid_units:
            print(f"Skipping unknown unit: '{unit}'")
            continue
        raw_date = row[1].strip() if len(row) > 1 else ""
        elec = row[2].strip() if len(row) > 2 else ""
        water = row[3].strip() if len(row) > 3 else ""
        # CSV column is `bottles_19l` (legacy identifier retained for backwards compatibility)
        bottles = row[4].strip() if len(row) > 4 else "0"
        notes = row[5].strip() if len(row) > 5 else ""

        if not elec or not water or not raw_date:
            continue

        date = parse_date(raw_date)

        try:
            e_val = float(elec)
            w_val = float(water)
            b_val = int(bottles) if bottles else 0
        except ValueError:
            continue

        exists = cur.execute(
            "SELECT reading_id FROM meter_readings WHERE unit_id = ? AND reading_date = ?",
            (unit, date),
        ).fetchone()

        if exists:
            cur.execute(
                "UPDATE meter_readings SET elec_kwh = ?, water_m3 = ?, bottles_19l = ?, notes = ? WHERE reading_id = ?",
                (e_val, w_val, b_val, notes, exists[0]),
            )
        else:
            cur.execute(
                "INSERT INTO meter_readings (unit_id, reading_date, elec_kwh, water_m3, bottles_19l, notes, recorded_by) VALUES (?, ?, ?, ?, ?, ?, 'csv-import')",
                (unit, date, e_val, w_val, b_val, notes),
            )
        count += 1

conn.commit()
print(f"OK: Imported/updated {count} meter readings into {DB_PATH}")
