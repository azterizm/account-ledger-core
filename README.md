# Account Ledger Core

An in-memory, append-only, bitemporal account ledger core in zero-dependency Python 3, exercising a 6-day multi-currency (`AED` / `BHD`) event stream with value-dated closing balances, chronological overdraft fee reassessment, card authorization holds and force-posted settlements, reversals, exact minor-unit instalment splitting, and cumulative carry-forward daily interest capitalization.

No web layer. No persistence. No UI. No database. Standard library only.

## Requirements

- Python 3.10+ (zero external dependencies)

## Quick Start

### 1. Replay the 6-Day Event Stream (`E1`–`E10`)

```bash
python3 -m ledger.replay
```

Prints, for each business day (Days 1–6), per account:
- Closing ledger balance, active holds, and available balance
- Restated value-dated closing balances whenever backdated entries or fees alter prior days
- Overdraft fee assessments (entry ID, `value_date`, amount, trigger balance)
- Authorization states (`ACTIVE`, `SETTLED`, `UNMATCHED_SETTLED`, `DECLINED`)
- Day 6 daily interest accruals and exact reconciliation to the capitalized credit
- Errors and warnings logged during that day

### 2. Run the Core Test Suite (All Passing)

```bash
python3 -m unittest tests/test_ledger.py -v
```

Runs 18 unit and replay tests covering currency precision, minor-unit splitting, all 6 days of `E1`–`E10`, accepted criteria, counter-proofs for rejected criteria, append-only immutability, and edge cases.

### 3. Run the Full Suite Including the Annotated Design-Limit Probe

```bash
python3 -m unittest discover -s tests -v
```

Runs all 19 tests: **18 pass** and **1 intentionally fails** (`tests/test_design_limits.py::TestDesignLimits::test_intraday_auth_blind_to_pending_retroactive_overdraft_fee`). That failing test is inline-annotated and exposes a real architectural boundary in EOD batch fee assessment (an intraday shadow-liability window between a backdated debit and EOD fee booking).

---

## How to Read the Replay Output

Each day section shows the ledger's state **as known at End of Day `d`** (`as_of_day = d`):

1. **Account Header**:
   ```text
   [ACC-001 (AED)] Closing Ledger: AED -410.00 | Active Holds: AED 0.00 | Available: AED -410.00
   ```
   - **Closing Ledger**: Sum of all entries recorded on or before Day `d` with `value_date <= d`.
   - **Active Holds**: Sum of currently `ACTIVE` authorization holds.
   - **Available**: `Closing Ledger - Active Holds`.
2. **Value-Dated Closing Balances (When Restated)**:
   Appears on Days 5 and 6 when backdated events (`E7`, `E9`), retroactive fees, or late-arriving events (`E10`) alter prior days' value-dated balances. Shows `pre-fee` / `pre-EOD` vs `post-EOD` balances per day (e.g., on Day 5, Day 2 shows `pre-fee AED -370.00 -> post-EOD AED -395.00`).
3. **Fee Assessments**:
   Lists overdraft fees booked during that day's EOD close. Each fee shows its `value_date` (the day whose negative closing balance triggered it).
4. **Authorization States**:
   Derived from the append-only `AuthRecord` log (never mutated in place), showing original authorized amount, settled amount, remaining active hold, and disposition note.
5. **Daily Interest Accruals (Day 6)**:
   Shows each day's restated positive closing balance, exact unrounded daily interest (`0.04%`), running cumulative exact interest, and rounded daily accrual via cumulative residual carry-forward (`ROUND_HALF_EVEN`), ending with the reconciliation identity `Sum of rounded daily accruals == Capitalized credit`.
6. **Errors / Warnings**:
   - `[ERROR] UNMATCHED_SETTLEMENT` (Day 4, `E6` / `Auth-Z`): Force-posted unmatched clearing flagged for reconciliation/chargeback.
   - `[ERROR] AUTHORIZATION_DECLINED` (Day 5, `E8` / `Auth-B`): Declined because `E7` drove available balance to `AED -335.00`.
   - `[WARNING] OUT_OF_ORDER_BOOKING_DATE` (Day 6, `E10` / `ACC-002`): Late-arriving Day 5 credit recorded during Day 6 with `value_date = Day 5`.

---

## Summary of 6-Day Replay Outcomes

| Day | `ACC-001` Closing (AED) | `ACC-001` Available (AED) | `ACC-001` Fees / Notes | `ACC-002` Closing (BHD) |
|---|---|---|---|---|
| Day 1 | `250.00` | `250.00` | `E1 (+1,200.00)`, `E2 (-950.00)` | `0.000` |
| Day 2 | `250.00` | `50.00` | `E3`: `Auth-A` active (`200.00` hold) | `0.000` |
| Day 3 | `650.00` | `450.00` | `E4 (+400.00)`; `Auth-A` active | `0.000` |
| Day 4 | `285.00` | `285.00` | `E5`: `Auth-A` settled (`185.00`); `E6`: `Auth-Z` force-posted (`180.00`, `UNMATCHED_SETTLEMENT`) | `0.000` |
| Day 5 | `-410.00` | `-410.00` | `E7 (-620.00, val D2)` → Day 2 pre-fee `-370.00`; **3 fees** (`D2, D4, D5` = `-75.00`, Day 3 `+5.00`); `E8`: `Auth-B` **declined** | `0.000` *(E10 not yet arrived)* |
| Day 6 | `210.70` | `210.70` | `E9 (+620.00, val D2)` principal reversed; fees stand (`210.00` pre-int) + capitalized interest **`+0.70`** | `10.008` *(E10: `3.334+3.333+3.333` val D5 + int `0.008`)* |

---

## Architecture & Companion Documents

```text
ledger/
├── types.py          # Currency specs (AED/BHD), exact integer minor-unit Money, frozen records
├── engine.py         # Append-only bitemporal Ledger core
└── replay.py         # E1-E10 stream definition and daily report formatter
tests/
├── test_ledger.py        # 18 passing unit & replay verification tests
└── test_design_limits.py # 1 annotated failing test exposing EOD-fee vs intraday-auth race
```

- [`NUMBERS.md`](NUMBERS.md) — Every constant chosen, why that exact value, and what breaks if halved.
- [`AMBIGUITIES.md`](AMBIGUITIES.md) — 16 specification ambiguities found and how each was resolved.
- [`REJECTED.md`](REJECTED.md) — Refused acceptance criteria (`AC-2`, `AC-4`, `AC-6`, `AC-7`, `AC-8`) with proofs, plus 6 approaches abandoned mid-build.
- [`WORKLOG.md`](WORKLOG.md) — Timestamped engineering worklog recorded as the project was built.
