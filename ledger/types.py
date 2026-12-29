"""Core currency, exact minor-unit money, and immutable ledger record types."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum


@dataclass(frozen=True)
class CurrencySpec:
    """ISO currency precision specification."""

    code: str
    decimal_places: int

    @property
    def minor_unit_factor(self) -> int:
        return 10**self.decimal_places

    @property
    def quantum(self) -> Decimal:
        return Decimal(1).scaleb(-self.decimal_places)


CURRENCIES: dict[str, CurrencySpec] = {
    "AED": CurrencySpec(code="AED", decimal_places=2),
    "BHD": CurrencySpec(code="BHD", decimal_places=3),
}


def get_currency_spec(currency: str) -> CurrencySpec:
    """Return currency specification or raise ValueError for unsupported currency."""
    if currency not in CURRENCIES:
        raise ValueError(f"Unsupported currency: {currency!r}")
    return CURRENCIES[currency]


@dataclass(frozen=True)
class Money:
    """Exact fixed-point monetary amount stored as signed integer minor units."""

    currency: str
    minor_units: int

    def __post_init__(self) -> None:
        get_currency_spec(self.currency)
        if not isinstance(self.minor_units, int) or isinstance(self.minor_units, bool):
            raise TypeError(f"minor_units must be int, got {type(self.minor_units).__name__}")

    @classmethod
    def zero(cls, currency: str) -> Money:
        return cls(currency=currency, minor_units=0)

    @classmethod
    def from_decimal(cls, currency: str, amount: Decimal | str | int) -> Money:
        """Parse an exact major-unit amount into integer minor units without silent rounding."""
        spec = get_currency_spec(currency)
        if isinstance(amount, float):
            raise TypeError("Binary float amounts are forbidden; pass Decimal, str, or int.")
        try:
            dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal amount: {amount!r}") from exc
        if not dec.is_finite():
            raise ValueError(f"Non-finite amount: {amount!r}")

        scaled = dec * spec.minor_unit_factor
        if scaled != scaled.to_integral_value():
            raise ValueError(
                f"Amount {dec} exceeds {spec.code} precision ({spec.decimal_places} decimal places)."
            )
        return cls(currency=spec.code, minor_units=int(scaled))

    def to_decimal(self) -> Decimal:
        spec = get_currency_spec(self.currency)
        return (Decimal(self.minor_units) / Decimal(spec.minor_unit_factor)).quantize(spec.quantum)

    def format(self) -> str:
        """Render as '<CCY> <signed amount with thousands separators and exact scale>'."""
        spec = get_currency_spec(self.currency)
        dec = self.to_decimal()
        return f"{spec.code} {dec:,.{spec.decimal_places}f}"

    def split_equal(self, parts: int) -> tuple[Money, ...]:
        """Split a positive amount into `parts` instalments preserving exact minor-unit sum.

        Uses Euclidean division (`divmod`) and allocates the `+1` minor-unit remainder
        to the first `r` instalments so that:
          - sum(instalments) == self (exact conservation of money)
          - max(instalments) - min(instalments) <= 1 minor unit
        """
        if parts < 1:
            raise ValueError(f"Instalment count must be >= 1, got {parts}")
        if self.minor_units <= 0:
            raise ValueError(f"Cannot split non-positive amount: {self.format()}")
        base, remainder = divmod(self.minor_units, parts)
        return tuple(
            Money(currency=self.currency, minor_units=base + (1 if idx < remainder else 0))
            for idx in range(parts)
        )

    def _check_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            raise ValueError(f"Currency mismatch: {self.currency} vs {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._check_currency(other)
        return Money(currency=self.currency, minor_units=self.minor_units + other.minor_units)

    def __sub__(self, other: Money) -> Money:
        self._check_currency(other)
        return Money(currency=self.currency, minor_units=self.minor_units - other.minor_units)

    def __neg__(self) -> Money:
        return Money(currency=self.currency, minor_units=-self.minor_units)


def format_minor(currency: str, minor_units: int) -> str:
    """Format signed minor units using the currency's exact decimal precision."""
    return Money(currency=currency, minor_units=minor_units).format()


class EventType(str, Enum):
    CREDIT = "CREDIT"
    DEBIT = "DEBIT"
    AUTHORIZATION = "AUTHORIZATION"
    SETTLEMENT = "SETTLEMENT"
    REVERSAL = "REVERSAL"


class EntryType(str, Enum):
    CREDIT = "CREDIT"
    DEBIT = "DEBIT"
    SETTLEMENT = "SETTLEMENT"
    REVERSAL = "REVERSAL"
    OVERDRAFT_FEE = "OVERDRAFT_FEE"
    INTEREST_CAPITALIZATION = "INTEREST_CAPITALIZATION"


class AuthStatus(str, Enum):
    ACTIVE = "ACTIVE"
    SETTLED = "SETTLED"
    UNMATCHED_SETTLED = "UNMATCHED_SETTLED"
    DECLINED = "DECLINED"


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"


@dataclass(frozen=True)
class AccountSpec:
    """Immutable account configuration."""

    account_id: str
    currency: str
    opening_balance_minor: int = 0

    def __post_init__(self) -> None:
        get_currency_spec(self.currency)


@dataclass(frozen=True)
class LedgerEvent:
    """Inbound domain event submitted to the ledger stream."""

    event_id: str
    booked_day: int
    event_type: EventType
    account_id: str
    value_date: int
    currency: str | None = None
    amount: Decimal | str | None = None
    auth_id: str | None = None
    target_event_id: str | None = None
    instalments: int = 1
    description: str = ""


@dataclass(frozen=True)
class LedgerEntry:
    """Immutable append-only ledger posting."""

    sequence_no: int
    entry_id: str
    source_event_id: str
    account_id: str
    currency: str
    entry_type: EntryType
    amount_minor: int  # Signed: >0 credit, <0 debit/fee
    booked_day: int
    recorded_day: int
    value_date: int
    auth_id: str | None = None
    reverses_entry_id: str | None = None
    note: str = ""


@dataclass(frozen=True)
class AuthRecord:
    """Immutable append-only authorization state transition."""

    sequence_no: int
    source_event_id: str
    account_id: str
    auth_id: str
    currency: str
    status: AuthStatus
    authorized_minor: int
    settled_minor: int | None
    active_hold_minor: int
    booked_day: int
    recorded_day: int
    value_date: int
    note: str = ""


@dataclass(frozen=True)
class LedgerError:
    """Immutable exception or warning recorded during replay."""

    sequence_no: int
    day: int
    source_event_id: str
    account_id: str
    code: str
    severity: Severity
    message: str


@dataclass(frozen=True)
class DailyInterestAccrual:
    """Daily interest accrual breakdown for one account and day."""

    account_id: str
    currency: str
    day: int
    closing_balance_minor: int
    exact_accrual: Decimal
    cumulative_exact: Decimal
    rounded_accrual_minor: int


@dataclass(frozen=True)
class AccountDaySnapshot:
    """End-of-day account state snapshot."""

    account_id: str
    currency: str
    day: int
    closing_ledger_balance_minor: int
    active_holds_minor: int
    available_balance_minor: int
    pre_fee_value_date_balances: dict[int, int]
    value_date_balances: dict[int, int]
    fees_assessed: tuple[LedgerEntry, ...]
    authorizations: dict[str, AuthRecord]
    interest_accruals: tuple[DailyInterestAccrual, ...]
    capitalized_interest_entry: LedgerEntry | None


@dataclass(frozen=True)
class DayReport:
    """End-of-day report across all accounts for one business day."""

    day: int
    accounts: dict[str, AccountDaySnapshot]
    errors: tuple[LedgerError, ...]
