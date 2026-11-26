#!/usr/bin/env python3
"""
Google Workspace (`gws`) sync for Property Operations.

SQLite (`property_billing.db` / `demo.db`) remains the single source of truth.
This script mirrors operational artifacts to Google Workspace idempotently via
Hermes' `gws_bridge.py` + the Google Workspace CLI (`gws`):

  1. Drive Archive (`drive`):
     Ensures `<ROOT_FOLDER>/Invoices/<YYYY-MM>` exists and uploads every
     official invoice PDF + PNG referenced by the `invoices` table (skips
     already-uploaded filenames and ignores local scratch backups).
     Uses `cwd=str(p.parent)` with relative `--upload p.name` to satisfy `gws`'s
     cwd path-containment validation.

  2. Live Billing Mirror Sheet (`sheets`):
     Creates (once) or refreshes a read-only Google Sheet inside `<ROOT_FOLDER>`
     with 3 tabs: `Active Leases`, `Invoices`, and `Rent History`.

  3. Operational Calendar (`calendar`):
     Upserts recurring monthly meter-reading reminders (staggered by unit) and
     upcoming lease check-out/renewal reminders onto the target Google Calendar
     using `extendedProperties.private.ops_sync_key` (zero duplicates on re-run).

Usage:
  python3 integrations/google_sync.py all [--dry-run]
  python3 integrations/google_sync.py drive [--dry-run] [--period 2026-11]
  python3 integrations/google_sync.py sheets [--dry-run]
  python3 integrations/google_sync.py calendar [--dry-run] [--calendar-id <ID>]
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Force IPv4 on hosts where IPv6 is blackholed (prevents silent hangs on googleapis.com)
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda h, p, f=0, t=0, pr=0, fl=0: _orig_getaddrinfo(h, p, socket.AF_INET, t, pr, fl)

TZ_LOCAL = timezone(timedelta(hours=7))
REPO_ROOT = Path(__file__).resolve().parent.parent
BASE_DIR = Path(os.getenv("PROPERTY_BILLING_DIR", REPO_ROOT / "billing"))


def resolve_db_path() -> Path:
    explicit = os.getenv("PROPERTY_BILLING_DB")
    if explicit:
        p = Path(explicit)
        return p if p.is_absolute() else BASE_DIR / p
    primary = BASE_DIR / "property_billing.db"
    demo = BASE_DIR / "demo.db"
    if primary.exists():
        return primary
    if demo.exists():
        return demo
    return primary


DB_PATH = resolve_db_path()
GWS_BRIDGE = os.getenv(
    "GWS_BRIDGE",
    os.path.expanduser("~/.hermes/skills/productivity/google-workspace/scripts/gws_bridge.py"),
)
DEFAULT_ROOT_FOLDER = os.getenv("PROPERTY_GWS_ROOT_FOLDER", "Property Ops Demo")
DEFAULT_SHEET_TITLE = os.getenv("PROPERTY_GWS_SHEET_TITLE", "Property Ops — Live Billing Mirror")
DEFAULT_CALENDAR_ID = os.getenv("PROPERTY_GWS_CALENDAR_ID", "primary")

# Staggered monthly meter-reading schedule (day_of_month, label, units_csv)
# day_of_month == -1 means last day of month (30th / month-end)
DEFAULT_METER_SCHEDULE: list[tuple[int, str, str]] = [
    (1, "Day 01", "A-104, A-105"),
    (4, "Day 04", "B-201"),
    (9, "Day 09-10", "B-203 (Bldg B); A-102 (Bldg A)"),
    (12, "Day 12", "B-204"),
    (14, "Day 14", "B-202"),
    (15, "Day 15", "A-103"),
    (26, "Day 26", "A-101"),
    (-1, "Day 30 / Month-End", "B-205"),
]


def connect_db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        sys.exit(
            f"ERROR: Database not found at {DB_PATH}.\n"
            f"Run `python3 billing/seed_demo.py` first or set PROPERTY_BILLING_DB."
        )
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row and row["value"] else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def gws_available() -> bool:
    token_path = Path(os.getenv("HERMES_HOME", os.path.expanduser("~/.hermes"))) / "google_token.json"
    return Path(GWS_BRIDGE).is_file() and token_path.is_file()


def gws_call(*args: str, cwd: str | None = None) -> Any:
    """Invoke `gws` through Hermes' IPv4-safe `gws_bridge.py` and parse JSON output."""
    cmd = [sys.executable, GWS_BRIDGE, *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if proc.returncode != 0:
        raise RuntimeError(
            f"gws failed ({proc.returncode}): {' '.join(args[:4])}\n"
            f"STDERR: {proc.stderr.strip()}\nSTDOUT: {proc.stdout.strip()[:400]}"
        )
    out = proc.stdout.strip()
    if not out:
        return {}
    return json.loads(out)


def _drive_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


def ensure_drive_folder(name: str, parent_id: str | None = None, dry_run: bool = False) -> str:
    if (parent_id and parent_id.startswith("DRY_FOLDER_")) or (dry_run and not gws_available()):
        print(f"  [dry-run] would ensure Drive folder: {name} (parent={parent_id or 'root'})")
        return f"DRY_FOLDER_{name}"

    q = (
        f"mimeType='application/vnd.google-apps.folder' "
        f"and name='{_drive_escape(name)}' and trashed=false"
    )
    if parent_id:
        q += f" and '{parent_id}' in parents"
    try:
        res = gws_call(
            "drive",
            "files",
            "list",
            "--params",
            json.dumps({"q": q, "fields": "files(id,name)", "pageSize": 10}),
        )
    except RuntimeError:
        if dry_run:
            print(f"  [dry-run/offline] would ensure Drive folder: {name} (parent={parent_id or 'root'})")
            return f"DRY_FOLDER_{name}"
        raise

    files = res.get("files") or []
    if files:
        return files[0]["id"]
    if dry_run:
        print(f"  [dry-run] would create Drive folder: {name} (parent={parent_id or 'root'})")
        return f"DRY_FOLDER_{name}"
    body: dict[str, Any] = {
        "name": name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    if parent_id:
        body["parents"] = [parent_id]
    created = gws_call(
        "drive",
        "files",
        "create",
        "--params",
        json.dumps({"fields": "id,name,webViewLink"}),
        "--json",
        json.dumps(body),
    )
    print(f"  + Created Drive folder: {name} ({created['id']})")
    return created["id"]


def list_drive_filenames(folder_id: str, dry_run: bool = False) -> dict[str, str]:
    if folder_id.startswith("DRY_FOLDER_") or (dry_run and not gws_available()):
        return {}
    q = f"'{folder_id}' in parents and trashed=false"
    try:
        res = gws_call(
            "drive",
            "files",
            "list",
            "--params",
            json.dumps({"q": q, "fields": "files(id,name)", "pageSize": 200}),
        )
        return {f["name"]: f["id"] for f in (res.get("files") or [])}
    except RuntimeError:
        if dry_run:
            return {}
        raise


def sync_drive(
    conn: sqlite3.Connection,
    *,
    dry_run: bool = False,
    period: str | None = None,
) -> dict[str, Any]:
    print("[Drive] Syncing official invoice PDFs & PNGs...")
    root_id = get_setting(conn, "gws_drive_root_id")
    if not root_id:
        root_id = ensure_drive_folder(DEFAULT_ROOT_FOLDER, dry_run=dry_run)
        if not dry_run:
            set_setting(conn, "gws_drive_root_id", root_id)

    invoices_root_id = get_setting(conn, "gws_drive_invoices_id")
    if not invoices_root_id:
        invoices_root_id = ensure_drive_folder("Invoices", parent_id=root_id, dry_run=dry_run)
        if not dry_run:
            set_setting(conn, "gws_drive_invoices_id", invoices_root_id)

    sql = (
        "SELECT invoice_id, unit_id, billing_period, issue_date, pdf_path, png_path "
        "FROM invoices "
    )
    params: list[Any] = []
    if period:
        sql += "WHERE billing_period = ? "
        params.append(period)
    sql += "ORDER BY billing_period, issue_date, invoice_id"
    rows = conn.execute(sql, params).fetchall()

    period_folders: dict[str, str] = {}
    existing_cache: dict[str, dict[str, str]] = {}
    uploaded = 0
    skipped = 0
    missing_local = 0

    for row in rows:
        bp = row["billing_period"] or (row["issue_date"][:7] if row["issue_date"] else "unknown")
        if bp not in period_folders:
            period_folders[bp] = ensure_drive_folder(bp, parent_id=invoices_root_id, dry_run=dry_run)
            existing_cache[bp] = list_drive_filenames(period_folders[bp], dry_run=dry_run)

        folder_id = period_folders[bp]
        existing = existing_cache[bp]

        for col, mime in (("pdf_path", "application/pdf"), ("png_path", "image/png")):
            raw_path = row[col]
            if not raw_path:
                continue
            p = Path(raw_path)
            if not p.is_file():
                missing_local += 1
                continue
            if p.name in existing:
                skipped += 1
                continue
            if dry_run:
                print(f"  [dry-run] would upload {bp}/{p.name}")
                uploaded += 1
                continue
            # gws validates --upload paths against cwd; run from p.parent with relative p.name
            res = gws_call(
                "drive",
                "files",
                "create",
                "--params",
                json.dumps({"fields": "id,name"}),
                "--json",
                json.dumps({"name": p.name, "parents": [folder_id]}),
                "--upload",
                p.name,
                "--upload-content-type",
                mime,
                cwd=str(p.parent),
            )
            existing[p.name] = res["id"]
            uploaded += 1
            print(f"  + Uploaded {bp}/{p.name} ({res['id']})")

    summary = {
        "root_folder_id": root_id,
        "invoices_folder_id": invoices_root_id,
        "uploaded": uploaded,
        "skipped_existing": skipped,
        "missing_local": missing_local,
    }
    print(f"[Drive] Done: {json.dumps(summary)}")
    return summary


def ensure_mirror_sheet(conn: sqlite3.Connection, root_folder_id: str, dry_run: bool = False) -> str:
    sheet_id = get_setting(conn, "gws_sheet_id")
    if sheet_id:
        return sheet_id

    if not root_folder_id.startswith("DRY_FOLDER_") and not (dry_run and not gws_available()):
        q = (
            f"mimeType='application/vnd.google-apps.spreadsheet' "
            f"and name='{_drive_escape(DEFAULT_SHEET_TITLE)}' "
            f"and '{root_folder_id}' in parents and trashed=false"
        )
        try:
            found = gws_call(
                "drive",
                "files",
                "list",
                "--params",
                json.dumps({"q": q, "fields": "files(id,name)", "pageSize": 5}),
            ).get("files") or []
            if found:
                sheet_id = found[0]["id"]
                if not dry_run:
                    set_setting(conn, "gws_sheet_id", sheet_id)
                return sheet_id
        except RuntimeError:
            if not dry_run:
                raise

    if dry_run:
        print(f"  [dry-run] would create Google Sheet: {DEFAULT_SHEET_TITLE}")
        return "DRY_SHEET_ID"

    body = {
        "properties": {"title": DEFAULT_SHEET_TITLE},
        "sheets": [
            {"properties": {"title": "Active Leases", "gridProperties": {"frozenRowCount": 2}}},
            {"properties": {"title": "Invoices", "gridProperties": {"frozenRowCount": 2}}},
            {"properties": {"title": "Rent History", "gridProperties": {"frozenRowCount": 2}}},
        ],
    }
    created = gws_call("sheets", "spreadsheets", "create", "--json", json.dumps(body))
    sheet_id = created["spreadsheetId"]
    meta = gws_call(
        "drive",
        "files",
        "get",
        "--params",
        json.dumps({"fileId": sheet_id, "fields": "parents"}),
    )
    prev_parents = ",".join(meta.get("parents") or [])
    move_params: dict[str, Any] = {"fileId": sheet_id, "addParents": root_folder_id}
    if prev_parents:
        move_params["removeParents"] = prev_parents
    gws_call("drive", "files", "update", "--params", json.dumps(move_params), "--json", "{}")
    set_setting(conn, "gws_sheet_id", sheet_id)
    print(f"  + Created Google Sheet: {DEFAULT_SHEET_TITLE} ({sheet_id})")
    return sheet_id


def _write_sheet_tab(sheet_id: str, tab: str, rows: list[list[Any]], dry_run: bool) -> None:
    if dry_run:
        print(f"  [dry-run] would write {len(rows)} rows to '{tab}'")
        return
    gws_call(
        "sheets",
        "spreadsheets",
        "values",
        "clear",
        "--params",
        json.dumps({"spreadsheetId": sheet_id, "range": f"'{tab}'!A:Z"}),
    )
    gws_call(
        "sheets",
        "spreadsheets",
        "values",
        "update",
        "--params",
        json.dumps({
            "spreadsheetId": sheet_id,
            "range": f"'{tab}'!A1",
            "valueInputOption": "USER_ENTERED",
        }),
        "--json",
        json.dumps({"values": rows}),
    )


def sync_sheets(conn: sqlite3.Connection, *, dry_run: bool = False) -> dict[str, Any]:
    print("[Sheets] Syncing SQLite ledger -> Google Sheets mirror...")
    root_id = get_setting(conn, "gws_drive_root_id")
    if not root_id:
        root_id = ensure_drive_folder(DEFAULT_ROOT_FOLDER, dry_run=dry_run)
        if not dry_run:
            set_setting(conn, "gws_drive_root_id", root_id)

    sheet_id = ensure_mirror_sheet(conn, root_id, dry_run=dry_run)
    synced_at = datetime.now(TZ_LOCAL).strftime("%Y-%m-%d %H:%M %Z")

    leases = conn.execute(
        """
        SELECT u.unit_id, u.building, u.bedrooms,
               COALESCE(l.tenant_name, '(Vacant)') AS tenant_name,
               COALESCE(l.nationality, '') AS nationality,
               COALESCE(l.guests, '') AS guests,
               COALESCE(l.check_in, '') AS check_in,
               COALESCE(l.check_out, '') AS check_out,
               COALESCE(l.monthly_rent_vnd, u.default_rent_vnd) AS monthly_rent_vnd,
               COALESCE(l.elec_rate_vnd, '') AS elec_rate_vnd,
               COALESCE(l.water_rate_vnd, '') AS water_rate_vnd,
               COALESCE(l.deposit_vnd, 0) AS deposit_vnd,
               COALESCE(l.notes, '') AS notes
        FROM units u
        LEFT JOIN leases l ON l.unit_id = u.unit_id AND l.active = 1
        ORDER BY u.building, u.unit_id
        """
    ).fetchall()
    lease_rows: list[list[Any]] = [
        [f"READ-ONLY MIRROR — Source of truth: SQLite ledger | Last synced: {synced_at}"],
        [
            "Unit", "Building", "Beds", "Tenant", "Nationality", "Guests",
            "Check-In", "Check-Out", "Monthly Rent (VND)", "Elec Rate",
            "Water Rate", "Deposit (VND)", "Notes",
        ],
    ]
    for r in leases:
        lease_rows.append([
            r["unit_id"], r["building"], r["bedrooms"], r["tenant_name"],
            r["nationality"], r["guests"], r["check_in"], r["check_out"],
            r["monthly_rent_vnd"], r["elec_rate_vnd"], r["water_rate_vnd"],
            r["deposit_vnd"], r["notes"],
        ])

    invs = conn.execute(
        """
        SELECT invoice_id, unit_id, billing_period, issue_date,
               prev_date, elec_used, elec_cost, water_used, water_cost,
               bottles_qty, bottle_cost, rent_vnd, cleaning_vnd,
               surcharge_vnd, discount_vnd, total_vnd, status
        FROM invoices
        ORDER BY issue_date DESC, invoice_id DESC
        """
    ).fetchall()
    inv_rows: list[list[Any]] = [
        [f"READ-ONLY MIRROR — Source of truth: SQLite ledger | Last synced: {synced_at}"],
        [
            "Invoice ID", "Unit", "Period", "Issue Date", "Prev Reading Date",
            "Elec (kWh)", "Elec Cost (VND)", "Water (m³)", "Water Cost (VND)",
            "Bottles", "Bottle Cost (VND)", "Rent (VND)", "Cleaning (VND)",
            "Surcharge (VND)", "Discount (VND)", "Total (VND)", "Status",
        ],
    ]
    for r in invs:
        inv_rows.append([
            r["invoice_id"], r["unit_id"], r["billing_period"], r["issue_date"],
            r["prev_date"] or "", r["elec_used"] or 0, r["elec_cost"] or 0,
            r["water_used"] or 0, r["water_cost"] or 0, r["bottles_qty"] or 0,
            r["bottle_cost"] or 0, r["rent_vnd"] or 0, r["cleaning_vnd"] or 0,
            r["surcharge_vnd"] or 0, r["discount_vnd"] or 0, r["total_vnd"] or 0,
            r["status"] or "",
        ])

    rh = conn.execute(
        """
        SELECT unit_id, billing_period, issue_date, invoice_id,
               rent_billed_vnd, lease_rent_vnd, variance_vnd, status
        FROM rent_history
        ORDER BY issue_date DESC, unit_id
        """
    ).fetchall()
    rh_rows: list[list[Any]] = [
        [f"READ-ONLY MIRROR — Source of truth: SQLite rent_history view | Last synced: {synced_at}"],
        [
            "Unit", "Period", "Issue Date", "Invoice ID",
            "Rent Billed (VND)", "Lease Rent (VND)", "Variance (VND)", "Status",
        ],
    ]
    for r in rh:
        rh_rows.append([
            r["unit_id"], r["billing_period"], r["issue_date"], r["invoice_id"],
            r["rent_billed_vnd"] or 0, r["lease_rent_vnd"] or 0,
            "" if r["variance_vnd"] is None else r["variance_vnd"], r["status"] or "",
        ])

    _write_sheet_tab(sheet_id, "Active Leases", lease_rows, dry_run)
    _write_sheet_tab(sheet_id, "Invoices", inv_rows, dry_run)
    _write_sheet_tab(sheet_id, "Rent History", rh_rows, dry_run)

    summary = {
        "spreadsheet_id": sheet_id,
        "url": f"https://docs.google.com/spreadsheets/d/{sheet_id}",
        "active_leases_rows": len(leases),
        "invoices_rows": len(invs),
        "rent_history_rows": len(rh),
    }
    print(f"[Sheets] Done: {json.dumps(summary)}")
    return summary


def _next_occurrence(day_of_month: int, today: date) -> date:
    if day_of_month == -1:
        y, m = today.year, today.month
        nxt = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
        return nxt - timedelta(days=1)
    y, m = today.year, today.month
    if today.day <= day_of_month:
        return date(y, m, day_of_month)
    if m == 12:
        return date(y + 1, 1, day_of_month)
    return date(y, m + 1, day_of_month)


def _upsert_calendar_event(
    calendar_id: str,
    sync_key: str,
    event_body: dict[str, Any],
    dry_run: bool,
) -> str:
    existing: list[dict[str, Any]] = []
    if not (dry_run and not gws_available()):
        try:
            existing = gws_call(
                "calendar",
                "events",
                "list",
                "--params",
                json.dumps({
                    "calendarId": calendar_id,
                    "privateExtendedProperty": f"ops_sync_key={sync_key}",
                    "fields": "items(id,summary)",
                }),
            ).get("items") or []
        except RuntimeError:
            if not dry_run:
                raise

    event_body.setdefault("extendedProperties", {}).setdefault("private", {})["ops_sync_key"] = sync_key

    if existing:
        ev_id = existing[0]["id"]
        if dry_run:
            print(f"  [dry-run] would update Calendar event [{sync_key}]: {event_body['summary']}")
            return "updated"
        gws_call(
            "calendar",
            "events",
            "patch",
            "--params",
            json.dumps({"calendarId": calendar_id, "eventId": ev_id}),
            "--json",
            json.dumps(event_body),
        )
        return "updated"

    if dry_run:
        print(f"  [dry-run] would create Calendar event [{sync_key}]: {event_body['summary']}")
        return "created"

    created = gws_call(
        "calendar",
        "events",
        "insert",
        "--params",
        json.dumps({"calendarId": calendar_id}),
        "--json",
        json.dumps(event_body),
    )
    print(f"  + Created Calendar event: {event_body['summary']} ({created['id']})")
    return "created"


def sync_calendar(
    conn: sqlite3.Connection,
    *,
    calendar_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    cal_id = calendar_id or get_setting(conn, "gws_calendar_id") or DEFAULT_CALENDAR_ID
    print(f"[Calendar] Syncing meter-reading & lease reminders -> {cal_id}...")
    if not dry_run:
        set_setting(conn, "gws_calendar_id", cal_id)

    today = datetime.now(TZ_LOCAL).date()
    counts = {"created": 0, "updated": 0}

    for day_num, label, units in DEFAULT_METER_SCHEDULE:
        start_d = _next_occurrence(day_num, today)
        end_d = start_d + timedelta(days=1)
        rrule = "RRULE:FREQ=MONTHLY;BYMONTHDAY=-1" if day_num == -1 else f"RRULE:FREQ=MONTHLY;BYMONTHDAY={day_num}"
        key = f"meter-day-{day_num if day_num > 0 else 'eom'}"
        body = {
            "summary": f"⚡ Meter Reading ({label}): {units}",
            "description": (
                f"Staggered monthly electricity & water meter reading.\n"
                f"Units due: {units}\n"
                f"Log via Property Ops billing CLI or Zalo Bot."
            ),
            "start": {"date": start_d.isoformat()},
            "end": {"date": end_d.isoformat()},
            "recurrence": [rrule],
        }
        res = _upsert_calendar_event(cal_id, key, body, dry_run)
        counts[res] += 1

    leases = conn.execute(
        """
        SELECT lease_id, unit_id, tenant_name, check_in, check_out, monthly_rent_vnd
        FROM leases
        WHERE active = 1 AND check_out IS NOT NULL AND TRIM(check_out) != ''
        ORDER BY check_out
        """
    ).fetchall()
    lease_events = 0
    for r in leases:
        try:
            co = date.fromisoformat(r["check_out"].strip())
        except ValueError:
            continue
        if co < today:
            continue
        for offset_days, suffix, prefix in (
            (30, "renewal-30d", "🔔 Lease Renewal Check (30d)"),
            (0, "checkout", "🔑 Lease End / Check-Out"),
        ):
            ev_date = co - timedelta(days=offset_days)
            if ev_date < today:
                continue
            key = f"lease-{r['lease_id']}-{suffix}"
            body = {
                "summary": f"{prefix}: {r['unit_id']} ({r['tenant_name']})",
                "description": (
                    f"Unit: {r['unit_id']}\n"
                    f"Tenant: {r['tenant_name']}\n"
                    f"Check-in: {r['check_in'] or 'n/a'}\n"
                    f"Lease end: {co.isoformat()}\n"
                    f"Rent: {r['monthly_rent_vnd']:,} VND/mo"
                ),
                "start": {"date": ev_date.isoformat()},
                "end": {"date": (ev_date + timedelta(days=1)).isoformat()},
            }
            res = _upsert_calendar_event(cal_id, key, body, dry_run)
            counts[res] += 1
            lease_events += 1

    summary = {
        "calendar_id": cal_id,
        "meter_schedules": len(DEFAULT_METER_SCHEDULE),
        "lease_reminders": lease_events,
        **counts,
    }
    print(f"[Calendar] Done: {json.dumps(summary)}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Property Ops SQLite ledger to Google Workspace via gws.")
    parser.add_argument("action", choices=["all", "drive", "sheets", "calendar"])
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing to Google")
    parser.add_argument("--period", help="Optional YYYY-MM filter for Drive uploads")
    parser.add_argument("--calendar-id", help="Override target Google Calendar ID")
    args = parser.parse_args()

    conn = connect_db()
    try:
        if args.action in ("all", "drive"):
            sync_drive(conn, dry_run=args.dry_run, period=args.period)
        if args.action in ("all", "sheets"):
            sync_sheets(conn, dry_run=args.dry_run)
        if args.action in ("all", "calendar"):
            sync_calendar(conn, calendar_id=args.calendar_id, dry_run=args.dry_run)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
