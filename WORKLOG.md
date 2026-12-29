# Engineering Worklog

Real, timestamped development log recorded incrementally as the ledger core was designed, built, tested, and verified. All timestamps are in local time (`PKT`, UTC+05:00).

## 2026-12-29 23:24:36 PKT — Specification Audit & Domain Analysis

- Audited the 6-day event stream (`E1`–`E10`), non-negotiable rules, and all 8 acceptance criteria by hand before writing any code.
- Identified 5 invalid acceptance criteria to refuse:
  - **AC-2**: Backdated debit `E7` (`value_date = Day 2`) depresses cumulative closing balances on Days 2, 4, and 5 (Day 3 recovers to `+5.00` after Day 2's `-25.00` fee), causing **3** overdraft fees rather than 1.
  - **AC-4**: Unmatched settlement `E6` (`Auth-Z`) cannot be rejected in an open-loop card/payment ledger without breaking GL/nostro reconciliation; it must be force-posted with an `UNMATCHED_SETTLEMENT` exception for operations/chargeback handling.
  - **AC-6**: Append-only immutability forbids deleting Day 5 balances or fee rows; `E9` reverses `E7`'s principal only (`+620.00`, `value_date = Day 2`), leaving previously booked fees standing until explicitly waived, and cannot undo `Auth-B`'s point-in-time decline on Day 5.
  - **AC-7**: Three instalments of `BHD 3.334` sum to `BHD 10.002`, creating `BHD 0.002` out of thin air; exact minor-unit Euclidean division yields `3.334`, `3.333`, `3.333`.
  - **AC-8**: Discarding interest rounding remainder directly violates the non-negotiable rule that rounded daily accruals sum exactly to the capitalized total; `ACC-001` actually exhibits a `0.01 AED` discrepancy between naive per-day rounding (`0.69`) and exact cumulative total (`0.702 -> 0.70`).
- Identified out-of-order delivery of `E10` (`booked_day = Day 5` listed after Day 6's `E9`) and decided to honor strict stream replay order with late-arrival detection plus bitemporal value-date restatement at Day 6 capitalization.
- Selected Python 3 standard library only (`int` minor units + `Decimal` formatting/rate math, `dataclasses(frozen=True)`, `unittest`) for zero external dependencies and deterministic fixed-point arithmetic.

## 2026-12-29 23:33:27 PKT — Repository Initialization

- Created `/Users/abdiel/Code/account-ledger-core` with `main` branch, `.gitignore`, and initial worklog.
- Ready to implement currency specs, minor-unit money primitives, and immutable ledger record types.

## 2026-12-29 23:35:22 PKT — Currency Metadata, Exact Minor-Unit Money & Immutable Records (`b975769`)

- Implemented `ledger/types.py` with ISO 4217 currency definitions (`AED` scale 2, `BHD` scale 3), exact signed-integer minor-unit `Money` (rejecting binary `float` and excess decimal places), Euclidean `split_equal()` conserving exact minor-unit sums, and frozen dataclasses for `LedgerEntry`, `AuthRecord`, `LedgerError`, `DailyInterestAccrual`, `AccountDaySnapshot`, and `DayReport`.
- Abandoned pure `Decimal` storage in favor of signed `int` minor units to eliminate silent scale drift across mixed-precision currencies.

## 2026-12-29 23:35:55 PKT — Append-Only Bitemporal Ledger Engine (`794c721`)

- Implemented `ledger/engine.py` with strict append-only logs (`_entries`, `_auth_log`, `_errors`) and zero in-place mutation (abandoned mutable authorization dictionary in favor of deriving current auth state from append-only `AuthRecord` transitions).
- Implemented chronological EOD overdraft fee assessment across `1..current_day`, force-posted unmatched settlements (`UNMATCHED_SETTLEMENT`), explicit principal-only reversals (`REVERSAL`), strict stream-order replay with out-of-order booking warnings (`OUT_OF_ORDER_BOOKING_DATE`), and Day-6 cumulative residual carry-forward interest capitalization (`ROUND_HALF_EVEN`).

## 2026-12-29 23:37:05 PKT — 6-Day Event Stream Replay Script (`048bc6d`)

- Implemented `ledger/replay.py` with the exact `E1`–`E10` event stream and formatted daily reporting.
- Executed `python3 -m ledger.replay` and verified every figure against hand calculations:
  - Day 2 closing at Day 5 pre-fee: `AED -370.00` (exact AC-1 match)
  - Day 5 fees: 3 fees (`D2`, `D4`, `D5` = `AED -75.00`; Day 3 recovers to `+AED 5.00`), closing `AED -410.00`; `Auth-B` declined
  - Day 6 `ACC-001`: pre-interest `AED 210.00`, daily accruals `0.10 + 0.09 + 0.25 + 0.09 + 0.09 + 0.08 = AED 0.70`, final closing `AED 210.70`
  - Day 6 `ACC-002`: late-arriving `E10` posted as `3.334 + 3.333 + 3.333 = BHD 10.000` (`value_date = Day 5`), interest `0.004 + 0.004 = BHD 0.008`, final closing `BHD 10.008`
- Refined Day 6 value-date balance display label from `pre-fee` to `pre-EOD` when no fees are assessed on Day 6.

## 2026-12-29 23:38:44 PKT — Test Suite & Annotated Failing Design-Limit Probe (`a30163a`, `7fedea9`)

- Added 18 core unit and replay tests in `tests/test_ledger.py` covering money precision, minor-unit splitting, all 6 replay days, accepted criteria, counter-proofs for all 5 refused criteria, append-only immutability, explicit fee reversal, fee-induced cascading overdraft, over-auth settlement, and validation guards. All 18 passed in `0.004s`.
- Added 1 inline-annotated failing test in `tests/test_design_limits.py` (`test_intraday_auth_blind_to_pending_retroactive_overdraft_fee`) exposing the real architectural boundary of EOD batch fee assessment: an intraday authorization approved before EOD retroactive fee booking can be pushed into negative available balance (`AED -15.00`) at EOD without any subsequent customer debit.

## 2026-12-29 23:38:51 PKT — Documentation Deliverables

- Authored `NUMBERS.md` (all 9 constant groups justified against halving), `AMBIGUITIES.md` (16 domain/spec ambiguities resolved), `REJECTED.md` (5 refused acceptance criteria with counter-proofs + 6 mid-build approaches abandoned), and `README.md` (usage, output guide, summary table).
- Next: commit documentation, publish public GitHub repository via `gh`, and verify unauthenticated access and test runs.

## 2026-12-29 23:39:38 PKT — GitHub Publication & Public Access Verification (`0582982`)

- Published public GitHub repository `https://github.com/azterizm/account-ledger-core` via `gh repo create` with intact, unsquashed commit history (`7` commits on `main`).
- Added repository topics (`ledger`, `fintech`, `bitemporal`, `accounting`, `python`).
- Verified public visibility (`isPrivate: false`, `visibility: PUBLIC`) and unauthenticated `HTTP/2 200` responses for both the repository page and `raw.githubusercontent.com/.../README.md`.
