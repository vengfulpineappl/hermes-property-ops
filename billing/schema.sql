-- Property Operations & Billing SQLite Schema
-- Designed for concurrent multi-profile access (PRAGMA journal_mode=WAL; busy_timeout=15000).

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS units (
    unit_id TEXT PRIMARY KEY,
    building TEXT NOT NULL,
    address TEXT NOT NULL,
    bedrooms INTEGER NOT NULL,
    default_rent_vnd INTEGER NOT NULL,
    default_cleaning_vnd INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS leases (
    lease_id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id TEXT NOT NULL REFERENCES units(unit_id),
    tenant_name TEXT NOT NULL,
    nationality TEXT,
    guests TEXT DEFAULT '2A',
    check_in TEXT,
    check_out TEXT,
    monthly_rent_vnd INTEGER NOT NULL,
    elec_rate_vnd INTEGER NOT NULL DEFAULT 4500,
    water_rate_vnd INTEGER NOT NULL DEFAULT 15000,
    bottle_rate_vnd INTEGER NOT NULL DEFAULT 50000,
    cleaning_fee_vnd INTEGER NOT NULL DEFAULT 0,
    deposit_vnd INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS meter_readings (
    reading_id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_id TEXT NOT NULL REFERENCES units(unit_id),
    reading_date TEXT NOT NULL,
    elec_kwh REAL NOT NULL,
    water_m3 REAL NOT NULL,
    bottles_19l INTEGER NOT NULL DEFAULT 0,
    surcharge_vnd INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    recorded_by TEXT DEFAULT 'chat'
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL,
    lease_id INTEGER,
    billing_period TEXT NOT NULL,
    issue_date TEXT NOT NULL,
    prev_date TEXT,
    prev_elec REAL,
    curr_elec REAL,
    elec_used REAL,
    elec_rate INTEGER,
    elec_cost INTEGER,
    prev_water REAL,
    curr_water REAL,
    water_used REAL,
    water_rate INTEGER,
    water_cost INTEGER,
    bottles_qty INTEGER,
    bottle_rate INTEGER,
    bottle_cost INTEGER,
    rent_vnd INTEGER,
    cleaning_vnd INTEGER,
    surcharge_vnd INTEGER,
    discount_vnd INTEGER DEFAULT 0,
    total_vnd INTEGER NOT NULL,
    status TEXT DEFAULT 'UNPAID',
    pdf_path TEXT,
    png_path TEXT
);

DROP VIEW IF EXISTS rent_history;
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
LEFT JOIN leases l ON l.lease_id = i.lease_id;
