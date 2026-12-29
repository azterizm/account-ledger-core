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
