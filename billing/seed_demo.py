#!/usr/bin/env python3
"""
Generate a synthetic 10-unit SQLite demo database (demo.db) across Building A & Building B
with fictional tenants, synthetic utility rates, and 2 months of meter readings so
`billing_cli.py status`, `billing_cli.py bill`, and `google_sync.py --dry-run` work out-of-the-box.
"""

import argparse
import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(os.getenv("PROPERTY_BILLING_DIR", Path(__file__).resolve().parent))
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def seed_database(db_path: Path, reset: bool = True) -> None:
    if reset and db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{db_path}{suffix}")
            if p.exists():
                p.unlink()

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")

    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(schema_sql)

    settings = [
        ("business_name", "Coastal Palms Demo"),
        ("phone", "+84 000 000 000"),
        ("email", "ops@example.com"),
        ("bank_id", "DEMO_BANK"),
        ("bank_account", "0000000000"),
        ("bank_holder", "PROPERTY MANAGEMENT DEMO"),
        ("elec_rate_long", "4500"),
        ("elec_rate_short", "4500"),
        ("water_rate", "15000"),
        ("bottle_rate", "50000"),
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        settings,
    )

    units = [
        ("A-101", "Building A", "100 Oak Street, Coastal City, Vietnam", 1, 8500000, 500000),
        ("A-102", "Building A", "100 Oak Street, Coastal City, Vietnam", 1, 8000000, 500000),
        ("A-103", "Building A", "100 Oak Street, Coastal City, Vietnam", 1, 9000000, 500000),
        ("A-104", "Building A", "100 Oak Street, Coastal City, Vietnam", 1, 8500000, 500000),
        ("A-105", "Building A", "100 Oak Street, Coastal City, Vietnam", 1, 8500000, 500000),
        ("B-201", "Building B", "200 Pine Avenue, Coastal City, Vietnam", 2, 12000000, 750000),
        ("B-202", "Building B", "200 Pine Avenue, Coastal City, Vietnam", 2, 12500000, 750000),
        ("B-203", "Building B", "200 Pine Avenue, Coastal City, Vietnam", 2, 13000000, 750000),
        ("B-204", "Building B", "200 Pine Avenue, Coastal City, Vietnam", 2, 12000000, 750000),
        ("B-205", "Building B", "200 Pine Avenue, Coastal City, Vietnam", 2, 12000000, 750000),
    ]
    conn.executemany(
        """INSERT INTO units (unit_id, building, address, bedrooms, default_rent_vnd, default_cleaning_vnd)
           VALUES (?, ?, ?, ?, ?, ?)""",
        units,
    )

    # Include an archived prior lease on A-101 to demonstrate lease-history tracking
    leases = [
        ("A-101", "Alex Morgan", "GB", "2A", "2025-11-01", "2026-05-01", 8000000, 4500, 15000, 50000, 500000, 8000000, 0, "Initial 6-month lease"),
        ("A-101", "Alex Morgan", "GB", "2A", "2026-05-01", "2027-05-01", 8500000, 4500, 15000, 50000, 500000, 8000000, 1, "Renewed 12-month term"),
        ("A-102", "Linh Tran", "VN", "1A", "2026-03-10", "2027-03-10", 8000000, 4500, 15000, 50000, 0, 8000000, 1, "Self-cleaning agreement"),
        ("A-103", "Elena Ivanova", "RU", "2A + 1K", "2026-06-15", "2027-01-15", 9000000, 4500, 15000, 50000, 500000, 9000000, 1, "Corner unit + extra child"),
        ("A-104", "Jisoo Park", "KR", "1A", "2026-08-01", "", 8500000, 4500, 15000, 50000, 500000, 8500000, 1, "Open-ended monthly"),
        ("A-105", "David Chen", "SG", "2A", "2026-09-01", "2027-03-01", 8500000, 4500, 15000, 50000, 500000, 8500000, 1, ""),
        ("B-201", "Sarah Jenkins", "AU", "2A", "2026-04-04", "2027-04-04", 12000000, 4500, 15000, 50000, 750000, 12000000, 1, ""),
        ("B-202", "Hana Nguyen", "VN", "2A + 1K", "2026-05-14", "2027-05-14", 12500000, 4500, 15000, 50000, 750000, 12500000, 1, "Blackout Wednesday; fixed 10:30 cleaning slot"),
        ("B-203", "Dmitry Volkov", "RU", "3A", "2026-07-09", "2027-01-09", 13000000, 4500, 15000, 50000, 750000, 13000000, 1, "Short-stay 6mo rate"),
        ("B-204", "Lucas Weber", "DE", "2A", "2026-09-12", "", 12000000, 4500, 15000, 50000, 0, 12000000, 1, "Self-cleaning agreement"),
    ]
    conn.executemany(
        """INSERT INTO leases (
               unit_id, tenant_name, nationality, guests, check_in, check_out,
               monthly_rent_vnd, elec_rate_vnd, water_rate_vnd, bottle_rate_vnd,
               cleaning_fee_vnd, deposit_vnd, active, notes
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        leases,
    )

    # 2 months of staggered meter readings (September & October 2026)
    readings = [
        ("A-101", "2026-09-26", 1010.0, 86.0, 2, "September reading"),
        ("A-101", "2026-10-26", 1210.0, 98.0, 3, "October reading"),
        ("A-102", "2026-09-10", 2400.0, 142.0, 1, "September reading"),
        ("A-102", "2026-10-10", 2585.0, 151.0, 2, "October reading"),
        ("A-103", "2026-09-15", 3120.0, 205.0, 4, "September reading"),
        ("A-103", "2026-10-15", 3410.0, 221.0, 4, "October reading"),
        ("A-104", "2026-09-01", 890.0, 64.0, 2, "September reading"),
        ("A-104", "2026-10-01", 1045.0, 72.0, 1, "October reading"),
        ("A-105", "2026-09-01", 510.0, 31.0, 2, "Move-in baseline"),
        ("A-105", "2026-10-01", 720.0, 42.0, 3, "October reading"),
        ("B-201", "2026-09-04", 5410.0, 310.0, 4, "September reading"),
        ("B-201", "2026-10-04", 5820.0, 326.0, 5, "October reading"),
        ("B-202", "2026-09-14", 6200.0, 405.0, 3, "September reading"),
        ("B-202", "2026-10-14", 6610.0, 422.0, 4, "October reading"),
        ("B-203", "2026-09-09", 7100.0, 480.0, 6, "September reading"),
        ("B-203", "2026-10-09", 7720.0, 501.0, 5, "October reading"),
        ("B-204", "2026-09-12", 4120.0, 260.0, 2, "September reading"),
        ("B-204", "2026-10-12", 4395.0, 273.0, 2, "October reading"),
        ("B-205", "2026-09-30", 1900.0, 115.0, 0, "Vacant unit check"),
        ("B-205", "2026-10-30", 1908.0, 116.0, 0, "Vacant unit check"),
    ]
    conn.executemany(
        """INSERT INTO meter_readings (unit_id, reading_date, elec_kwh, water_m3, bottles_19l, notes, recorded_by)
           VALUES (?, ?, ?, ?, ?, ?, 'seed-demo')""",
        readings,
    )

    # Seed one prior-cycle UNPAID invoice on A-101 so issuing a new bill demonstrates auto-PAID closure
    conn.execute(
        """INSERT INTO invoices (
             invoice_id, unit_id, lease_id, billing_period, issue_date, prev_date,
             prev_elec, curr_elec, elec_used, elec_rate, elec_cost,
             prev_water, curr_water, water_used, water_rate, water_cost,
             bottles_qty, bottle_rate, bottle_cost,
             rent_vnd, cleaning_vnd, surcharge_vnd, total_vnd, status, pdf_path, png_path
           ) VALUES (
             'INV-A101-20261026', 'A-101', 2, '2026-10', '2026-10-26', '2026-09-26',
             1010.0, 1210.0, 200.0, 4500, 900000,
             86.0, 98.0, 12.0, 15000, 180000,
             3, 50000, 150000,
             8500000, 500000, 0, 10230000, 'UNPAID', '', ''
           )"""
    )

    conn.commit()
    conn.close()
    print(f"OK: Seeded synthetic demo database at {db_path} (10 units, 9 active leases, 20 meter readings, 1 prior invoice)")


def main():
    parser = argparse.ArgumentParser(description="Seed synthetic demo SQLite database for hermes-property-ops.")
    parser.add_argument(
        "--db",
        default=os.getenv("PROPERTY_BILLING_DB", str(BASE_DIR / "demo.db")),
        help="Target SQLite DB path (default: $PROPERTY_BILLING_DB or billing/demo.db)",
    )
    parser.add_argument("--no-reset", action="store_true", help="Do not delete existing DB before seeding")
    args = parser.parse_args()
    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    seed_database(db_path, reset=not args.no_reset)


if __name__ == "__main__":
    main()
