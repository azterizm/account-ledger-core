# Rejected Criteria & Abandoned Approaches

## Part 1 — Acceptance Criteria Refused

Out of the 8 acceptance criteria in the specification, **5 are incorrect and refused** (`AC-2`, `AC-4`, `AC-6`, `AC-7`, `AC-8`), and **3 are valid and accepted** (`AC-1`, `AC-3`, `AC-5`).

---

### Refused: AC-2 — *"E7 causes exactly one overdraft fee to be assessed, on Day 2."*

- **Why it is wrong**: `E7` (`DEBIT AED 620.00`, booked Day 5, `value_date = Day 2`) reduces the cumulative closing ledger balance (`all entries with value_date <= d`) not only on Day 2, but on **every subsequent day `d >= 2`**:
  - **Day 1**: `+1,200.00 - 950.00 = +AED 250.00` (no fee)
  - **Day 2**: `+250.00 - 620.00 = -AED 370.00` → **Overdraft Fee #1** (`-AED 25.00`, `value_date = Day 2`) → post-fee `-AED 395.00`
  - **Day 3**: `-395.00 + 400.00 = +AED 5.00` (positive → no fee)
  - **Day 4**: `+5.00 - 185.00 (E5) - 180.00 (E6) = -AED 360.00` (even without `E6`: `-AED 180.00`) → **Overdraft Fee #2** (`-AED 25.00`, `value_date = Day 4`) → post-fee `-AED 385.00`
  - **Day 5**: `-AED 385.00` (even without `E6`: `-AED 205.00`) → **Overdraft Fee #3** (`-AED 25.00`, `value_date = Day 5`) → post-fee `-AED 410.00`
- **Actual behavior**: `E7` causes **3** overdraft fees (Days 2, 4, and 5; total `AED 75.00`), not 1. Claiming only Day 2 gets a fee confuses a *single-day delta* with a *running cumulative closing balance*.

---

### Refused: AC-4 — *"Any settlement referencing an authorization ID not present in the ledger must be rejected and the funds must not leave the account."*

- **Why it is wrong**: This criterion conflates **real-time authorization** (which an issuer can approve or decline under Rule 5) with **clearing settlement** (which is an irrevocable financial obligation already settled through the payment network).
  - In real banking and card issuing (Visa/Mastercard ISO 8583 / IPM clearing), unmatched presentments occur routinely: offline transactions (in-flight, transit, tolls, offline POS), Stand-In Processing (STIP) approved by the scheme during issuer downtime, late clearings after hold expiration, and acquirer reference mismatches.
  - By the time `E6` (`Auth-Z`, `AED 180.00`) reaches the ledger, funds have **already left the bank's settlement/nostro account**. Refusing to debit the customer account does not prevent funds leaving the bank — it silently breaks reconciliation between customer sub-ledgers and the scheme settlement general ledger by `AED 180.00`.
  - Tellingly, the specification's own Non-Negotiable Rules place an approval gate only on **authorizations** (Rule 5), never on settlements.
- **Actual behavior**: Force-post `E6` as an `AED -180.00` ledger debit (`value_date = Day 4`), record `Auth-Z` as `UNMATCHED_SETTLED`, and emit an `UNMATCHED_SETTLEMENT` error so operations/disputes can investigate and raise a scheme chargeback ("No Authorization") if warranted.
- **Closed-loop note**: In a strictly closed-loop internal escrow system where no external clearing rail exists, rejecting unknown settlement IDs can be valid. In a multi-currency retail/card account ledger with authorizations, settlements, overdrafts, and value dating, force-post + exception is mandatory.

---

### Refused: AC-6 — *"After E9, all balances and fees return to their pre-E7 values."*

- **Why it is wrong** (three independent reasons):
  1. **Violates Non-Negotiable Rule 4 (Append-Only Immutability)**: *"The ledger is append-only. No event record is ever mutated or deleted."* `E7` and the three overdraft fees booked on Day 5 cannot be erased or rewritten. Querying the ledger `as_of_day = 5` must still report Day 5's closing balance (`AED -410.00`) and all three fee assessments.
  2. **Principal Reversal ≠ Automatic Consequential Fee Waiver**: `E9` explicitly states *"REVERSAL — ACC-001 reverses E7 — value_date Day 2."* It reverses `E7`'s principal (`+AED 620.00`, `value_date = Day 2`), not consequential fees assessed on prior days. Without a reversal reason code distinguishing bank/clearing error from customer-fault return/NSF, a core ledger must not silently fabricate uncommanded fee waivers. Operations can waive any fee explicitly via a separate `REVERSAL` targeting `FEE-ACC-001-D2` (which our engine supports append-only).
  3. **Point-in-Time Side Effects Do Not Revert**: `Auth-B` (`E8`) was declined on Day 5 because `E7` drove available balance negative; reversing `E7` on Day 6 cannot retroactively approve a declined real-time authorization.
- **Actual behavior**: On Day 6 (pre-interest), `ACC-001` closes at `AED 210.00` (`AED 285.00` pre-E7 minus `AED 75.00` standing fees), not `AED 285.00`, and Day 5's historical balances and fees remain permanently intact.

---

### Refused: AC-7 — *"The three BHD instalments in E10 must each be BHD 3.334."*

- **Why it is wrong**:
  $$3 \times \text{BHD } 3.334 = \text{BHD } 10.002 \neq \text{BHD } 10.000$$
  Rounding each instalment up creates `BHD 0.002` (2 fils) out of thin air, violating conservation of money — the foundational invariant of double-entry and account ledgers.
- **Actual behavior**: Exact integer minor-unit Euclidean division (`divmod(10_000, 3) = (3_333, 1)`) posts three distinct append-only `CREDIT` entries: `E10-1 = BHD 3.334`, `E10-2 = BHD 3.333`, `E10-3 = BHD 3.333`, summing to **exactly `BHD 10.000`**.

---

### Refused: AC-8 — *"If the rounded daily interest accruals do not sum to the capitalized total, the remainder is discarded."*

- **Why it is wrong**: Directly contradicts Non-Negotiable Rule 2: *"The rounded daily accruals must sum exactly to the capitalized total."*
  - In our replay, `ACC-001`'s exact daily accruals on Days 1–6 are `0.100, 0.090, 0.250, 0.094, 0.084, 0.084` (exact sum = `0.702 -> 0.70`), whereas individually rounded daily accruals are `0.10 + 0.09 + 0.25 + 0.09 + 0.08 + 0.08 = 0.69` — a real `AED 0.01` penny drift!
  - Discarding that `AED 0.01` either breaks reconciliation between the daily accrual sub-ledger and the capitalized credit or silently destroys accrued customer interest.
- **Actual behavior**: Cumulative residual carry-forward rounding (`R_d = round(U_d) - round(U_{d-1})`, `ROUND_HALF_EVEN`) yields daily accruals `0.10, 0.09, 0.25, 0.09, 0.09, 0.08`, whose sum is **`AED 0.70 == round(0.702)`** identically, with zero discarded remainder.

---

### Summary of Accepted Criteria (For Completeness)

- **AC-1 (Accepted)**: Day 2 closing ledger balance evaluated at End of Day 5 before fees is `1,200.00 - 950.00 - 620.00 = AED -370.00` (exact match).
- **AC-3 (Accepted)**: Day 4 settlement of `Auth-A` (`E5`, `AED 185.00`) is accepted, debits `AED 185.00`, marks `Auth-A` `SETTLED`, and releases the unused `AED 15.00` hold.
- **AC-5 (Accepted with note)**: The conditional invariant (*"If Auth-B is approved, its hold reduces available balance but not ledger balance"*) is valid and enforced for all approved holds (demonstrated by `Auth-A` and unit tests). In E1–E10, `Auth-B` itself is **declined** on Day 5 because `E7` already drove available balance to `AED -335.00`.

---

## Part 2 — Approaches Abandoned Mid-Build

### 1. Pure `Decimal` Storage vs Signed Integer Minor Units

- **Initial thought**: Store every entry amount as a quantized `Decimal` (`Decimal("1200.00")`).
- **Why abandoned**: `Decimal` permits accidental scale drift during arithmetic (`Decimal("10.00") + Decimal("0.001")` succeeds silently unless every operation re-quantizes) and makes penny-splitting (`divmod`) awkward. Storing exact signed `int` minor units paired with currency metadata makes mixed-scale bugs structurally impossible and reserves `Decimal` strictly for rate multiplication (`0.0004`) and presentation.

### 2. Mutable In-Place Authorization Map vs Append-Only `AuthRecord` Log

- **Initial thought**: Store authorizations in a `dict[str, Authorization]` and mutate `auth.status = SETTLED` and `auth.active_hold = 0` when `E5` arrives.
- **Why abandoned**: Mutating an authorization record in place violates the spirit and letter of Rule 4 (*"No event record is ever mutated or deleted"*) and destroys point-in-time historical queries (`as_of_day = 2` could no longer show `Auth-A` as `ACTIVE` after Day 4!). Replacing the mutable map with an append-only `_auth_log: list[AuthRecord]` and deriving `authorization_states(account_id, as_of_day=...)` gives full bitemporal auditability with zero mutation.

### 3. Pre-Sorting the Event Stream by `booked_day` vs Strict Stream-Order Replay

- **Initial thought**: Sort `E1`–`E10` by `booked_day` so `E10` (`Day 5`) runs before `E9` (`Day 6`).
- **Why abandoned**: The spec explicitly commands *"Event stream, replayed in this order"*. Silently sorting hides a real production failure mode (late-arriving / out-of-order batch messages across accounts) and falsifies what the system actually knew at End of Day 5. Processing strictly in arrival order, emitting `OUT_OF_ORDER_BOOKING_DATE`, and letting bitemporal `value_date` math restate Day 5 on Day 6 is both faithful to the spec and realistic.

### 4. Naive Per-Day Interest Rounding (`sum(round(daily_d))`) vs Cumulative Residual Carry-Forward

- **Initial thought**: Round each day's interest independently and capitalize their sum so daily accruals match the total trivially.
- **Why abandoned**: On `ACC-001`, naive per-day rounding produces `0.69` instead of `0.70` (`exact = 0.702`), losing `0.01 AED` every 3 days (~`1.20 AED/year` systematic underpayment on a single `210 AED` balance!). Cumulative residual carry-forward (`R_d = round(U_d) - round(U_{d-1})`) keeps both invariants simultaneously: exact daily-to-total reconciliation AND `≤ 0.5` minor-unit total error over any window length.

### 5. Eager Intraday Retroactive Overdraft Assessment vs End-of-Day Chronological Assessment

- **Initial thought**: Immediately assess retroactive overdraft fees inside `apply_event` whenever a backdated debit lands.
- **Why abandoned**: If a backdated debit and its same-day reversal both arrive before End of Day, eager booking would have already appended an immutable overdraft fee for a transient intraday balance! Deferring assessment to EOD avoids phantom intraday fees — at the cost of the intraday pending-fee vs authorization race condition we deliberately surface in `tests/test_design_limits.py`.

### 6. Automatic Consequential Fee Reversal on `E9` vs Explicit-Only Reversal

- **Initial thought**: When `E9` reverses `E7`, inspect whether prior fees would still trigger without `E7` and auto-append compensating `FEE_REVERSAL` credits.
- **Why abandoned**: Reversal events in the spec carry no reason code (bank error vs customer bounce/dispute). Auto-waiving fees embeds an unstated commercial policy directly into the ledger core and makes AC-6 appear to pass by sleight of hand while still violating Day 5 immutability. Keeping `REVERSAL` strictly scoped to its explicit `target_event_id` (while allowing explicit fee reversals by `FEE-...` ID) keeps policy separate from accounting mechanics.
