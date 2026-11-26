---
name: property-billing
description: "Use when billing rental tenants for utilities and rent."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [billing, utilities, vietqr, invoice, sqlite, property-management]
    category: productivity
---

# Property Utility & Rent Billing

Replaces a legacy spreadsheet ledger with a shared SQLite database (`property_billing.db` / `demo.db`) and a dual **PDF + PNG trilingual (EN/VN/RU) invoice generator** with optional dynamic **VietQR**.

## When to Use

- Operator, co-manager, or on-site staff send apartment electricity/water meter readings (text or meter photos) to calculate monthly usage and generate a bill.
- Updating active tenant leases, seeding baseline sub-meter numbers, auditing rent history, or marking invoices paid.

## Authority & Paths

- **CLI Engine:** `$PROPERTY_BILLING_DIR/billing_cli.py`
- **CSV Batch Importer:** `$PROPERTY_BILLING_DIR/import_csv.py`
- **SQLite Database:** `$PROPERTY_BILLING_DIR/property_billing.db` (shared across desktop + Zalo profiles; WAL mode + 15s `busy_timeout`). Note: if the Zalo profile symlinks this skill from the primary profile, edit the skill from the primary profile (`skill_manage` blocks writes from symlinked targets).
- **Generated Invoices:** `$PROPERTY_BILLING_DIR/invoices/INV-<UNIT>-<YYYYMMDD>.{pdf,png,html}`
- **Standard Utility Rates (Demo Defaults):**
  - Electricity: **4,500 ₫/kWh** · **15,000 ₫/m³** water · **50,000 ₫** per 18L bottle
  - Cleaning (when billed): **500,000 ₫/mo** (1-bed) · **750,000 ₫/mo** (2-bed)

## Staggered Reading Schedule by Unit

Units bill on staggered move-in cycles rather than a single day of the month:

| Day of Month | Building A (1-Bed) | Building B (2-Bed) |
|---|---|---|
| **1st** | A-104, A-105 | — |
| **4th** | — | B-201 |
| **9th–10th** | A-102 (10th) | B-203 (9th) |
| **12th** | — | B-204 |
| **14th–15th** | A-103 (15th) | B-202 (14th) |
| **26th** | A-101 | — |
| **30th / EOM** | — | B-205 |

## Fast Execution Directive

When a meter message or photo arrives:

1. Immediately parse unit, electricity, water, and bottles from text or photos.
2. **Run the billing CLI directly.** Do NOT hand-calculate bills or guess formulas:
   `BILL="python3 $PROPERTY_BILLING_DIR/billing_cli.py"; $BILL bill --unit <unit> --elec <elec> --water <water>` (add `--bottles <n>`, `--include-rent`, `--include-cleaning` when stated).
3. If the CLI blocks a zero-consumption re-run, pass the printed `--prev-elec --prev-water --prev-date` values explicitly after confirming prior meter rows.
4. Return the summary and attach BOTH `.png` and `.pdf`.

## Chat Shorthand Parsing

When someone sends a chat message or meter photo like:
- `B-201 d 5980 n 339 b 4` or `B-201 điện 5980 nước 339 bình 4`
- `A-101 p 1450 w 112 + rent`
- Or attaches photos of the electric/water sub-meters with the unit ID

1. If meter photos are attached, read the digits via `vision_analyze`.
2. **Rent stated in the message (e.g. `rent 9mil`, `+ rent`, `thuê 9tr`) means two actions, in order:** compare it to the active lease's `monthly_rent_vnd`; if different, run `set-lease` first (archives the old lease), then run `bill ... --include-rent`.
3. Run `billing_cli.py bill` with the parsed numbers.
4. Attach **BOTH** the generated `.png` (mobile chat preview) and `.pdf` (print/archive) in your reply using `MEDIA:<absolute_path>`.

## CLI Commands

```bash
BILL="python3 billing/billing_cli.py"

# 1. Check active leases and last recorded meter readings
$BILL status

# 2. Generate a monthly utility bill (default: clean layout, no QR)
$BILL bill --unit "A-101" --elec 1450 --water 112 --bottles 3

# 3. Generate invoice WITH dynamic VietQR code
$BILL bill --unit "A-101" --elec 1450 --water 112 --bottles 3 --qr

# 4. Include monthly rent and/or cleaning fee on the same bill
$BILL bill --unit "A-101" --elec 1450 --water 112 --bottles 3 --include-rent --include-cleaning

# 5. Preview / test a bill without saving the meter reading to SQLite
$BILL bill --unit "A-101" --elec 1450 --water 112 --bottles 3 --dry-run

# 6. Seed or update a unit's baseline meter reading (no invoice generated)
$BILL set-meter --unit "A-101" --elec 1210 --water 98 --date 2026-10-26

# 7. Set or update a tenant lease (archives previous active lease row)
$BILL set-lease --unit "B-201" --tenant "Sarah Jenkins" --rent 12000000 --elec-rate 4500 --guests "2A" --check-in 2026-04-04 --check-out 2027-04-04

# 8. Audit lease and rent history
$BILL lease-history --unit "A-101"
$BILL rent-history --unit "A-101"

# 9. Mark an invoice as paid
$BILL paid --invoice "INV-A101-20261126"

# 10. Batch import readings from CSV (handles DD/MM/YYYY auto-conversion)
python3 billing/import_csv.py /path/to/readings.csv
```

## A4 Template & Invoice Formatting Rules

- **Physical Paper Standard:** ISO 216 A4 portrait (`@page { size: A4 portrait; margin: 12mm; }`), strictly single-page (`page-break-inside: avoid`).
- **Dual Output:** Vector PDF via headless Chromium (`--print-to-pdf`) + 200-DPI whitespace-trimmed PNG via `pdftoppm` and Pillow (`ImageChops.difference`).
- **Typography & Palette:** System sans-serif, `font-variant-numeric: tabular-nums`, high-contrast neutral slate (`#0f172a`, `#475569`, `#cbd5e1`).

## Guardrails & Pitfalls

- **Same-day zero-consumption overwrite guard:** `bill` refuses to overwrite an existing `INV-<UNIT>-<YYYYMMDD>` invoice that has positive usage with a `0 kWh / 0 m³` run, and refuses to rewrite a `PAID` invoice to a different total unless `--force` is passed.
- **Auto-`PAID` prior-cycle closure:** Issuing a new invoice (non-dry-run) automatically marks strictly older `UNPAID` invoices for the same unit (`issue_date < new_date`) as `PAID` and lists them in `auto_paid_invoices`.
- **Two layers of rent history:** `leases` holds agreed terms (with `notes` explaining why); `rent_history` SQL view joins billed invoice rent against lease rent (`NULL` variance on `utilities only` bills).
- **Never invent lease terms:** Omitted `--check-in` / `--check-out` / `--guests` / `--rent` carry forward from the active lease rather than guessing.
- **Legacy `bottles_19l` column:** DB column and CSV header remain `bottles_19l` for baseline CSV backwards compatibility; invoice line items display `18L`.
- **VietQR 301 Redirect to SVG:** `img.vietqr.io` redirects `.png` endpoints to raw SVG XML. Tag the data URI as `data:image/svg+xml;base64` when `<svg` is detected so Chromium does not render a blank QR box.
- **Blackholed IPv6 resilience:** `billing_cli.py` pins `socket.getaddrinfo` to `socket.AF_INET` so outbound VietQR fetches do not hang for 180s on broken IPv6 hosts.
- **Delivering invoices in chat:** Attach via `MEDIA:<absolute_path>` tags in your reply text; never stand up a `127.0.0.1` HTTP server for mobile attachments.
