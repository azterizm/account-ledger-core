# Numbers & Chosen Constants

Every numeric constant and threshold defined in this codebase, where it lives, why that exact value was chosen, and what breaks if it were halved.

| Constant | Value | Location | Source |
|---|---|---|---|
| `CURRENCIES["AED"].decimal_places` | `2` (factor `100`) | `ledger/types.py` | ISO 4217 / spec |
| `CURRENCIES["BHD"].decimal_places` | `3` (factor `1000`) | `ledger/types.py` | ISO 4217 / spec |
| `WINDOW_START_DAY` | `1` | `ledger/engine.py` | Spec (Day 1–Day 6) |
| `WINDOW_END_DAY` | `6` | `ledger/engine.py` | Spec (Day 1–Day 6) |
| `OVERDRAFT_FEES_MINOR["AED"]` | `2_500` (`AED 25.00`) | `ledger/engine.py` | Spec |
| `DAILY_INTEREST_RATE` | `Decimal("0.0004")` (`0.04%/day`) | `ledger/engine.py` | Spec |
| `MIN_AVAILABLE_BALANCE_AFTER_HOLD_MINOR` | `0` | `ledger/engine.py` | Spec |
| `INTEREST_ROUNDING_MODE` | `ROUND_HALF_EVEN` (midpoint `0.5` minor unit) | `ledger/engine.py` | Design choice |
| `DEFAULT_AUTH_HOLD_TTL_DAYS` | `7` | `ledger/engine.py` | Design choice |
| Max overdraft fees per `(account, day)` | `1` | `ledger/engine.py` | Spec |
| E10 instalment count / remainder quantum | `3` parts / `+1` minor unit per remainder slot | `ledger/types.py`, `ledger/replay.py` | Spec / design choice |

---

## Detailed Justification ("Why This Value and Not Half It")

### 1. Currency Scales: `AED = 2` (`100` fils), `BHD = 3` (`1000` fils)

- **Why this value**: ISO 4217 defines the UAE Dirham (`AED`) with 2 decimal places (`100` fils per dirham) and the Bahraini Dinar (`BHD`) with 3 decimal places (`1000` fils per dinar). Storing amounts as signed integer minor units (`int`) eliminates IEEE-754 binary floating-point drift completely.
- **Why not half it**:
  - Halving `AED` scale to `1` decimal place (`10` minor units) makes valid amounts like `AED 0.08` or `AED 0.09` daily interest accruals unrepresentable and corrupts `AED 0.70` capitalization math.
  - Halving `BHD` scale to `1.5` is nonsensical for base-10 currency; reducing to `1` or `2` decimal places makes `BHD 3.334`, `BHD 3.333`, and `BHD 0.004` daily interest unrepresentable (rounding `BHD 0.004` to `0.00`, silently wiping out all `ACC-002` interest!).

### 2. Window Bounds: `WINDOW_START_DAY = 1`, `WINDOW_END_DAY = 6`

- **Why these values**: The specification defines a 6-day evaluation window (Day 1 through Day 6), with interest capitalizing as a single credit at End of Day 6. `WINDOW_START_DAY = 1` establishes 1-indexed business days matching the event stream (`Day 1`..`Day 6`).
- **Why not half them**:
  - Halving `WINDOW_START_DAY` to `0.5` is not a valid discrete business day; lowering to `0` would silently accept `value_date = 0` events outside the accounting window without flagging `INVALID_VALUE_DATE`.
  - Halving `WINDOW_END_DAY` to `3` truncates the stream before `E5` (Day 4 `Auth-A` settlement), `E6` (Day 4 unmatched `Auth-Z`), `E7` (Day 5 backdated debit), `E8` (`Auth-B`), `E9` (Day 6 reversal), and `E10` (`BHD` instalments) — missing every single bitemporal edge case and cutting interest capitalization in half.

### 3. Overdraft Fee: `OVERDRAFT_FEES_MINOR["AED"] = 2_500` (`AED 25.00`)

- **Why this value**: Non-negotiable rule: *"Overdraft fee: AED 25.00, assessed once per day per account when that day's closing ledger balance (all entries with value_date ≤ that day) is negative."* Stored as `2_500` fils in an explicit currency-keyed mapping so no fee is silently misapplied to a non-AED account (`BHD`).
- **Why not half it (`1_250` = `AED 12.50`)**:
  - Directly violates the non-negotiable fee schedule.
  - Structurally changes the test's boundary behavior: `AED 25.00` was deliberately chosen alongside `E4` (`+400.00`) and `E7` (`-620.00`) so that Day 3's closing balance after Day 2's fee is `-370.00 - 25.00 + 400.00 = +AED 5.00` (just barely positive, avoiding a Day 3 fee while still testing sequential fee propagation). Halving to `12.50` increases Day 3's buffer to `+17.50` and changes Day 5 closing from `-410.00` to `-372.50`, Day 6 pre-interest from `210.00` to `247.50`, and capitalized interest from `0.70` to `0.75`.

### 4. Daily Interest Rate: `DAILY_INTEREST_RATE = Decimal("0.0004")` (`0.04%/day`)

- **Why this value**: Non-negotiable rule: *"Daily interest: 0.04% per day on the closing ledger balance, positive balances only."* Expressed as exact `Decimal("0.0004")` (`4 / 10_000`) rather than binary `0.0004` (`float`), which cannot be represented exactly in base-2 (`0.0004000000000000000191686944095437...`).
- **Why not half it (`Decimal("0.0002")` = `0.02%/day`)**:
  - Directly violates the non-negotiable rate (corresponding to ~`7.3%` simple annual instead of ~`14.6%` simple annual).
  - Halving to `0.0002` shrinks `ACC-001`'s Days 4–6 fractional remainders from `0.004` to `0.002` (`3 × 0.002 = 0.006`, still drifting on Day 6, while reducing `ACC-002`'s exact daily accrual from `BHD 0.004` to `BHD 0.002` and halving capitalized customer interest from `AED 0.70` to `AED 0.35` and `BHD 0.008` to `BHD 0.004`).

### 5. Available Balance Floor: `MIN_AVAILABLE_BALANCE_AFTER_HOLD_MINOR = 0`

- **Why this value**: Non-negotiable rule: *"An authorization is approved only if the account's available balance — ledger balance minus active holds — remains at or above zero after the hold is applied."* Exact zero (`0` minor units) allows spending down to the last fil without triggering an overdraft via authorization.
- **Why not half it**:
  - Half of `0` is still `0`, which reflects why `0` is a canonical mathematical boundary (scale-invariant across currencies!). Any negative threshold (e.g., `-500` minor units) would permit authorizations to create unapproved credit lines/overdrafts, violating Rule 5; any positive floor (e.g., `+100`) would reject valid authorizations that consume an account's exact remaining balance.

### 6. Interest Rounding Policy: `INTEREST_ROUNDING_MODE = ROUND_HALF_EVEN` (Half-Unit Threshold `0.5`)

- **Why this value**: Banker's rounding (`ROUND_HALF_EVEN`) rounds ties at the exact `0.5` minor-unit midpoint toward the nearest even minor unit, preventing systematic upward or downward rounding bias across millions of accounts and days. Paired with cumulative residual carry-forward (`R_d = round(U_d) - round(U_{d-1})`), cumulative error stays strictly bounded within `±0.5` minor units over any horizon.
- **Why not half the midpoint threshold (`0.25` minor unit, i.e., asymmetric rounding)**:
  - Shifting the rounding boundary from `0.5` to `0.25` introduces a `+0.25` minor-unit systematic bias per rounding step (effectively rounding up whenever fractional value ≥ `0.25`), overpaying interest systematically across accounts and breaking symmetric financial rounding standards.

### 7. Default Authorization Hold TTL: `DEFAULT_AUTH_HOLD_TTL_DAYS = 7`

- **Why this value**: Visa and Mastercard standard retail card authorization holds expire after 7 calendar days if uncaptured (fuel/hotel/car-rental MCCs can be up to 30 days). Setting `7` exceeds the 6-day replay window (`WINDOW_END_DAY = 6`), which formally grounds why an approved hold that is never settled inside Days 1–6 remains `ACTIVE` through Day 6 rather than expiring silently mid-window.
- **Why not half it (`3` or `3.5` days)**:
  - Halving to `3` days would expire `Auth-A` (authorized Day 2, settled Day 4 -> 2 days elapsed, barely surviving) and would expire any Day 1 hold before Day 4 settlement, causing legitimate clearing settlements within standard card settlement windows (T+2 to T+5) to become spurious `UNMATCHED_SETTLED` exceptions.

### 8. Overdraft Fee Cap Per Account-Day: `1`

- **Why this value**: Non-negotiable rule: *"assessed once per day per account when that day's closing ledger balance ... is negative."* Enforced via `_assessed_fee_days: set[tuple[str, int]]`.
- **Why not half it (`0.5` -> `0`)**:
  - Halving an integer cap of `1` rounds down to `0` (disabling overdraft fees completely) or `0.5` (meaningless for a discrete event). Even on Days 5 and 6 when re-evaluating prior days, the cap of `1` guarantees Day 2 is never double-charged if another backdated debit later arrives for Day 2.

### 9. Instalment Remainder Quantum: `+1` Minor Unit Distributed to First `r` of `n` Instalments (`n = 3` for E10)

- **Why this value**: In integer minor units, `divmod(10_000, 3) = (3_333, 1)`. Distributing `+1` minor unit to each of the first `r` instalments (`r < n`) guarantees two mathematical invariants simultaneously:
  1. **Exact conservation**: `sum(instalments) == total` (`3,334 + 3,333 + 3,333 = 10,000` fils = `BHD 10.000`).
  2. **Minimal spread**: `max(instalments) - min(instalments) <= 1` minor unit (cannot be tighter in discrete integer units).
- **Why not half the quantum (`+0.5` minor unit)**:
  - Half a fil (`BHD 0.0005`) is below BHD's smallest legal currency unit (`0.001`) and cannot be stored or settled in BHD without violating the currency precision rule. Halving the number of instalments from `3` to `1.5` violates E10's specification ("three equal instalments").
