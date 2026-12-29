# Specification Ambiguities & Resolutions

Every genuine ambiguity identified while auditing the specification, the candidate interpretations considered, the resolution implemented, and its concrete impact on the 6-day replay.

---

## 1. Out-of-Order Arrival of `E10` (`Booked Day 5` After Day 6's `E9`)

- **Ambiguity**: The event stream specifies *"replayed in this order"* and places `E10 — Day 5 — CREDIT — ACC-002 BHD 10.000 ... value_date Day 5` **after** `E9 — Day 6 — REVERSAL`. Does the engine (a) sort events by `booked_day` before replaying, (b) reject `E10` for violating monotonic booking order, or (c) replay strictly in arrival order and record `E10` as a late-arriving event during Day 6?
- **Resolution**: **(c) Strict stream-order replay with late-arrival warning.** `replay()` closes Day 5 when Day 6's `E9` arrives, then records `E10` during Day 6 with `booked_day = 5`, `recorded_day = 6`, `value_date = 5`, emitting a `WARNING` (`OUT_OF_ORDER_BOOKING_DATE`).
- **Impact**: At End of Day 5 (as known on Day 5), `ACC-002` shows `BHD 0.000`. On Day 6, `E10` lands with `value_date = Day 5`, retroactively updating `ACC-002`'s value-dated Day 5 balance to `BHD 10.000` so Day 6 interest capitalization accurately accrues `0.004` for Day 5 + `0.004` for Day 6 = `BHD 0.008`.
- **Tradeoff**: Sorting by `booked_day` would silently violate *"replayed in this order"* and break real-world streaming semantics where multi-account partitions deliver batches out of order.

## 2. Retroactive Value-Date Cascading for Overdraft Fees (`E7`)

- **Ambiguity**: `E7` is booked on Day 5 with `value_date = Day 2`. Should overdraft evaluation on Day 5 inspect (a) only Day 5's closing balance, (b) Day 2 and Day 5, or (c) every day `d` in `1..5` chronologically because `E7` changes the cumulative balance (`value_date <= d`) for every day `d >= 2`?
- **Resolution**: **(c) Chronological reassessment across `d = 1..current_day`.** Each day `d` whose closing balance (`value_date <= d`) is negative and has not yet been assessed a fee receives `AED -25.00` booked with `value_date = d`.
- **Impact**: On Day 5, `ACC-001` is assessed 3 overdraft fees: Day 2 (pre-fee `-370.00`, post-fee `-395.00`), Day 4 (pre-fee `-335.00`, post-Day-2-fee `-360.00`, post-Day-4-fee `-385.00`), and Day 5 (post-Day-4-fee `-385.00`, post-Day-5-fee `-410.00`). Day 3 (`-395.00 + 400.00 = +5.00`) stays positive and avoids a fee.

## 3. Fee-on-Fee Cascading Order Within Chronological Reassessment

- **Ambiguity**: Because Day `d`'s overdraft fee is booked with `value_date = d`, does Day `d`'s fee reduce Day `d+1`'s closing balance *before* deciding whether Day `d+1` triggers an overdraft fee?
- **Resolution**: **Yes.** Evaluating `d = 1..current_day` sequentially appends Day `d`'s fee immediately with `value_date = d`, so Day `d+1`'s closing balance (`value_date <= d+1`) strictly honors Rule 1 (*"all entries with value_date ≤ that day"*).
- **Impact**: In E1–E10, Day 3 stays positive (`+5.00`) even after Day 2's `-25.00` fee, so fee-on-fee does not create an extra fee in the main stream; `test_fee_induced_cascading_overdraft` explicitly verifies the cascading case when a small credit does not cover both principal and prior fee.

## 4. Intraday vs End-of-Day Timing of Retroactive Overdraft Fees (`E7` vs `E8`)

- **Ambiguity**: On Day 5, `E7` (backdated debit) arrives before `E8` (`Auth-B` hold). Are retroactive fees for Days 2 and 4 booked immediately when `E7` arrives intraday, or at End of Day 5?
- **Resolution**: **End of Day (EOD) batch assessment.** Overdraft fees are defined on *"that day's closing ledger balance"*.
- **Impact**: In E1–E10, `ACC-001`'s intraday ledger balance after `E7` is already `-335.00` before any fees, so `Auth-B` (`90.00`) is declined either way. However, when a backdated debit leaves intraday balance slightly positive while guaranteeing a retroactive fee for a closed day, EOD deferral creates a real intraday authorization race — explicitly exposed by our failing design-limit test (`tests/test_design_limits.py`).

## 5. Unmatched Settlement Semantics (`E6` / `Auth-Z`)

- **Ambiguity**: Should a `SETTLEMENT` whose `auth_id` has no preceding `AUTHORIZATION` be (a) rejected so funds do not leave the account, or (b) force-posted to the ledger with an exception flag?
- **Resolution**: **(b) Force-post + `UNMATCHED_SETTLEMENT` error.** In payment/card rails (ISO 8583 / Visa / Mastercard clearing), settlement represents funds already settled at the scheme (offline POS, transit/inflight, STIP, expired holds, mismatched clearing refs). Rejecting clearing silently breaks GL/nostro reconciliation; force-posting preserves accounting integrity while flagging the item for dispute/chargeback operations. (Full critique in `REJECTED.md` under AC-4.)

## 6. Partial / Lower Settlement Hold Release (`E5`: `185.00` vs `200.00` Hold)

- **Ambiguity**: `Auth-A` held `AED 200.00` on Day 2 and settles for `AED 185.00` on Day 4 (`E5`). Should the remaining `AED 15.00` hold be (a) released immediately (single final settlement) or (b) retained for potential multi-capture?
- **Resolution**: **(a) Single final settlement releases the full `200.00` hold**, freeing `AED 15.00` back into available balance immediately. The event wording (*"Auth-A settles for AED 185.00"*) indicates final settlement rather than a partial capture flag.
- **Impact**: Day 4 active holds drop to `AED 0.00` and available balance equals ledger balance (`AED 285.00`).

## 7. Over-Authorization Settlement (Settling Above Held Amount)

- **Ambiguity**: What if a matched settlement exceeds the original authorization hold (common for restaurant tips, hotel incidentals, or FX settlement drift)?
- **Resolution**: **Force-post the full settled amount**, release the entire hold (`active_hold_minor = 0`), transition auth to `SETTLED`, and emit a `WARNING` (`OVER_AUTH_SETTLEMENT`). Verified in `test_over_authorization_settlement_force_posts_with_warning`.

## 8. Unsettled Authorization Hold Expiry (`Auth-B`)

- **Ambiguity**: The spec states *"Auth-B is never settled inside the window"* without specifying a hold expiry TTL. Do active holds expire after N days, and do they affect ledger balance or interest?
- **Resolution**: Active holds reduce available balance only (never ledger balance, never overdraft fees, never interest). Standard card retail hold TTL is 7 days (`DEFAULT_AUTH_HOLD_TTL_DAYS = 7`), exceeding the 6-day window so approved unsettled holds stay active through Day 6. In E1–E10, `Auth-B` is declined on Day 5 anyway because available balance is `-335.00`.

## 9. Overdraft Fee Currency for Non-AED Accounts (`ACC-002` in `BHD`)

- **Ambiguity**: Rule 1 specifies *"Overdraft fee: AED 25.00"* without specifying a `BHD` fee amount or FX conversion rule if `ACC-002` ever closes negative.
- **Resolution**: Configure overdraft fees per currency (`OVERDRAFT_FEES_MINOR = {"AED": 2_500}`). Never book `AED` minor units into a `BHD` ledger and never invent an FX rate; if a `BHD` account closes negative without a configured `BHD` fee, emit an explicit `UNCONFIGURED_OVERDRAFT_FEE` error.

## 10. Principal Reversal vs Consequential Overdraft Fees (`E9` Reversing `E7`)

- **Ambiguity**: When `E9` reverses `E7` (`value_date = Day 2`) on Day 6, should the engine (a) reverse only `E7`'s principal (`+620.00`), leaving Day 5's 3 overdraft fees intact unless explicitly waived, or (b) automatically emit compensating fee-reversal credits for Days 2, 4, and 5?
- **Resolution**: **(a) Principal-only reversal.** A bare `REVERSAL` carries no reason code distinguishing bank/clearing error (where operations waives fees) from customer-fault return/dispute (where fees often stand). The engine reverses `E7` cleanly (`+620.00`, `value_date = Day 2`), preserves Day 5 history immutably, and supports explicit append-only fee reversals if operations submits a `REVERSAL` targeting `FEE-ACC-001-D2` (verified in `test_explicit_fee_reversal_is_supported_append_only`).

## 11. Interest Accrual Basis After Backdated Reversals and Late Arrivals

- **Ambiguity**: Should daily interest accruals be (a) frozen at each day's EOD as originally known (so `ACC-001` gets 0 interest on Day 5 and `ACC-002` gets 0 on Day 5), or (b) evaluated at Day 6 capitalization across each day's final restated value-dated closing balance (`as_of_day = 6`)?
- **Resolution**: **(b) Value-date restatement at Day 6 capitalization.** In banking, `value_date` (*Valuta*) is by definition the interest-bearing date; that is why `E7`/`E9` carry `value_date = Day 2` and why interest capitalizes as a single credit at End of Day 6 rather than daily.
- **Impact**: `ACC-001` earns interest on its restated positive Days 1–6 balances (`250, 225, 625, 235, 210, 210` -> `AED 0.70`), and `ACC-002` earns interest on both Day 5 and Day 6 (`10.000, 10.000` -> `BHD 0.008`).

## 12. Interest Rounding Mode & Reconciliation Strategy

- **Ambiguity**: The spec requires *"The rounded daily accruals must sum exactly to the capitalized total"* without specifying (a) rounding tie-breaker (`ROUND_HALF_EVEN` vs `ROUND_HALF_UP`), or (b) how to reconcile `sum(round(daily_d))` with `round(sum(exact_daily_d))` when they diverge (as they do on `ACC-001`: `0.69` vs `0.70`).
- **Resolution**: **Cumulative residual carry-forward with `ROUND_HALF_EVEN`**: `R_d = round(U_d) - round(U_{d-1})` where `U_d` is cumulative exact accrual through Day `d`. By telescoping sum, `sum(R_d) == round(U_6)` identically, bounding cumulative rounding error to `±0.5` minor units without discarding any remainder.

## 13. Capitalized Interest Credit vs Day 6 Accrual / Overdraft Ordering

- **Ambiguity**: At End of Day 6, does the capitalized interest credit (a) count toward Day 6's overdraft check or earn interest on Day 6 itself, or (b) post *after* Day 6's overdraft check and Day 6's interest accrual calculation?
- **Resolution**: **(b) Post after Day 6 overdraft evaluation and accrual computation.** Interest cannot compound on itself on the day it is calculated, and accrued interest does not retroactively cure a Day 6 closing overdraft before capitalization.

## 14. Remainder Allocation Order in `E10` Split (`BHD 10.000 / 3`)

- **Ambiguity**: Splitting `10,000` fils into 3 instalments leaves a 1-fil (`0.001 BHD`) remainder. Should the extra fil go to the first instalment (`3.334, 3.333, 3.333`) or the last (`3.333, 3.333, 3.334`), and should E10 produce 3 separate ledger entries or 1 combined entry?
- **Resolution**: Post **3 distinct append-only `CREDIT` entries** (`E10-1`, `E10-2`, `E10-3`) with front-loaded Euclidean remainder distribution (`3.334, 3.333, 3.333`). Front-loading `+1` minor unit to the first `r` instalments generalizes cleanly to any remainder `r` without creating a lumpy final instalment (e.g., `10.00 / 6` produces `1.67×4 + 1.66×2`, never `1.66×5 + 1.70`).

## 15. Reversal Validation: Double Reversal & Non-Ledger Targets

- **Ambiguity**: What happens if a `REVERSAL` event targets (a) an already-reversed entry, (b) an `AUTHORIZATION` event (which never posted a ledger entry), or (c) an unknown `event_id`?
- **Resolution**: Reject without posting and log explicit errors (`ALREADY_REVERSED` or `INVALID_REVERSAL_TARGET`). Only posted ledger entries can be reversed, and each entry can be reversed at most once.

## 16. Ingestion Boundary Validation (Duplicate IDs, Currency Mismatch, Non-Positive Amounts)

- **Ambiguity**: The spec does not define error handling for malformed events (duplicate `event_id`, wrong currency for account, zero/negative amount, unknown account, or `value_date < 1`).
- **Resolution**: Enforce strict boundary validation before appending: reject invalid events without mutating state and record structured `LedgerError` entries (`DUPLICATE_EVENT_ID`, `UNKNOWN_ACCOUNT`, `CURRENCY_MISMATCH`, `INVALID_AMOUNT`, `INVALID_VALUE_DATE`).
