"""Append-only, bitemporal in-memory account ledger engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_HALF_EVEN

from ledger.types import (
    AccountDaySnapshot,
    AccountSpec,
    AuthRecord,
    AuthStatus,
    DailyInterestAccrual,
    DayReport,
    EntryType,
    EventType,
    LedgerEntry,
    LedgerError,
    LedgerEvent,
    Money,
    Severity,
    format_minor,
    get_currency_spec,
)

# Domain constants (every value documented in NUMBERS.md)
WINDOW_START_DAY: int = 1
WINDOW_END_DAY: int = 6
OVERDRAFT_FEES_MINOR: Mapping[str, int] = {"AED": 2_500}  # AED 25.00 in fils
DAILY_INTEREST_RATE: Decimal = Decimal("0.0004")  # 0.04% per day
INTEREST_ROUNDING_MODE: str = ROUND_HALF_EVEN
MIN_AVAILABLE_BALANCE_AFTER_HOLD_MINOR: int = 0
DEFAULT_AUTH_HOLD_TTL_DAYS: int = 7  # Exceeds 6-day window; holds stay active unless settled


class Ledger:
    """In-memory, append-only bitemporal account ledger core.

    Invariants:
    - Append-only: entries, authorization transitions, and errors are immutable
      and never mutated or deleted once appended.
    - Bitemporal: every entry records both `recorded_day` (when booked into the
      ledger) and `value_date` (effective date for balances, fees, and interest).
    - Exact currency precision: all amounts are stored as integer minor units in
      each account's native currency scale (AED: 2 dp, BHD: 3 dp).
    """

    def __init__(
        self,
        accounts: Sequence[AccountSpec],
        *,
        overdraft_fees_minor: Mapping[str, int] = OVERDRAFT_FEES_MINOR,
        daily_interest_rate: Decimal = DAILY_INTEREST_RATE,
        capitalization_day: int = WINDOW_END_DAY,
    ) -> None:
        if not accounts:
            raise ValueError("Ledger requires at least one account.")
        self._accounts: dict[str, AccountSpec] = {}
        for account in accounts:
            if account.account_id in self._accounts:
                raise ValueError(f"Duplicate account_id: {account.account_id!r}")
            self._accounts[account.account_id] = account

        self._overdraft_fees_minor: dict[str, int] = dict(overdraft_fees_minor)
        self._daily_interest_rate: Decimal = daily_interest_rate
        self._capitalization_day: int = capitalization_day

        self._entries: list[LedgerEntry] = []
        self._auth_log: list[AuthRecord] = []
        self._errors: list[LedgerError] = []
        self._day_reports: list[DayReport] = []

        self._processed_event_ids: set[str] = set()
        self._assessed_fee_days: set[tuple[str, int]] = set()
        self._reversed_entry_ids: set[str] = set()
        self._sequence: int = 0
        self._last_closed_day: int = 0

    @property
    def accounts(self) -> Mapping[str, AccountSpec]:
        return dict(self._accounts)

    @property
    def entries(self) -> tuple[LedgerEntry, ...]:
        return tuple(self._entries)

    @property
    def auth_log(self) -> tuple[AuthRecord, ...]:
        return tuple(self._auth_log)

    @property
    def errors(self) -> tuple[LedgerError, ...]:
        return tuple(self._errors)

    @property
    def day_reports(self) -> tuple[DayReport, ...]:
        return tuple(self._day_reports)

    def _next_seq(self) -> int:
        self._sequence += 1
        return self._sequence

    def _record_error(
        self,
        *,
        day: int,
        source_event_id: str,
        account_id: str,
        code: str,
        severity: Severity,
        message: str,
    ) -> LedgerError:
        err = LedgerError(
            sequence_no=self._next_seq(),
            day=day,
            source_event_id=source_event_id,
            account_id=account_id,
            code=code,
            severity=severity,
            message=message,
        )
        self._errors.append(err)
        return err

    def closing_ledger_balance(
        self,
        account_id: str,
        value_day: int,
        *,
        as_of_day: int | None = None,
    ) -> int:
        """Return signed minor-unit ledger balance for all entries with value_date <= value_day."""
        account = self._accounts[account_id]
        total = account.opening_balance_minor
        for entry in self._entries:
            if entry.account_id != account_id:
                continue
            if entry.value_date > value_day:
                continue
            if as_of_day is not None and entry.recorded_day > as_of_day:
                continue
            total += entry.amount_minor
        return total

    def authorization_states(
        self,
        account_id: str,
        *,
        as_of_day: int | None = None,
    ) -> dict[str, AuthRecord]:
        """Derive latest authorization state per auth_id from the append-only auth log."""
        latest: dict[str, AuthRecord] = {}
        for record in self._auth_log:
            if record.account_id != account_id:
                continue
            if as_of_day is not None and record.recorded_day > as_of_day:
                continue
            latest[record.auth_id] = record
        return latest

    def active_holds_minor(
        self,
        account_id: str,
        *,
        as_of_day: int | None = None,
    ) -> int:
        """Sum currently active authorization holds for an account."""
        states = self.authorization_states(account_id, as_of_day=as_of_day)
        return sum(rec.active_hold_minor for rec in states.values())

    def available_balance(
        self,
        account_id: str,
        value_day: int,
        *,
        as_of_day: int | None = None,
    ) -> int:
        """Return ledger balance minus active holds."""
        return self.closing_ledger_balance(
            account_id, value_day, as_of_day=as_of_day
        ) - self.active_holds_minor(account_id, as_of_day=as_of_day)

    def _parse_positive_amount(
        self,
        event: LedgerEvent,
        account: AccountSpec,
        current_day: int,
    ) -> Money | None:
        if event.currency is None or event.currency != account.currency:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="CURRENCY_MISMATCH",
                severity=Severity.ERROR,
                message=(
                    f"Event {event.event_id} currency {event.currency!r} does not match "
                    f"account {account.account_id} currency {account.currency!r}."
                ),
            )
            return None
        if event.amount is None:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="INVALID_AMOUNT",
                severity=Severity.ERROR,
                message=f"Event {event.event_id} is missing an amount.",
            )
            return None
        try:
            money = Money.from_decimal(account.currency, event.amount)
        except (TypeError, ValueError) as exc:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="INVALID_AMOUNT",
                severity=Severity.ERROR,
                message=f"Event {event.event_id} invalid amount: {exc}",
            )
            return None
        if money.minor_units <= 0:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="INVALID_AMOUNT",
                severity=Severity.ERROR,
                message=f"Event {event.event_id} amount must be strictly positive, got {money.format()}.",
            )
            return None
        return money

    def apply_event(self, event: LedgerEvent, *, current_day: int) -> None:
        """Ingest one event into the append-only ledger during `current_day`."""
        if current_day <= self._last_closed_day:
            raise ValueError(
                f"Cannot apply event {event.event_id} on already-closed day {current_day} "
                f"(last closed day: {self._last_closed_day})."
            )

        if event.event_id in self._processed_event_ids:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="DUPLICATE_EVENT_ID",
                severity=Severity.ERROR,
                message=f"Duplicate event_id {event.event_id!r} rejected.",
            )
            return

        if event.account_id not in self._accounts:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="UNKNOWN_ACCOUNT",
                severity=Severity.ERROR,
                message=f"Account {event.account_id!r} does not exist.",
            )
            return

        if event.value_date < WINDOW_START_DAY:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="INVALID_VALUE_DATE",
                severity=Severity.ERROR,
                message=f"Event {event.event_id} has invalid value_date {event.value_date}.",
            )
            return

        self._processed_event_ids.add(event.event_id)
        account = self._accounts[event.account_id]

        if event.booked_day < current_day:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=event.account_id,
                code="OUT_OF_ORDER_BOOKING_DATE",
                severity=Severity.WARNING,
                message=(
                    f"Event {event.event_id} arrived during Day {current_day} with earlier "
                    f"booked_day=Day {event.booked_day}; recorded append-only on Day {current_day} "
                    f"with value_date=Day {event.value_date}."
                ),
            )

        if event.event_type == EventType.CREDIT:
            self._handle_credit(event, account, current_day)
        elif event.event_type == EventType.DEBIT:
            self._handle_debit(event, account, current_day)
        elif event.event_type == EventType.AUTHORIZATION:
            self._handle_authorization(event, account, current_day)
        elif event.event_type == EventType.SETTLEMENT:
            self._handle_settlement(event, account, current_day)
        elif event.event_type == EventType.REVERSAL:
            self._handle_reversal(event, account, current_day)
        else:
            raise ValueError(f"Unsupported event_type: {event.event_type!r}")

    def _handle_credit(self, event: LedgerEvent, account: AccountSpec, current_day: int) -> None:
        money = self._parse_positive_amount(event, account, current_day)
        if money is None:
            return
        if event.instalments < 1:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="INVALID_INSTALMENTS",
                severity=Severity.ERROR,
                message=f"Event {event.event_id} instalments must be >= 1, got {event.instalments}.",
            )
            return

        parts = money.split_equal(event.instalments)
        for idx, part in enumerate(parts, start=1):
            entry_id = event.event_id if event.instalments == 1 else f"{event.event_id}-{idx}"
            note = (
                event.description
                if event.instalments == 1
                else f"Instalment {idx}/{event.instalments} of {money.format()}"
            )
            self._entries.append(
                LedgerEntry(
                    sequence_no=self._next_seq(),
                    entry_id=entry_id,
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    currency=account.currency,
                    entry_type=EntryType.CREDIT,
                    amount_minor=part.minor_units,
                    booked_day=event.booked_day,
                    recorded_day=current_day,
                    value_date=event.value_date,
                    note=note,
                )
            )

    def _handle_debit(self, event: LedgerEvent, account: AccountSpec, current_day: int) -> None:
        money = self._parse_positive_amount(event, account, current_day)
        if money is None:
            return
        self._entries.append(
            LedgerEntry(
                sequence_no=self._next_seq(),
                entry_id=event.event_id,
                source_event_id=event.event_id,
                account_id=account.account_id,
                currency=account.currency,
                entry_type=EntryType.DEBIT,
                amount_minor=-money.minor_units,
                booked_day=event.booked_day,
                recorded_day=current_day,
                value_date=event.value_date,
                note=event.description,
            )
        )

    def _handle_authorization(
        self, event: LedgerEvent, account: AccountSpec, current_day: int
    ) -> None:
        money = self._parse_positive_amount(event, account, current_day)
        if money is None:
            return
        if not event.auth_id:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="MISSING_AUTH_ID",
                severity=Severity.ERROR,
                message=f"Authorization event {event.event_id} is missing auth_id.",
            )
            return

        existing = self.authorization_states(account.account_id)
        if event.auth_id in existing:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="DUPLICATE_AUTH_ID",
                severity=Severity.ERROR,
                message=f"Authorization {event.auth_id!r} already exists on {account.account_id}.",
            )
            return

        available = self.available_balance(account.account_id, value_day=current_day)
        projected = available - money.minor_units
        if projected >= MIN_AVAILABLE_BALANCE_AFTER_HOLD_MINOR:
            self._auth_log.append(
                AuthRecord(
                    sequence_no=self._next_seq(),
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    auth_id=event.auth_id,
                    currency=account.currency,
                    status=AuthStatus.ACTIVE,
                    authorized_minor=money.minor_units,
                    settled_minor=None,
                    active_hold_minor=money.minor_units,
                    booked_day=event.booked_day,
                    recorded_day=current_day,
                    value_date=event.value_date,
                    note="Approved; hold placed on available balance.",
                )
            )
        else:
            self._auth_log.append(
                AuthRecord(
                    sequence_no=self._next_seq(),
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    auth_id=event.auth_id,
                    currency=account.currency,
                    status=AuthStatus.DECLINED,
                    authorized_minor=money.minor_units,
                    settled_minor=None,
                    active_hold_minor=0,
                    booked_day=event.booked_day,
                    recorded_day=current_day,
                    value_date=event.value_date,
                    note=(
                        f"Declined; available {format_minor(account.currency, available)} "
                        f"minus hold {money.format()} = {format_minor(account.currency, projected)} < 0."
                    ),
                )
            )
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="AUTHORIZATION_DECLINED",
                severity=Severity.ERROR,
                message=(
                    f"Authorization {event.auth_id} ({money.format()}) declined: available "
                    f"balance {format_minor(account.currency, available)} would drop to "
                    f"{format_minor(account.currency, projected)}."
                ),
            )

    def _handle_settlement(
        self, event: LedgerEvent, account: AccountSpec, current_day: int
    ) -> None:
        money = self._parse_positive_amount(event, account, current_day)
        if money is None:
            return
        if not event.auth_id:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="MISSING_AUTH_ID",
                severity=Severity.ERROR,
                message=f"Settlement event {event.event_id} is missing auth_id.",
            )
            return

        states = self.authorization_states(account.account_id)
        prior = states.get(event.auth_id)

        if prior is not None and prior.status == AuthStatus.ACTIVE:
            released_minor = prior.active_hold_minor - money.minor_units
            self._entries.append(
                LedgerEntry(
                    sequence_no=self._next_seq(),
                    entry_id=event.event_id,
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    currency=account.currency,
                    entry_type=EntryType.SETTLEMENT,
                    amount_minor=-money.minor_units,
                    booked_day=event.booked_day,
                    recorded_day=current_day,
                    value_date=event.value_date,
                    auth_id=event.auth_id,
                    note=f"Matched settlement for {event.auth_id}",
                )
            )
            if released_minor >= 0:
                note = (
                    f"Settled for {money.format()}; released unused hold "
                    f"{format_minor(account.currency, released_minor)}."
                )
            else:
                over_minor = -released_minor
                note = (
                    f"Settled for {money.format()} exceeding authorization by "
                    f"{format_minor(account.currency, over_minor)}."
                )
                self._record_error(
                    day=current_day,
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    code="OVER_AUTH_SETTLEMENT",
                    severity=Severity.WARNING,
                    message=(
                        f"Settlement {event.event_id} for {event.auth_id} ({money.format()}) "
                        f"exceeds authorized hold {format_minor(account.currency, prior.authorized_minor)}."
                    ),
                )
            self._auth_log.append(
                AuthRecord(
                    sequence_no=self._next_seq(),
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    auth_id=event.auth_id,
                    currency=account.currency,
                    status=AuthStatus.SETTLED,
                    authorized_minor=prior.authorized_minor,
                    settled_minor=money.minor_units,
                    active_hold_minor=0,
                    booked_day=event.booked_day,
                    recorded_day=current_day,
                    value_date=event.value_date,
                    note=note,
                )
            )
            return

        # Unmatched settlement: clearing is a binding scheme obligation (offline/force-post,
        # STIP, expired auth, or mismatched reference). Force-post to preserve GL/scheme
        # reconciliation and emit an exception for operations/chargeback review.
        reason = (
            f"no preceding authorization {event.auth_id!r} in ledger"
            if prior is None
            else f"authorization {event.auth_id!r} is in non-active state {prior.status.value}"
        )
        self._entries.append(
            LedgerEntry(
                sequence_no=self._next_seq(),
                entry_id=event.event_id,
                source_event_id=event.event_id,
                account_id=account.account_id,
                currency=account.currency,
                entry_type=EntryType.SETTLEMENT,
                amount_minor=-money.minor_units,
                booked_day=event.booked_day,
                recorded_day=current_day,
                value_date=event.value_date,
                auth_id=event.auth_id,
                note=f"Force-posted unmatched settlement ({reason})",
            )
        )
        self._auth_log.append(
            AuthRecord(
                sequence_no=self._next_seq(),
                source_event_id=event.event_id,
                account_id=account.account_id,
                auth_id=event.auth_id,
                currency=account.currency,
                status=AuthStatus.UNMATCHED_SETTLED,
                authorized_minor=prior.authorized_minor if prior else 0,
                settled_minor=money.minor_units,
                active_hold_minor=0,
                booked_day=event.booked_day,
                recorded_day=current_day,
                value_date=event.value_date,
                note=f"Force-posted {money.format()} ({reason}); flagged for ops/dispute review.",
            )
        )
        self._record_error(
            day=current_day,
            source_event_id=event.event_id,
            account_id=account.account_id,
            code="UNMATCHED_SETTLEMENT",
            severity=Severity.ERROR,
            message=(
                f"Settlement {event.event_id} ({money.format()}) force-posted for {event.auth_id}: "
                f"{reason}. Flagged for reconciliation/chargeback review."
            ),
        )

    def _handle_reversal(self, event: LedgerEvent, account: AccountSpec, current_day: int) -> None:
        if not event.target_event_id:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="INVALID_REVERSAL_TARGET",
                severity=Severity.ERROR,
                message=f"Reversal {event.event_id} is missing target_event_id.",
            )
            return

        targets = [
            entry
            for entry in self._entries
            if entry.account_id == account.account_id
            and (
                entry.entry_id == event.target_event_id
                or entry.source_event_id == event.target_event_id
            )
        ]
        if not targets:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="INVALID_REVERSAL_TARGET",
                severity=Severity.ERROR,
                message=(
                    f"Reversal {event.event_id} target {event.target_event_id!r} not found "
                    f"among posted ledger entries on {account.account_id}."
                ),
            )
            return

        already_reversed = [t for t in targets if t.entry_id in self._reversed_entry_ids]
        if already_reversed:
            self._record_error(
                day=current_day,
                source_event_id=event.event_id,
                account_id=account.account_id,
                code="ALREADY_REVERSED",
                severity=Severity.ERROR,
                message=(
                    f"Reversal {event.event_id} rejected: target {event.target_event_id!r} "
                    f"was already reversed."
                ),
            )
            return

        for idx, target in enumerate(targets, start=1):
            self._reversed_entry_ids.add(target.entry_id)
            rev_entry_id = event.event_id if len(targets) == 1 else f"{event.event_id}-{idx}"
            self._entries.append(
                LedgerEntry(
                    sequence_no=self._next_seq(),
                    entry_id=rev_entry_id,
                    source_event_id=event.event_id,
                    account_id=account.account_id,
                    currency=account.currency,
                    entry_type=EntryType.REVERSAL,
                    amount_minor=-target.amount_minor,
                    booked_day=event.booked_day,
                    recorded_day=current_day,
                    value_date=event.value_date,
                    reverses_entry_id=target.entry_id,
                    note=f"Reversal of {target.entry_id} (principal only)",
                )
            )

    def _assess_overdraft_fees(
        self, account: AccountSpec, current_day: int
    ) -> tuple[LedgerEntry, ...]:
        """Chronologically evaluate value-dated closing balances for Days 1..current_day."""
        assessed: list[LedgerEntry] = []
        for eval_day in range(WINDOW_START_DAY, current_day + 1):
            if (account.account_id, eval_day) in self._assessed_fee_days:
                continue
            closing_minor = self.closing_ledger_balance(
                account.account_id, value_day=eval_day, as_of_day=current_day
            )
            if closing_minor >= 0:
                continue

            fee_minor = self._overdraft_fees_minor.get(account.currency)
            if fee_minor is None:
                self._record_error(
                    day=current_day,
                    source_event_id=f"EOD-D{current_day}",
                    account_id=account.account_id,
                    code="UNCONFIGURED_OVERDRAFT_FEE",
                    severity=Severity.ERROR,
                    message=(
                        f"Account {account.account_id} ({account.currency}) closed negative on "
                        f"Day {eval_day} ({format_minor(account.currency, closing_minor)}), "
                        f"but no overdraft fee is configured for {account.currency}."
                    ),
                )
                continue

            self._assessed_fee_days.add((account.account_id, eval_day))
            fee_entry = LedgerEntry(
                sequence_no=self._next_seq(),
                entry_id=f"FEE-{account.account_id}-D{eval_day}",
                source_event_id=f"EOD-D{current_day}",
                account_id=account.account_id,
                currency=account.currency,
                entry_type=EntryType.OVERDRAFT_FEE,
                amount_minor=-fee_minor,
                booked_day=current_day,
                recorded_day=current_day,
                value_date=eval_day,
                note=(
                    f"Overdraft fee for Day {eval_day} closing balance "
                    f"{format_minor(account.currency, closing_minor)}"
                ),
            )
            self._entries.append(fee_entry)
            assessed.append(fee_entry)
        return tuple(assessed)

    def _capitalize_interest(
        self, account: AccountSpec, current_day: int
    ) -> tuple[tuple[DailyInterestAccrual, ...], LedgerEntry | None]:
        """Compute daily interest accruals with cumulative residual carry-forward rounding.

        Let U_d = sum_{k=1..d} exact_k be cumulative unrounded accrual through Day d.
        Day d's rounded accrual is R_d = round(U_d) - round(U_{d-1}) using ROUND_HALF_EVEN.
        By telescoping sum, sum(R_d) == round(U_N) identically: no remainder is discarded
        and daily rounded accruals reconcile exactly to the capitalized credit.
        """
        spec = get_currency_spec(account.currency)
        accruals: list[DailyInterestAccrual] = []
        cum_exact = Decimal("0")
        prev_cum_rounded_minor = 0

        for eval_day in range(WINDOW_START_DAY, current_day + 1):
            bal_minor = self.closing_ledger_balance(
                account.account_id, value_day=eval_day, as_of_day=current_day
            )
            if bal_minor > 0:
                bal_major = Decimal(bal_minor) / Decimal(spec.minor_unit_factor)
                exact_daily = bal_major * self._daily_interest_rate
            else:
                exact_daily = Decimal("0")

            cum_exact += exact_daily
            cum_rounded_minor = int(
                (cum_exact * spec.minor_unit_factor).to_integral_value(
                    rounding=INTEREST_ROUNDING_MODE
                )
            )
            daily_rounded_minor = cum_rounded_minor - prev_cum_rounded_minor
            prev_cum_rounded_minor = cum_rounded_minor

            accruals.append(
                DailyInterestAccrual(
                    account_id=account.account_id,
                    currency=account.currency,
                    day=eval_day,
                    closing_balance_minor=bal_minor,
                    exact_accrual=exact_daily,
                    cumulative_exact=cum_exact,
                    rounded_accrual_minor=daily_rounded_minor,
                )
            )

        total_minor = sum(item.rounded_accrual_minor for item in accruals)
        if total_minor <= 0:
            return tuple(accruals), None

        cap_entry = LedgerEntry(
            sequence_no=self._next_seq(),
            entry_id=f"INT-{account.account_id}-D{current_day}",
            source_event_id=f"EOD-D{current_day}",
            account_id=account.account_id,
            currency=account.currency,
            entry_type=EntryType.INTEREST_CAPITALIZATION,
            amount_minor=total_minor,
            booked_day=current_day,
            recorded_day=current_day,
            value_date=current_day,
            note=f"Capitalized interest for Days {WINDOW_START_DAY}-{current_day}",
        )
        self._entries.append(cap_entry)
        return tuple(accruals), cap_entry

    def close_day(self, day: int) -> DayReport:
        """Execute end-of-day overdraft assessment, Day-6 capitalization, and snapshot."""
        if day != self._last_closed_day + 1:
            raise ValueError(
                f"Days must close sequentially: expected Day {self._last_closed_day + 1}, got Day {day}."
            )

        snapshots: dict[str, AccountDaySnapshot] = {}
        for account_id, account in self._accounts.items():
            pre_fee_balances = {
                d: self.closing_ledger_balance(account_id, value_day=d, as_of_day=day)
                for d in range(WINDOW_START_DAY, day + 1)
            }
            fees_assessed = self._assess_overdraft_fees(account, current_day=day)

            accruals: tuple[DailyInterestAccrual, ...] = ()
            cap_entry: LedgerEntry | None = None
            if day == self._capitalization_day:
                accruals, cap_entry = self._capitalize_interest(account, current_day=day)

            post_balances = {
                d: self.closing_ledger_balance(account_id, value_day=d, as_of_day=day)
                for d in range(WINDOW_START_DAY, day + 1)
            }
            active_holds = self.active_holds_minor(account_id, as_of_day=day)
            closing_bal = post_balances[day]
            snapshots[account_id] = AccountDaySnapshot(
                account_id=account_id,
                currency=account.currency,
                day=day,
                closing_ledger_balance_minor=closing_bal,
                active_holds_minor=active_holds,
                available_balance_minor=closing_bal - active_holds,
                pre_fee_value_date_balances=pre_fee_balances,
                value_date_balances=post_balances,
                fees_assessed=fees_assessed,
                authorizations=self.authorization_states(account_id, as_of_day=day),
                interest_accruals=accruals,
                capitalized_interest_entry=cap_entry,
            )

        day_errors = tuple(err for err in self._errors if err.day == day)
        report = DayReport(day=day, accounts=snapshots, errors=day_errors)
        self._day_reports.append(report)
        self._last_closed_day = day
        return report

    def replay(
        self,
        events: Sequence[LedgerEvent],
        *,
        end_day: int = WINDOW_END_DAY,
    ) -> list[DayReport]:
        """Replay events strictly in stream order across Days 1..end_day."""
        current_day = self._last_closed_day + 1
        reports: list[DayReport] = []

        for event in events:
            while event.booked_day > current_day and current_day <= end_day:
                reports.append(self.close_day(current_day))
                current_day += 1
            self.apply_event(event, current_day=current_day)

        while current_day <= end_day:
            reports.append(self.close_day(current_day))
            current_day += 1

        return reports
