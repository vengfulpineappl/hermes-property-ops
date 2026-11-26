#!/usr/bin/env python3
"""
Chat-Driven Property Utility Billing & Invoice Generator
(SQLite WAL + Trilingual EN/VN/RU A4 PDF/PNG + Optional Dynamic VietQR).
Replaces a legacy spreadsheet ledger with deterministic CLI guards.

Usage from CLI or Hermes Chat Bot:
  python3 billing_cli.py status
  python3 billing_cli.py bill --unit "A-101" --elec 1450 --water 112 --bottles 3 [--include-rent] [--surcharge 0] [--notes "..."]
  python3 billing_cli.py set-meter --unit "A-101" --elec 1210 --water 98 [--date 2026-10-25]
  python3 billing_cli.py paid --invoice "INV-A101-20261126"

Legacy column note — 18L bottles vs `bottles_19l`:
  The SQLite column and CSV header remain `bottles_19l` as internal identifiers for
  backwards compatibility with historical baseline CSVs, while rendered invoice
  labels display 18L.
"""

import argparse
import base64
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime

# Force IPv4 on hosts where IPv6 is blackholed (prevents silent 180s hangs on VietQR fetches)
_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)


socket.getaddrinfo = _ipv4_only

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
INVOICE_DIR = os.getenv("PROPERTY_INVOICE_DIR", os.path.join(BASE_DIR, "invoices"))
INVOICE_PREFIX = os.getenv("PROPERTY_INVOICE_PREFIX", "INV")
os.makedirs(INVOICE_DIR, exist_ok=True)

DEMO_DEFAULTS = {
    "business_name": os.getenv("PROPERTY_BUSINESS_NAME", "Coastal Palms Demo"),
    "bank_id": os.getenv("PROPERTY_BANK_ID", "DEMO_BANK"),
    "bank_account": os.getenv("PROPERTY_BANK_ACCOUNT", "0000000000"),
    "bank_holder": os.getenv("PROPERTY_BANK_HOLDER", "PROPERTY MANAGEMENT DEMO"),
    "email": os.getenv("PROPERTY_EMAIL", "ops@example.com"),
    "phone": os.getenv("PROPERTY_PHONE", "+84 000 000 000"),
    "elec_rate_long": "4500",
    "elec_rate_short": "4500",
    "water_rate": "15000",
    "bottle_rate": "50000",
}


def connect_db() -> sqlite3.Connection:
    """Open shared SQLite ledger safely for concurrent multi-profile access."""
    if not os.path.exists(DB_PATH):
        sys.exit(
            f"ERROR: Database not found at {DB_PATH}.\n"
            f"Run `python3 seed_demo.py` to generate a synthetic demo database, "
            f"or set PROPERTY_BILLING_DB."
        )
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def fmt_vnd(val: float | int) -> str:
    return f"{int(round(val)):,}".replace(",", ".") + "\u00a0đ"


def normalize_unit(u: str) -> str:
    u = u.strip()
    if re.match(r"^[1-4]\.[1-4]$", u):
        return f"Apt {u}"
    if u.lower().startswith("apt"):
        num = u[3:].strip()
        return f"Apt {num}"
    if re.match(r"^[a-zA-Z]-\d+$", u):
        parts = u.split("-", 1)
        return f"{parts[0].upper()}-{parts[1]}"
    return u


def ensure_lease_schema(conn: sqlite3.Connection):
    """Additive migration: `notes` carries WHY a rent/term is what it is.

    Rent history survives via archived rows (active=0); `rent_history` view
    joins billed invoice rent against lease rent.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(leases)")}
    if "notes" not in cols:
        conn.execute("ALTER TABLE leases ADD COLUMN notes TEXT DEFAULT ''")
        conn.commit()
    conn.execute("DROP VIEW IF EXISTS rent_history")
    conn.execute("""
        CREATE VIEW rent_history AS
        SELECT i.unit_id,
               i.billing_period,
               i.issue_date,
               i.invoice_id,
               i.lease_id,
               COALESCE(i.rent_vnd, 0)          AS rent_billed_vnd,
               l.monthly_rent_vnd               AS lease_rent_vnd,
               CASE WHEN COALESCE(i.rent_vnd, 0) = 0 THEN NULL
                    ELSE i.rent_vnd - COALESCE(l.monthly_rent_vnd, 0) END AS variance_vnd,
               i.status
        FROM invoices i
        LEFT JOIN leases l ON l.lease_id = i.lease_id
    """)
    conn.commit()


def fetch_vietqr_data_uri(bank_id: str, account: str, holder: str, amount: int, memo: str) -> str:
    params = urllib.parse.urlencode({
        "amount": int(round(amount)),
        "addInfo": memo,
        "accountName": holder,
    })
    url = f"https://img.vietqr.io/image/{bank_id}-{account}-compact2.png?{params}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read()
            b64 = base64.b64encode(raw).decode("ascii")
            # img.vietqr.io redirects .png to .svg; tag MIME accurately so Chromium renders it
            mime = "image/svg+xml" if (raw.startswith(b"<svg") or b"<svg" in raw[:100]) else "image/png"
            return f"data:{mime};base64,{b64}"
    except Exception:
        return url


def render_invoice_html(data: dict) -> str:
    rent_row = ""
    if data["rent_vnd"] > 0:
        rent_row = f"""
        <tr>
          <td>
            <div class="item-title">Monthly Rent · Tiền thuê phòng · Аренда</div>
            <div class="item-sub">Unit {data['unit_id']} ({data['building']})</div>
          </td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num">1 mo</td>
          <td class="num">{fmt_vnd(data['rent_vnd'])}</td>
          <td class="num total-col">{fmt_vnd(data['rent_vnd'])}</td>
        </tr>
        """

    cleaning_row = ""
    if data["cleaning_vnd"] > 0:
        cleaning_row = f"""
        <tr>
          <td>
            <div class="item-title">Cleaning Service · Dọn vệ sinh · Уборка</div>
            <div class="item-sub">4 times / month</div>
          </td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num">4×</td>
          <td class="num">{fmt_vnd(data['cleaning_vnd'])}</td>
          <td class="num total-col">{fmt_vnd(data['cleaning_vnd'])}</td>
        </tr>
        """

    bottle_row = ""
    if data["bottles_qty"] > 0:
        bottle_row = f"""
        <tr>
          <td>
            <div class="item-title">18L Drinking Water · Bình nước 18L · Вода 18л</div>
            <div class="item-sub">Delivered bottles</div>
          </td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num">{data['bottles_qty']} bình</td>
          <td class="num">{fmt_vnd(data['bottle_rate'])}</td>
          <td class="num total-col">{fmt_vnd(data['bottle_cost'])}</td>
        </tr>
        """

    surcharge_row = ""
    if data["surcharge_vnd"] != 0:
        surcharge_row = f"""
        <tr>
          <td>
            <div class="item-title">Surcharge / Adjustment · Phụ thu · Доплата</div>
            <div class="item-sub">{data.get('notes') or 'Additional adjustment'}</div>
          </td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num">1</td>
          <td class="num">{fmt_vnd(data['surcharge_vnd'])}</td>
          <td class="num total-col">{fmt_vnd(data['surcharge_vnd'])}</td>
        </tr>
        """

    warning_banner = ""
    if data.get("warnings"):
        w_items = "".join(f"<li>{w}</li>" for w in data["warnings"])
        warning_banner = f'<div class="warn-box"><strong>⚠️ Check Alert:</strong><ul>{w_items}</ul></div>'

    if data.get("include_qr") and data.get("qr_src"):
        payment_section = f"""
  <div class="summary-payment has-qr">
    <div class="totals-box">
      <div>
        <div class="sum-row">
          <span>Utilities Subtotal · Tổng dịch vụ · Коммунальные:</span>
          <strong>{fmt_vnd(data['utilities_subtotal'])}</strong>
        </div>
        <div class="sum-row">
          <span>Rent & Cleaning · Tiền phòng & Vệ sinh · Аренда:</span>
          <strong>{fmt_vnd(data['rent_vnd'] + data['cleaning_vnd'])}</strong>
        </div>
        <div class="sum-row grand">
          <span>TOTAL DUE · TỔNG CỘNG · ИТОГО:</span>
          <span>{fmt_vnd(data['total_vnd'])}</span>
        </div>
      </div>
      <div class="pay-note">
        <strong>Payment Method / Phương thức thanh toán / Оплата:</strong><br>
        • Scan VietQR (auto-fills exact amount & reference), Cash, or Card via POS.<br>
        • Quét mã VietQR bên cạnh, tiền mặt hoặc quẹt thẻ POS.<br>
        • Bank: <strong>{data['bank_id']}</strong> — Acc: <strong>{data['bank_account']}</strong> ({data['bank_holder']})
      </div>
    </div>

    <div class="qr-box">
      <img src="{data['qr_src']}" alt="VietQR">
      <div class="qr-caption">{data['bank_id']} • {data['bank_account']}</div>
      <div class="qr-memo">Memo / Nội dung: <strong>{data['transfer_memo']}</strong></div>
    </div>
  </div>
        """
    else:
        payment_section = f"""
  <div class="summary-payment no-qr">
    <div class="totals-box">
      <div>
        <div class="sum-row">
          <span>Utilities Subtotal · Tổng dịch vụ · Коммунальные:</span>
          <strong>{fmt_vnd(data['utilities_subtotal'])}</strong>
        </div>
        <div class="sum-row">
          <span>Rent & Cleaning · Tiền phòng & Vệ sinh · Аренда:</span>
          <strong>{fmt_vnd(data['rent_vnd'] + data['cleaning_vnd'])}</strong>
        </div>
        <div class="sum-row grand">
          <span>TOTAL DUE · TỔNG CỘNG · ИТОГО:</span>
          <span>{fmt_vnd(data['total_vnd'])}</span>
        </div>
      </div>
      <div class="pay-note">
        <strong>Payment Method / Phương thức thanh toán / Оплата:</strong><br>
        • Cash, bank transfer, or card payment via POS.<br>
        • Chấp nhận thanh toán bằng tiền mặt, chuyển khoản hoặc quẹt thẻ qua máy POS.<br>
        • Оплата наличными, банковским переводом или картой через POS-терминал.
      </div>
    </div>
  </div>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<style>
  @page {{
    size: A4 portrait;
    margin: 12mm;
  }}
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    color: #1e293b;
    background: #ffffff;
    padding: 16px;
    width: 100%;
    max-width: 750px;
    margin: 0 auto;
  }}
  .card {{
    border: 1.5px solid #cbd5e1;
    border-radius: 12px;
    padding: 24px 26px;
    background: #ffffff;
    page-break-inside: avoid;
    break-inside: avoid;
  }}
  @media print {{
    body {{
      padding: 0;
      width: 100%;
      max-width: 100%;
    }}
    .card {{
      border: 1.5px solid #cbd5e1;
      padding: 20px 24px;
    }}
  }}
  .header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    border-bottom: 2px solid #0f172a;
    padding-bottom: 16px;
    margin-bottom: 18px;
  }}
  .brand h1 {{
    font-size: 26px;
    font-weight: 800;
    letter-spacing: -0.5px;
    color: #0f172a;
    text-transform: uppercase;
  }}
  .brand p {{
    font-size: 12.5px;
    color: #475569;
    margin-top: 3px;
    line-height: 1.4;
  }}
  .badge-block {{
    text-align: right;
  }}
  .invoice-badge {{
    display: inline-block;
    background: #0f172a;
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
    padding: 6px 12px;
    border-radius: 6px;
    letter-spacing: 0.5px;
  }}
  .invoice-meta {{
    font-size: 12px;
    color: #475569;
    margin-top: 6px;
    line-height: 1.45;
  }}
  .info-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 14px 18px;
    margin-bottom: 18px;
  }}
  .info-item .label {{
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.4px;
    color: #64748b;
    font-weight: 600;
  }}
  .info-item .val {{
    font-size: 14.5px;
    font-weight: 700;
    color: #0f172a;
    margin-top: 2px;
  }}
  .warn-box {{
    background: #fef3c7;
    border: 1px solid #f59e0b;
    color: #92400e;
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 12px;
    margin-bottom: 14px;
  }}
  .warn-box ul {{
    margin-left: 18px;
    margin-top: 4px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 18px;
  }}
  th {{
    background: #f1f5f9;
    color: #334155;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    padding: 10px 8px;
    text-align: left;
    border-top: 1px solid #cbd5e1;
    border-bottom: 1px solid #cbd5e1;
  }}
  th.num, td.num {{
    text-align: right;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }}
  td {{
    padding: 11px 8px;
    border-bottom: 1px solid #e2e8f0;
    font-size: 13px;
    vertical-align: middle;
  }}
  .item-title {{
    font-weight: 700;
    color: #0f172a;
    font-size: 13.5px;
  }}
  .item-sub {{
    font-size: 11.5px;
    color: #64748b;
    margin-top: 2px;
  }}
  .total-col {{
    font-weight: 700;
    color: #0f172a;
  }}
  .summary-payment.has-qr {{
    display: grid;
    grid-template-columns: 1.15fr 0.85fr;
    gap: 20px;
    align-items: stretch;
    margin-top: 8px;
  }}
  .summary-payment.no-qr {{
    display: block;
    margin-top: 8px;
  }}
  .totals-box {{
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 16px 18px;
  }}
  .sum-row {{
    display: flex;
    justify-content: space-between;
    font-size: 13px;
    color: #475569;
    padding: 5px 0;
  }}
  .sum-row.grand {{
    border-top: 2px solid #0f172a;
    margin-top: 8px;
    padding-top: 10px;
    font-size: 18px;
    font-weight: 800;
    color: #0f172a;
  }}
  .pay-note {{
    margin-top: 12px;
    font-size: 11.5px;
    color: #475569;
    line-height: 1.45;
    border-top: 1px dashed #cbd5e1;
    padding-top: 10px;
  }}
  .qr-box {{
    border: 1.5px solid #0f172a;
    border-radius: 10px;
    padding: 12px;
    text-align: center;
    background: #ffffff;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
  }}
  .qr-box img {{
    width: 210px;
    height: auto;
    border-radius: 6px;
  }}
  .qr-caption {{
    font-size: 11.5px;
    font-weight: 700;
    color: #0f172a;
    margin-top: 6px;
  }}
  .qr-memo {{
    font-size: 11px;
    color: #475569;
    margin-top: 2px;
  }}
  .footer {{
    margin-top: 16px;
    text-align: center;
    font-size: 11px;
    color: #64748b;
  }}
</style>
</head>
<body>
<div class="card">
  <div class="header">
    <div class="brand">
      <h1>{data['business_name']}</h1>
      <p>{data['address']}</p>
      <p>📞 {data['phone']} · ✉️ {data['email']}</p>
    </div>
    <div class="badge-block">
      <div class="invoice-badge">UTILITY & RENT BILL · HÓA ĐƠN</div>
      <div class="invoice-meta">
        <strong>No:</strong> {data['invoice_id']}<br>
        <strong>Issued / Ngày xuất:</strong> {data['issue_date']}
      </div>
    </div>
  </div>

  <div class="info-grid">
    <div class="info-item">
      <div class="label">Apartment / Căn hộ / Квартира</div>
      <div class="val">{data['unit_id']} ({data['building']})</div>
    </div>
    <div class="info-item">
      <div class="label">Meter Period / Kỳ ghi số / Период</div>
      <div class="val">{data['prev_date']} → {data['reading_date']}</div>
    </div>
  </div>

  {warning_banner}

  <table>
    <thead>
      <tr>
        <th style="width: 34%;">Item / Hạng mục / Услуга</th>
        <th class="num" style="width: 13%;">Prev / Cũ</th>
        <th class="num" style="width: 13%;">Curr / Mới</th>
        <th class="num" style="width: 12%;">Used / Dùng</th>
        <th class="num" style="width: 13%;">Rate / Giá</th>
        <th class="num" style="width: 15%;">Amount / Thành tiền</th>
      </tr>
    </thead>
    <tbody>
      {rent_row}
      <tr>
        <td>
          <div class="item-title">Electricity · Tiền điện · Электричество</div>
          <div class="item-sub">Sub-meter reading (kWh)</div>
        </td>
        <td class="num">{data['prev_elec']:g}</td>
        <td class="num">{data['curr_elec']:g}</td>
        <td class="num">{data['elec_used']:g} kWh</td>
        <td class="num">{fmt_vnd(data['elec_rate'])}</td>
        <td class="num total-col">{fmt_vnd(data['elec_cost'])}</td>
      </tr>
      <tr>
        <td>
          <div class="item-title">Utility Water · Tiền nước · Вода</div>
          <div class="item-sub">Sub-meter reading (m³)</div>
        </td>
        <td class="num">{data['prev_water']:g}</td>
        <td class="num">{data['curr_water']:g}</td>
        <td class="num">{data['water_used']:g} m³</td>
        <td class="num">{fmt_vnd(data['water_rate'])}</td>
        <td class="num total-col">{fmt_vnd(data['water_cost'])}</td>
      </tr>
      {bottle_row}
      {cleaning_row}
      {surcharge_row}
    </tbody>
  </table>

  {payment_section}

  <div class="footer">
    Thank you for staying at {data['business_name']}! · Cảm ơn quý khách đã lưu trú! · Спасибо за проживание!
  </div>
</div>
</body>
</html>
"""


def html_to_pdf_and_png(html_path: str, pdf_path: str, png_path: str):
    """Render clean single-page A4 PDF via headless Chromium and 200-DPI cropped PNG."""
    chromium_bin = os.getenv("CHROMIUM_BIN", "chromium")
    cmd_pdf = [
        chromium_bin,
        "--headless",
        "--disable-gpu",
        "--no-sandbox",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_path}",
        f"file://{html_path}",
    ]
    subprocess.run(cmd_pdf, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    prefix = png_path[:-4] if png_path.endswith(".png") else png_path
    cmd_png = ["pdftoppm", "-png", "-r", "200", "-singlefile", pdf_path, prefix]
    subprocess.run(cmd_png, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    from PIL import Image, ImageChops

    im = Image.open(f"{prefix}.png").convert("RGB")
    bg = Image.new("RGB", im.size, (255, 255, 255))
    diff = ImageChops.difference(im, bg)
    bbox = diff.getbbox()
    if bbox:
        pad = 24
        left = max(0, bbox[0] - pad)
        top = max(0, bbox[1] - pad)
        right = min(im.width, bbox[2] + pad)
        bottom = min(im.height, bbox[3] + pad)
        im = im.crop((left, top, right, bottom))
    im.save(png_path, "PNG", optimize=True)


def load_settings(cur: sqlite3.Cursor) -> dict[str, str]:
    settings = dict(DEMO_DEFAULTS)
    for r in cur.execute("SELECT key, value FROM settings"):
        if r["value"]:
            settings[r["key"]] = r["value"]
    # Environment variables override DB settings when explicitly provided
    env_map = {
        "business_name": "PROPERTY_BUSINESS_NAME",
        "bank_id": "PROPERTY_BANK_ID",
        "bank_account": "PROPERTY_BANK_ACCOUNT",
        "bank_holder": "PROPERTY_BANK_HOLDER",
        "email": "PROPERTY_EMAIL",
        "phone": "PROPERTY_PHONE",
    }
    for key, env_var in env_map.items():
        if os.getenv(env_var):
            settings[key] = os.environ[env_var]
    return settings


def generate_bill(args):
    conn = connect_db()
    conn.row_factory = sqlite3.Row
    ensure_lease_schema(conn)
    cur = conn.cursor()

    settings = load_settings(cur)
    unit_id = normalize_unit(args.unit)

    unit = cur.execute("SELECT * FROM units WHERE unit_id = ?", (unit_id,)).fetchone()
    if not unit:
        sys.exit(f"ERROR: Unit '{unit_id}' not found in database.")

    lease = cur.execute(
        "SELECT * FROM leases WHERE unit_id = ? AND active = 1 ORDER BY lease_id DESC LIMIT 1",
        (unit_id,),
    ).fetchone()

    prev = cur.execute(
        "SELECT * FROM meter_readings WHERE unit_id = ? ORDER BY reading_date DESC, reading_id DESC LIMIT 1",
        (unit_id,),
    ).fetchone()

    if args.prev_elec is not None:
        prev_elec = float(args.prev_elec)
        prev_date = args.prev_date or "Prev"
    elif prev:
        prev_elec = float(prev["elec_kwh"])
        prev_date = args.prev_date or prev["reading_date"]
    else:
        sys.exit(f"ERROR: No previous meter reading found for {unit_id}. Pass --prev-elec and --prev-water once to seed.")

    if args.prev_water is not None:
        prev_water = float(args.prev_water)
    elif prev:
        prev_water = float(prev["water_m3"])
    else:
        sys.exit(f"ERROR: No previous water reading found for {unit_id}.")

    curr_elec = float(args.elec)
    curr_water = float(args.water)
    if curr_elec < prev_elec and not args.force:
        sys.exit(f"ERROR: Current electricity ({curr_elec}) is LESS than previous reading ({prev_elec}). Check for typo or pass --force.")
    if curr_water < prev_water and not args.force:
        sys.exit(f"ERROR: Current water ({curr_water}) is LESS than previous reading ({prev_water}). Check for typo or pass --force.")

    elec_used = round(curr_elec - prev_elec, 2)
    water_used = round(curr_water - prev_water, 2)

    elec_rate = int(lease["elec_rate_vnd"]) if lease else int(settings["elec_rate_long"])
    water_rate = int(lease["water_rate_vnd"]) if lease else int(settings["water_rate"])
    bottle_rate = int(lease["bottle_rate_vnd"]) if lease else int(settings["bottle_rate"])

    elec_cost = int(round(elec_used * elec_rate))
    water_cost = int(round(water_used * water_rate))
    bottles_qty = int(args.bottles or 0)
    bottle_cost = bottles_qty * bottle_rate

    rent_vnd = (int(lease["monthly_rent_vnd"]) if lease else int(unit["default_rent_vnd"])) if args.include_rent else 0
    cleaning_vnd = (int(lease["cleaning_fee_vnd"]) if lease else int(unit["default_cleaning_vnd"])) if args.include_cleaning else 0
    surcharge_vnd = int(args.surcharge or 0)

    utilities_subtotal = elec_cost + water_cost + bottle_cost + surcharge_vnd
    total_vnd = utilities_subtotal + rent_vnd + cleaning_vnd

    now = datetime.now()
    reading_date = args.date or now.strftime("%Y-%m-%d")
    period = reading_date[:7]
    date_slug = reading_date.replace("-", "")
    slug_unit = re.sub(r"[^A-Za-z0-9]", "", unit_id)
    invoice_id = f"{INVOICE_PREFIX}-{slug_unit}-{date_slug}"
    transfer_memo = f"{INVOICE_PREFIX} {slug_unit} {reading_date[5:7]}{reading_date[:4]}"

    warnings = []
    if elec_used > 650:
        warnings.append(f"High electricity consumption ({elec_used:g} kWh > 650 kWh threshold)")
    if water_used > 25:
        warnings.append(f"High water consumption ({water_used:g} m³ > 25 m³ threshold — check for toilet/faucet leak)")

    include_qr = getattr(args, "qr", False)
    if include_qr:
        qr_src = fetch_vietqr_data_uri(
            settings["bank_id"],
            settings["bank_account"],
            settings["bank_holder"],
            total_vnd,
            transfer_memo,
        )
    else:
        qr_src = ""

    data = {
        "invoice_id": invoice_id,
        "include_qr": include_qr,
        "business_name": settings["business_name"],
        "address": unit["address"],
        "phone": settings["phone"],
        "email": settings["email"],
        "unit_id": unit_id,
        "building": unit["building"],
        "tenant_name": lease["tenant_name"] if lease else (args.tenant or "Guest"),
        "guests": lease["guests"] if lease else "—",
        "check_in": lease["check_in"] if lease else "—",
        "check_out": lease["check_out"] if lease else "—",
        "issue_date": now.strftime("%d/%m/%Y %H:%M"),
        "prev_date": prev_date,
        "reading_date": reading_date,
        "prev_elec": prev_elec,
        "curr_elec": curr_elec,
        "elec_used": elec_used,
        "elec_rate": elec_rate,
        "elec_cost": elec_cost,
        "prev_water": prev_water,
        "curr_water": curr_water,
        "water_used": water_used,
        "water_rate": water_rate,
        "water_cost": water_cost,
        "bottles_qty": bottles_qty,
        "bottle_rate": bottle_rate,
        "bottle_cost": bottle_cost,
        "rent_vnd": rent_vnd,
        "cleaning_vnd": cleaning_vnd,
        "surcharge_vnd": surcharge_vnd,
        "utilities_subtotal": utilities_subtotal,
        "total_vnd": total_vnd,
        "bank_id": settings["bank_id"],
        "bank_account": settings["bank_account"],
        "bank_holder": settings["bank_holder"],
        "transfer_memo": transfer_memo,
        "qr_src": qr_src,
        "notes": args.notes or "",
        "warnings": warnings,
    }

    # --- Deterministic overwrite guard: never replace a good invoice with a zero-usage one ---
    existing = cur.execute(
        "SELECT prev_date, elec_used, water_used, bottles_qty, total_vnd, status "
        "FROM invoices WHERE invoice_id = ?",
        (invoice_id,),
    ).fetchone()

    if existing and not getattr(args, "force", False):
        ex_elec = float(existing["elec_used"] or 0)
        ex_water = float(existing["water_used"] or 0)
        ex_bottles = int(existing["bottles_qty"] or 0)
        ex_total = int(existing["total_vnd"] or 0)
        if elec_used == 0 and water_used == 0 and (ex_elec > 0 or ex_water > 0):
            prior = cur.execute(
                "SELECT reading_date, elec_kwh, water_m3 FROM meter_readings "
                "WHERE unit_id = ? AND reading_date < ? "
                "ORDER BY reading_date DESC, reading_id DESC LIMIT 1",
                (unit_id, reading_date),
            ).fetchone()
            hint = ""
            if prior:
                hint = (
                    f"\n  Correct previous readings for {prior['reading_date']}: "
                    f"--prev-elec {prior['elec_kwh']:g} --prev-water {prior['water_m3']:g} "
                    f"--prev-date {prior['reading_date']}"
                )
            sys.exit(
                f"ERROR: refusing to overwrite {invoice_id} with a ZERO-consumption bill.\n"
                f"  On file: {ex_elec:g} kWh, {ex_water:g} m³, {ex_bottles} bottle(s), "
                f"total {fmt_vnd(ex_total)} ({existing['status']}).\n"
                f"  Cause: a reading for {reading_date} is already in the DB, so `bill` used it "
                f"as the baseline.{hint}\n"
                f"  Nothing was written (no DB row, no invoice files).\n"
                f"  Re-run with the explicit previous readings, or pass --force if this unit is "
                f"genuinely zero-use."
            )
        if str(existing["status"] or "").upper() == "PAID" and ex_total != total_vnd:
            sys.exit(
                f"ERROR: {invoice_id} is marked PAID ({fmt_vnd(ex_total)}) and this run would "
                f"rewrite it as {fmt_vnd(total_vnd)}.\n"
                f"  Nothing was written. Re-open it deliberately, or pass --force if the amount "
                f"really changed."
            )

    html_path = os.path.join(INVOICE_DIR, f"{invoice_id}.html")
    pdf_path = os.path.join(INVOICE_DIR, f"{invoice_id}.pdf")
    png_path = os.path.join(INVOICE_DIR, f"{invoice_id}.png")

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_invoice_html(data))

    html_to_pdf_and_png(html_path, pdf_path, png_path)

    auto_paid_invoices = []
    if not args.dry_run:
        # Auto-close strictly older UNPAID invoices for this unit when a new cycle is issued
        auto_paid_invoices = [
            r[0]
            for r in cur.execute(
                "SELECT invoice_id FROM invoices "
                "WHERE unit_id = ? AND invoice_id != ? AND issue_date < ? "
                "AND UPPER(COALESCE(status, '')) != 'PAID' "
                "ORDER BY issue_date ASC",
                (unit_id, invoice_id, reading_date),
            ).fetchall()
        ]
        if auto_paid_invoices:
            cur.execute(
                "UPDATE invoices SET status = 'PAID' "
                "WHERE unit_id = ? AND invoice_id != ? AND issue_date < ? "
                "AND UPPER(COALESCE(status, '')) != 'PAID'",
                (unit_id, invoice_id, reading_date),
            )
        cur.execute(
            """INSERT INTO meter_readings (unit_id, reading_date, elec_kwh, water_m3, bottles_19l, surcharge_vnd, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (unit_id, reading_date, curr_elec, curr_water, bottles_qty, surcharge_vnd, args.notes or ""),
        )
        cur.execute(
            """INSERT OR REPLACE INTO invoices (
                 invoice_id, unit_id, lease_id, billing_period, issue_date, prev_date,
                 prev_elec, curr_elec, elec_used, elec_rate, elec_cost,
                 prev_water, curr_water, water_used, water_rate, water_cost,
                 bottles_qty, bottle_rate, bottle_cost,
                 rent_vnd, cleaning_vnd, surcharge_vnd, total_vnd, status, pdf_path, png_path
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNPAID', ?, ?)""",
            (
                invoice_id, unit_id, lease["lease_id"] if lease else None, period, reading_date, prev_date,
                prev_elec, curr_elec, elec_used, elec_rate, elec_cost,
                prev_water, curr_water, water_used, water_rate, water_cost,
                bottles_qty, bottle_rate, bottle_cost,
                rent_vnd, cleaning_vnd, surcharge_vnd, total_vnd, pdf_path, png_path,
            ),
        )
        conn.commit()

    print(json.dumps({
        "invoice_id": invoice_id,
        "unit_id": unit_id,
        "tenant": data["tenant_name"],
        "elec_used_kwh": elec_used,
        "elec_cost_vnd": elec_cost,
        "water_used_m3": water_used,
        "water_cost_vnd": water_cost,
        "bottles_19l": bottles_qty,
        "bottle_cost_vnd": bottle_cost,
        "rent_vnd": rent_vnd,
        "cleaning_vnd": cleaning_vnd,
        "total_vnd": total_vnd,
        "total_formatted": fmt_vnd(total_vnd),
        "auto_paid_invoices": auto_paid_invoices,
        "warnings": warnings,
        "pdf_path": pdf_path,
        "png_path": png_path,
    }, indent=2, ensure_ascii=False))


def cmd_status(args):
    conn = connect_db()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    rows = cur.execute("""
        SELECT u.unit_id, u.building, l.tenant_name, l.elec_rate_vnd,
               (SELECT elec_kwh FROM meter_readings m WHERE m.unit_id = u.unit_id ORDER BY reading_date DESC, reading_id DESC LIMIT 1) AS last_elec,
               (SELECT water_m3 FROM meter_readings m WHERE m.unit_id = u.unit_id ORDER BY reading_date DESC, reading_id DESC LIMIT 1) AS last_water,
               (SELECT reading_date FROM meter_readings m WHERE m.unit_id = u.unit_id ORDER BY reading_date DESC, reading_id DESC LIMIT 1) AS last_date
        FROM units u
        LEFT JOIN leases l ON l.unit_id = u.unit_id AND l.active = 1
        ORDER BY u.building, u.unit_id
    """).fetchall()
    print(f"{'Unit':<9} | {'Bldg':<11} | {'Tenant':<24} | {'Last Elec':<10} | {'Last Water':<10} | {'Last Date'}")
    print("-" * 88)
    for r in rows:
        print(
            f"{r['unit_id']:<9} | {r['building']:<11} | {(r['tenant_name'] or '(Vacant)'):<24} | "
            f"{str(r['last_elec'] if r['last_elec'] is not None else '—'):<10} | "
            f"{str(r['last_water'] if r['last_water'] is not None else '—'):<10} | {r['last_date'] or '—'}"
        )


def cmd_set_meter(args):
    conn = connect_db()
    cur = conn.cursor()
    unit_id = normalize_unit(args.unit)
    unit = cur.execute("SELECT unit_id FROM units WHERE unit_id = ?", (unit_id,)).fetchone()
    if not unit:
        sys.exit(f"ERROR: Unit '{unit_id}' not found.")
    r_date = args.date or datetime.now().strftime("%Y-%m-%d")
    cur.execute(
        """INSERT INTO meter_readings (unit_id, reading_date, elec_kwh, water_m3, bottles_19l, notes, recorded_by)
           VALUES (?, ?, ?, ?, ?, ?, 'set-meter')""",
        (unit_id, r_date, float(args.elec), float(args.water), int(args.bottles or 0), args.notes or "Baseline meter reading"),
    )
    conn.commit()
    print(f"OK: Seeded {unit_id} meter baseline on {r_date} -> Elec: {args.elec} kWh | Water: {args.water} m³")


def cmd_set_lease(args):
    conn = connect_db()
    cur = conn.cursor()
    ensure_lease_schema(conn)
    unit_id = normalize_unit(args.unit)
    unit = cur.execute("SELECT * FROM units WHERE unit_id = ?", (unit_id,)).fetchone()
    if not unit:
        sys.exit(f"ERROR: Unit '{unit_id}' not found.")

    # Carry forward omitted fields from active lease rather than inventing terms
    prev = cur.execute(
        "SELECT * FROM leases WHERE unit_id = ? AND active = 1 ORDER BY lease_id DESC LIMIT 1",
        (unit_id,),
    ).fetchone()
    pcols = [d[0] for d in cur.description] if prev else []

    def prev_val(name, default=""):
        if not prev:
            return default
        return prev[pcols.index(name)] if name in pcols else default

    rent = args.rent if args.rent is not None else (prev_val("monthly_rent_vnd") or unit[4])
    guests = args.guests if args.guests is not None else prev_val("guests", "")
    check_in = args.check_in if args.check_in is not None else prev_val("check_in", "")
    check_out = args.check_out if args.check_out is not None else prev_val("check_out", "")
    note = args.note if args.note is not None else prev_val("notes", "")

    cur.execute("UPDATE leases SET active = 0 WHERE unit_id = ?", (unit_id,))
    cur.execute(
        """INSERT INTO leases (unit_id, tenant_name, nationality, guests, check_in, check_out, monthly_rent_vnd, elec_rate_vnd, water_rate_vnd, cleaning_fee_vnd, active, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
        (
            unit_id,
            args.tenant,
            args.nationality or prev_val("nationality", ""),
            guests or "",
            check_in or "",
            check_out or "",
            int(rent),
            int(args.elec_rate or 4500),
            int(args.water_rate or 15000),
            int(args.cleaning or 0),
            note or "",
        ),
    )
    conn.commit()
    rent_note = f" (was {fmt_vnd(prev_val('monthly_rent_vnd'))})" if prev and prev_val("monthly_rent_vnd") not in (None, rent) else ""
    print(f"OK: Active lease updated for {unit_id} -> {args.tenant} (Rent: {fmt_vnd(rent)}{rent_note}, Elec: {args.elec_rate or 4500} đ/kWh)")
    if note:
        print(f"    note: {note}")


def cmd_rent_history(args):
    """Chronological rent ledger per unit: what was BILLED vs what the lease says."""
    conn = connect_db()
    conn.row_factory = sqlite3.Row
    ensure_lease_schema(conn)
    sql = "SELECT * FROM rent_history"
    params = ()
    if args.unit:
        sql += " WHERE unit_id = ?"
        params = (normalize_unit(args.unit),)
    sql += " ORDER BY unit_id, issue_date"
    rows = conn.execute(sql, params).fetchall()

    if args.json:
        print(json.dumps([dict(r) for r in rows], indent=2, ensure_ascii=False))
        return
    if not rows:
        print("No billed rent yet.")
        return

    print(f"{'Unit':<9} {'Period':<9} {'Issued':<11} {'Invoice':<20} {'Rent billed':>14} {'Lease says':>14} {'Var':>10} {'Status':<8}")
    print("-" * 108)
    total = 0
    for r in rows:
        var = r["variance_vnd"]
        billed = r["rent_billed_vnd"] or 0
        if billed == 0:
            var_s = "n/a"
        elif var:
            var_s = f"{var:+,}"
        else:
            var_s = "—"
        print(
            f"{r['unit_id']:<9} {r['billing_period']:<9} {r['issue_date']:<11} {r['invoice_id']:<20} "
            f"{(f'{billed:,}' if billed else 'utilities only'):>14} {(r['lease_rent_vnd'] or 0):>14,} {var_s:>10} {r['status']:<8}"
            .replace(",", ".")
        )
        total += billed
    print("-" * 108)
    print(f"{'':<9} {'':<9} {'':<11} {'':<20} {total:>14,}".replace(",", "."))


def cmd_lease_history(args):
    conn = connect_db()
    conn.row_factory = sqlite3.Row
    ensure_lease_schema(conn)
    unit_id = normalize_unit(args.unit) if args.unit else None
    sql = "SELECT * FROM leases"
    params = ()
    if unit_id:
        sql += " WHERE unit_id = ?"
        params = (unit_id,)
    sql += " ORDER BY unit_id, lease_id"
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        print("No lease rows.")
        return

    out = []
    last_by_unit = {}
    for r in rows:
        rent = r["monthly_rent_vnd"]
        prev_rent = last_by_unit.get(r["unit_id"])
        delta = ""
        if prev_rent is not None and prev_rent != rent:
            pct = (rent - prev_rent) / prev_rent * 100 if prev_rent else 0
            delta = f"{'+' if rent > prev_rent else ''}{rent - prev_rent:,} ({pct:+.0f}%)".replace(",", ".")
        last_by_unit[r["unit_id"]] = rent
        out.append({
            "lease_id": r["lease_id"],
            "unit_id": r["unit_id"],
            "tenant": r["tenant_name"],
            "rent_vnd": rent,
            "change": delta,
            "check_in": r["check_in"] or "",
            "check_out": r["check_out"] or "",
            "guests": r["guests"] or "",
            "active": bool(r["active"]),
            "notes": r["notes"] or "",
        })

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return

    print(f"{'#':<4} {'Unit':<9} {'Tenant':<24} {'Rent':>12} {'Change':>18} {'In':<11} {'Out':<11} {'Guests':<9} Active")
    print("-" * 118)
    for o in out:
        print(
            f"{o['lease_id']:<4} {o['unit_id']:<9} {o['tenant'][:23]:<24} {o['rent_vnd']:>12,} {o['change']:>18} "
            f"{o['check_in'] or '—':<11} {o['check_out'] or 'open':<11} {o['guests'] or '—':<9} {'✓' if o['active'] else ''}"
            .replace(",", ".")
        )
        if o["notes"]:
            print(f"     └─ {o['notes']}")


def cmd_paid(args):
    conn = connect_db()
    cur = conn.cursor()
    cur.execute("UPDATE invoices SET status = 'PAID' WHERE invoice_id = ?", (args.invoice,))
    if cur.rowcount == 0:
        sys.exit(f"ERROR: Invoice '{args.invoice}' not found.")
    conn.commit()
    print(f"OK: Marked invoice {args.invoice} as PAID.")


def main():
    p = argparse.ArgumentParser(description="Property Operations Billing CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_status = sub.add_parser("status", help="Show active leases and last meter readings")
    s_status.set_defaults(func=cmd_status)

    s_set_meter = sub.add_parser("set-meter", help="Seed or update baseline meter reading without billing")
    s_set_meter.add_argument("--unit", required=True, help="Unit ID, e.g. A-101 or B-201")
    s_set_meter.add_argument("--elec", required=True, type=float, help="Electricity reading (kWh)")
    s_set_meter.add_argument("--water", required=True, type=float, help="Water reading (m3)")
    s_set_meter.add_argument("--bottles", type=int, default=0, help="18L bottles count (stored in legacy bottles_19l column)")
    s_set_meter.add_argument("--date", help="Reading date (YYYY-MM-DD)")
    s_set_meter.add_argument("--notes", help="Optional note")
    s_set_meter.set_defaults(func=cmd_set_meter)

    s_set_lease = sub.add_parser("set-lease", help="Set or update the active tenant lease for a unit")
    s_set_lease.add_argument("--unit", required=True, help="Unit ID")
    s_set_lease.add_argument("--tenant", required=True, help="Tenant full name")
    s_set_lease.add_argument("--rent", type=int, help="Monthly rent in VND")
    s_set_lease.add_argument("--elec-rate", type=int, default=4500, help="Electricity rate VND/kWh (default 4500)")
    s_set_lease.add_argument("--water-rate", type=int, default=15000, help="Water rate VND/m3 (default 15000)")
    s_set_lease.add_argument("--cleaning", type=int, default=0, help="Monthly cleaning fee VND")
    s_set_lease.add_argument("--guests", default=None, help="Guest count e.g. '2A + 1K' (omit = keep previous / unknown)")
    s_set_lease.add_argument("--nationality", default="", help="Nationality")
    s_set_lease.add_argument("--check-in", default=None, help="Check-in date YYYY-MM-DD (omit = keep previous)")
    s_set_lease.add_argument("--check-out", default=None, help="Check-out date YYYY-MM-DD (omit = open-ended / keep previous)")
    s_set_lease.add_argument("--note", default=None, help="Free-text explanation for rent/term")
    s_set_lease.set_defaults(func=cmd_set_lease)

    s_lease_hist = sub.add_parser("lease-history", help="Show every lease row for a unit incl. archived rents and changes")
    s_lease_hist.add_argument("--unit", help="Unit ID (omit = all units)")
    s_lease_hist.add_argument("--json", action="store_true", help="Emit JSON")
    s_lease_hist.set_defaults(func=cmd_lease_history)

    s_rent_hist = sub.add_parser("rent-history", help="Chronological rent billed per unit (invoice vs lease rent)")
    s_rent_hist.add_argument("--unit", help="Unit ID (omit = all units)")
    s_rent_hist.add_argument("--json", action="store_true", help="Emit JSON")
    s_rent_hist.set_defaults(func=cmd_rent_history)

    s_paid = sub.add_parser("paid", help="Mark an invoice as PAID")
    s_paid.add_argument("--invoice", required=True, help="Invoice ID e.g. INV-A101-20261126")
    s_paid.set_defaults(func=cmd_paid)

    s_bill = sub.add_parser("bill", help="Calculate usage and generate PDF + PNG invoice")
    s_bill.add_argument("--unit", required=True, help="Unit ID, e.g. A-101 or B-201")
    s_bill.add_argument("--elec", required=True, type=float, help="Current electricity reading (kWh)")
    s_bill.add_argument("--water", required=True, type=float, help="Current water reading (m3)")
    s_bill.add_argument("--bottles", type=int, default=0, help="Number of 18L water bottles (stored in legacy bottles_19l column)")
    s_bill.add_argument("--prev-elec", type=float, help="Override previous electricity reading")
    s_bill.add_argument("--prev-water", type=float, help="Override previous water reading")
    s_bill.add_argument("--prev-date", help="Override previous reading date")
    s_bill.add_argument("--date", help="Current reading date (YYYY-MM-DD)")
    s_bill.add_argument("--include-rent", action="store_true", help="Include monthly rent on this invoice")
    s_bill.add_argument("--include-cleaning", action="store_true", help="Include monthly cleaning fee")
    s_bill.add_argument("--surcharge", type=int, default=0, help="Extra surcharge or discount in VND")
    s_bill.add_argument("--tenant", help="Override tenant name")
    s_bill.add_argument("--notes", help="Invoice note")
    s_bill.add_argument("--qr", action="store_true", help="Include dynamic VietQR code on invoice (default: no QR)")
    s_bill.add_argument("--dry-run", action="store_true", help="Generate PDF+PNG without saving reading to DB")
    s_bill.add_argument("--force", action="store_true", help="Allow current < previous (meter rollover) or overwriting an existing invoice")
    s_bill.set_defaults(func=generate_bill)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
