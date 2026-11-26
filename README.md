# Hermes Property Ops

Multi-profile **Hermes Agent** automation for running daily rental property operations across **26 units**, combining **multi-provider LLM routing**, **Google Workspace (`gws`)**, **Zalo**, and a **WAL-mode SQLite** billing ledger.

> **Sanitized Showcase Repository:** All tenant names, bank accounts, property identifiers, tokens, and chat IDs in this repository are 100% synthetic demo data (`Coastal Palms Demo`, 10 fictional units across `Building A` and `Building B`).

---

## The Problem (Constraint-First Design)

Operating a 26-unit multi-building rental portfolio (plus an owner residence) creates four overlapping bottlenecks:

1. **Multilingual stakeholders:** Local family co-managers and cleaners communicate on **Zalo** in Vietnamese; tenants speak English, Vietnamese, and Russian; the primary operator works in English.
2. **Staggered billing cycles & raw chat inputs:** Sub-meter electricity (`kWh`), water (`m³`), and 18L drinking-water bottle counts arrive on staggered move-in dates as chat shorthand or meter photos.
3. **Fragile legacy spreadsheets:** Manual copy-paste spreadsheets caused silent rent mismatches, overwritten cells, and slow monthly invoicing.
4. **Complex cleaning & weather rules:** Alternating 7-day / 8-day cleaning intervals, self-cleaning lease exemptions, tenant blackout days, solo-cleaner sick-leave pacing, and tropical rain impact on vacant terraces and outdoor garden work.

### How Hermes Solves It

Two isolated Hermes profiles share one **WAL-mode SQLite** database (`busy_timeout=15000`), backed by deterministic Python CLIs and domain skills:

```text
┌─────────────────────────────┐        ┌──────────────────────────────┐
│  Profile: default (Desktop) │        │  Profile: ops (Zalo Gateway) │
│  • Primary reasoning model  │        │  • Fast ops model + fallback │
│  • model_map subagents      │        │  • Vietnamese-default SOUL   │
│  • Billing, audits, skills  │        │  • 08:00 Open-Meteo cron     │
│  • gws Drive/Sheets/Cal sync│        │  • Meter photo & text intake │
└──────────────┬──────────────┘        └──────────────┬───────────────┘
               │                                      │
               └──────────────┬───────────────────────┘
                              ▼
             ┌─────────────────────────────────┐
             │   Shared SQLite Ledger (WAL)    │
             │  units · leases · readings      │
             │  invoices · rent_history view   │
             └──────┬──────────────────┬───────┘
                    │                  │
        ┌───────────▼──────┐   ┌───────▼────────────────┐
        │ billing_cli.py   │   │ google_sync.py (`gws`) │
        │ • Trilingual A4  │   │ • Drive PDF/PNG archive│
        │   PDF + PNG      │   │ • 3-tab Sheets mirror  │
        │ • Overwrite guard│   │ • Calendar reminders   │
        │ • Auto-PAID      │   └────────────────────────┘
        └──────────────────┘
```

---

## Quickstart (Local Demo — Zero Credentials Required)

Prerequisites: Python 3.10+, Chromium (`chromium` or `google-chrome`), `pdftoppm` (`poppler-utils`), and `Pillow`.

```bash
# 1. Seed a synthetic 10-unit demo database (billing/demo.db)
python3 billing/seed_demo.py

# 2. Inspect active leases and last recorded meter readings
python3 billing/billing_cli.py status

# 3. Generate a trilingual EN/VN/RU A4 PDF + PNG invoice (includes rent & cleaning)
python3 billing/billing_cli.py bill \
  --unit A-101 --elec 1450 --water 112 --bottles 3 \
  --include-rent --include-cleaning --date 2026-11-26

# 4. Inspect lease audit trail and billed-vs-lease rent ledger
python3 billing/billing_cli.py lease-history --unit A-101
python3 billing/billing_cli.py rent-history --unit A-101

# 5. Preview Google Workspace sync (Drive archive, Sheets mirror, Calendar reminders)
python3 integrations/google_sync.py all --dry-run
```

---

## Sample Output

### 34-Second Workflow Demo Video ([`examples/hermes-property-ops-showcase.mp4`](examples/hermes-property-ops-showcase.mp4))

Built and rendered locally with [HeyGen HyperFrames](https://github.com/heygen-com/hyperframes) (`video/index.html`, 1920×1080 @ 24fps, TTS narration + captions, zero real PII) walking through the 5-step workflow:
1. Hermes Desktop prompt + parallel subagents
2. Live desktop operations view backed by shared WAL SQLite
3. 08:00 AM Vietnamese weather-aware Zalo cleaning & meter briefing
4. Deterministic billing CLI + trilingual A4 invoice reveal
5. Idempotent Google Workspace (`gws`) Drive, Sheets & Calendar sync

To edit or re-render locally: `cd video && npx --yes hyperframes render -o ../examples/hermes-property-ops-showcase.mp4`.

### Trilingual A4 Invoice (`examples/sample-invoice.png`)

Generated directly by `billing/billing_cli.py` against `seed_demo.py` (`chromium --headless --print-to-pdf` → `pdftoppm -png -r 200` → Pillow whitespace trim):

![Sample Trilingual Invoice](examples/sample-invoice.png)

### Zalo Morning Operational Briefing (`examples/sample-zalo-briefing.md`)

Delivered daily at `08:00 Asia/Ho_Chi_Minh` via `templates/morning-cron.example.json`:
- Fetches **Open-Meteo** rain probability and maps thresholds (`>= 70%` → close vacant terrace doors, prioritize indoor work, postpone outdoor soil fertilizing).
- Computes today's **7-day / 8-day** alternating cleaning queue while respecting self-cleaning exemptions (`A-102`, `B-204`) and blackout days (`B-202` skips Wednesdays, fixed `10:30` start).
- Includes **Tomorrow's Preview & Swap Contingency (`Dự phòng đảo ca`)** and **staggered meter-reading reminders**.

---

## Repository Structure

```text
hermes-property-ops/
├── README.md
├── LICENSE
├── .gitignore
├── billing/
│   ├── billing_cli.py                  # Deterministic billing engine + A4 PDF/PNG + VietQR
│   ├── import_csv.py                   # Batch DD/MM/YYYY + ISO CSV meter importer
│   ├── schema.sql                      # SQLite DDL (units, leases, meter_readings, invoices, rent_history)
│   └── seed_demo.py                    # Generates synthetic 10-unit demo.db
├── integrations/
│   ├── google_sync.py                  # gws Drive archive, 3-tab Sheets mirror, Calendar upserts
│   └── zalo_bot.py                     # Thin env-configured Zalo Bot API helper
├── skills/
│   ├── property-billing/SKILL.md       # Billing shorthand, guardrails & CLI playbook
│   └── property-cleaning-schedule/SKILL.md # 7/8-day cadence, weather ops & sick-leave pacing
├── templates/
│   ├── SOUL.md                         # Vietnamese-default Zalo ops persona template
│   ├── config.ops.example.yaml         # Multi-provider primary + model_map + fallback chain
│   └── morning-cron.example.json       # 08:00 Open-Meteo + cleaning + meter cron template
├── examples/
│   ├── hermes-property-ops-showcase.mp4 # 34.6s HyperFrames workflow demo video (1080p + VO)
│   ├── sample-invoice.png               # Synthetic demo invoice rendered by billing_cli.py
│   └── sample-zalo-briefing.md          # Anonymized Vietnamese morning Zalo briefing
└── video/
    ├── index.html                       # Editable HyperFrames 5-scene motion composition
    ├── hyperframes.json                 # HyperFrames project config
    └── assets/                          # Synthetic invoice + 5 trimmed voiceover clips
```

---

## Field Notes for Hermes & `gws` Maintainers

These operational findings come from daily multi-profile production runs rather than synthetic happy-path tests:

### 1. Deterministic Code Guards > Prompt-Only Instructions
- **Same-day overwrite guard:** Because invoice IDs (`INV-<UNIT>-<YYYYMMDD>`) are deterministic, re-running `bill` on the same date previously picked up that day's own reading as the baseline, computed `0 kWh / 0 m³`, and overwrote a valid invoice on disk and in SQLite. Enforcing a hard non-zero exit guard inside `billing_cli.py` (printing the real prior `--prev-elec` / `--prev-water` / `--prev-date` flags and blocking `PAID` overwrites without `--force`) eliminated the bug permanently.
- **Auto-`PAID` prior-cycle closure:** Issuing a new cycle's invoice automatically flips strictly older `UNPAID` invoices for that unit (`issue_date < new_date`) to `PAID` and reports `auto_paid_invoices` in JSON output, eliminating manual reconciliation busywork.

### 2. Multi-Profile SQLite WAL & Cross-Profile Skill Symlink Ergonomics
- **Concurrent SQLite access:** Sharing one SQLite file between the desktop profile and the Zalo gateway profile requires `PRAGMA journal_mode=WAL` plus `PRAGMA busy_timeout=15000` on every connection (`billing_cli.py`, `import_csv.py`, `google_sync.py`).
- **Cross-profile skill symlinks:** Symlinking a shared skill directory from `~/.hermes/skills/...` into `~/.hermes/profiles/<ops>/skills/...` avoids skill drift, **but** triggers a trusted-directory warning in `skill_view` and blocks `skill_manage` edits from the secondary profile. First-class read/write shared skill mounts across profiles would simplify multi-agent setups.

### 3. Remote OAuth PKCE Loopback Ergonomics (Configurable Redirect Port)
- Headless Linux + SSH/Tailscale deployments break when OAuth PKCE loopback callbacks bind to an ephemeral port (`0`), because the operator cannot pre-forward the SSH tunnel port before the URL is printed.
- Supporting a configurable deterministic loopback port lets remote operators keep a single static `ssh -L <port>:127.0.0.1:<port>` forward across auth retries.

### 4. Blackholed-IPv6 Resilience (`AF_INET` Pin)
- On hosts with broken IPv6 routing, `googleapis.com` and `img.vietqr.io` resolve `AAAA` records first and hang for ~180s before timing out.
- Monkeypatching `socket.getaddrinfo` to force `socket.AF_INET` at process startup in `billing_cli.py`, `google_sync.py`, `zalo_bot.py`, and `gws_bridge.py` eliminates silent network stalls.
- *(Bonus pitfall)* `img.vietqr.io` issues an HTTP 301 from `.png` to `.svg` — inspecting the response header bytes and tagging `<svg` payloads as `data:image/svg+xml;base64` prevents headless Chromium from rendering a blank QR box.

### 5. `gws --upload` Working-Directory Sandbox Validation
- The `gws` CLI validates `--upload <path>` relative to the current working directory and rejects paths outside it.
- In `integrations/google_sync.py`, passing `cwd=str(file_path.parent)` and `--upload file_path.name` (relative filename) cleanly satisfies `gws`'s sandbox check regardless of where the sync script was invoked from.

### 6. Channel-Native UX (Zalo + Trilingual Tenants)
- **Zalo drops Markdown tables:** Any LLM summary formatted as a Markdown table renders as broken pipes on Zalo. Enforcing Vietnamese-first (`Dạ...`) emoji-bullet formatting in the ops persona and skills makes briefings immediately readable for local family/staff while English-speaking operators use Zalo's built-in translation.
- **Anonymous unit + period invoice headers:** Rendering trilingual (`EN / VN / RU`) line items keyed by `Unit` and `Meter Period` rather than tenant names keeps bills accurate even when tenant turnover updates lag behind meter collection.
