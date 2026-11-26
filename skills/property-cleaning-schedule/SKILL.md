---
name: property-cleaning-schedule
description: "Use when managing property cleaning schedules or intervals."
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [cleaning, schedule, property-management, reminders]
    category: productivity
---

# Property Cleaning Schedule Management

Instructions for tracking, verifying, and communicating recurring apartment cleaning schedules, alternating intervals, weather-aware warnings, and tenant exemptions across managed properties.

## When to Use

- Staff or managers ask whether the cleaning schedule is configured, running, or due today.
- Calculating next cleaning dates under alternating 7/8-day rules.
- Configuring automated morning weather + cleaning briefings.
- Checking tenant cleaning exemptions (e.g., self-cleaning leases) or blackout days.

## Procedure

### 1. Operational Readiness Verification
Before declaring a schedule active:
1. **Check Baseline Records:** Verify recorded `last_cleaned` baseline dates and active lease exemptions (`SELECT unit_id, notes, cleaning_fee_vnd FROM leases WHERE active=1`).
2. **Check Cron Reminders:** Inspect `cronjob_manage action='list'` (or `~/.hermes/profiles/<profile>/cron/jobs.json`) to verify the automated 08:00 AM briefing job is active.
3. **Distinguish Setup vs Execution:** Never say a schedule is "running" if baseline dates or cron jobs are missing.

### 2. Alternating Cadence Logic (7-Day / 8-Day Cycle)
For apartments with 4 cleanings per month:
- **Interval Pattern:** `7 days -> 8 days -> 7 days -> 8 days` (averages 7.5 days across 30 days).
- **Next Due Calculation:**
  - If previous interval was 7 days: `next_due = last_cleaned + 8 days`
  - If previous interval was 8 days: `next_due = last_cleaned + 7 days`

### 3. Tenant Exemptions, Blackouts & Shift Windows
- **Self-Cleaning Exemptions:** Exclude units marked with self-cleaning lease notes (`Self-cleaning agreement` / `tự dọn sạch`, e.g., `A-102`, `B-204`) from weekly 7/8-day rosters. They receive 1 courtesy monthly general clean.
- **Blackout Days & Fixed Windows:** Enforce strict tenant constraints (e.g., `B-202`: blackout on Wednesdays, fixed **10:30 AM** start). Never schedule against an explicit blackout day.
- **Shift Windows:**
  - *Morning Shift (after 10:00):* `A-101`, `A-103`, `A-104`, `B-202` (10:30).
  - *Afternoon Shift (after 14:00):* `A-105`, `B-201`, `B-203`.
- **Solo-Cleaner Sick-Leave Contingency:**
  - Standard capacity assumes 2 cleaners (`Cleaner A` and `Cleaner B`).
  - When one cleaner is on leave, do NOT assign full 4-unit dual shifts. Assign ground-floor chores + 1 morning unit, grant the afternoon off, and roll afternoon units to the following day.
- **Multi-Tier Owner Residence Cadence:**
  - *Daily:* common areas, kitchen, ground floor, pet areas, watering.
  - *Every 2 days (q2d):* gym room, pet bedding.
  - *Every 3 days (q3d):* top floors downwards.
  - *Weekly (q7d):* balconies, railings, storage attic, foliar fertilizer.
  - *Bi-weekly (q14d):* garden soil fertilizing.

### 4. Multi-Tier Maintenance & Pest Control
- **Every 2 Cleanings:** Deep wipe glass doors/windows and fans; spray mosquito repellent during rainy season.
- **Monthly:** Clean AC dust filters, clear washing machine lint traps, rotate mattresses; spray common areas on the 15th and 30th.
- **Every 6 Months:** Deep wash curtains, sofa covers, and mattress protectors.

### 5. Chat Log & Screenshot Ingestion
- **Mid-Shift Cancellations:** If staff report a cancellation (`B-203 ko dọn` / tenant refusal), do NOT advance the unit's 7/8-day baseline counter; reschedule to the next valid window.
- **Anchor Date Chaining:** When parsing multi-screenshot chat logs with relative pills (`Today`, `Yesterday`), locate an explicit calendar date pill (e.g., `Tue 17/11/2026`) in the sequence and compute relative dates from that anchor.

### 6. Check-Out Inspection & Turnaround SOP
- Photograph electricity and water sub-meters immediately.
- Inspect appliances, screens, curtains, linens, and bathroom fixtures; collect keys and access cards.
- Deep wash linens/covers, vacuum under furniture, clean inside refrigerator/stove/AC filters, deodorize before check-in.

### 7. Zalo Communication & Daily 08:00 AM Briefing
- **Language & Tone:** Reply in polite, natural Vietnamese (`Dạ...`) by default unless English is explicitly requested.
- **Zalo Formatting:** Zalo drops Markdown tables. Always use emoji-bulleted lists (`🌤️`, `🌧️`, `🧹`, `🔄`, `📋`, `🏠`, `⏰`).
- **Group Silent Mode & DM Push:** Respond in groups when `@mentioned` or quoted; push direct updates via `zalo_bot.py send <OPERATOR_ZALO_ID> "<text>"`.
- **Weather Integration (Open-Meteo):**
  - Fetch daily forecast (`precipitation_probability_max`, `temperature_2m_min/max`, `weather_code`) for the property's coordinates.
  - **Rain >= 70%:** Instruct staff to close terrace/balcony doors on vacant units, prioritize indoor tasks, and postpone outdoor fertilizing/soil work.
  - **Rain >= 40%:** Remind staff to check skies before watering and monitor open windows.
  - **Clear / Sunny:** Flag favorable conditions for balcony washes and curtain drying.
- **Tomorrow's Swap Preview (`Dự phòng đảo ca`):** Always list tomorrow's due units alongside today's queue so staff can swap slots smoothly if a tenant declines today.
- **Staggered Meter Reminders:** Include monthly sub-meter reminders on scheduled billing days (1st, 4th, 9th–10th, 12th, 14th–15th, 26th, 30th).
