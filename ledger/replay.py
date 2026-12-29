"""Runnable 6-day event stream replay and formatted daily report printer."""

from __future__ import annotations

from ledger.engine import WINDOW_END_DAY, Ledger
from ledger.types import (
    AccountSpec,
    DayReport,
    EventType,
    LedgerEvent,
    format_minor,
)


def default_accounts() -> tuple[AccountSpec, ...]:
    """Return the two accounts defined in the specification."""
    return (
        AccountSpec(account_id="ACC-001", currency="AED", opening_balance_minor=0),
        AccountSpec(account_id="ACC-002", currency="BHD", opening_balance_minor=0),
    )


def default_event_stream() -> tuple[LedgerEvent, ...]:
    """Return events E1-E10 in the exact replay order specified."""
    return (
        LedgerEvent(
            event_id="E1",
            booked_day=1,
            event_type=EventType.CREDIT,
            account_id="ACC-001",
            currency="AED",
            amount="1200.00",
            value_date=1,
            description="Opening funding credit",
        ),
        LedgerEvent(
            event_id="E2",
            booked_day=1,
            event_type=EventType.DEBIT,
            account_id="ACC-001",
            currency="AED",
            amount="950.00",
            value_date=1,
            description="Day 1 debit",
        ),
        LedgerEvent(
            event_id="E3",
            booked_day=2,
            event_type=EventType.AUTHORIZATION,
            account_id="ACC-001",
            currency="AED",
            amount="200.00",
            value_date=2,
            auth_id="Auth-A",
            description="Card authorization hold Auth-A",
        ),
        LedgerEvent(
            event_id="E4",
            booked_day=3,
            event_type=EventType.CREDIT,
            account_id="ACC-001",
            currency="AED",
            amount="400.00",
            value_date=3,
            description="Day 3 credit",
        ),
        LedgerEvent(
            event_id="E5",
            booked_day=4,
            event_type=EventType.SETTLEMENT,
            account_id="ACC-001",
            currency="AED",
            amount="185.00",
            value_date=4,
            auth_id="Auth-A",
            description="Settlement of Auth-A",
        ),
        LedgerEvent(
            event_id="E6",
            booked_day=4,
            event_type=EventType.SETTLEMENT,
            account_id="ACC-001",
            currency="AED",
            amount="180.00",
            value_date=4,
            auth_id="Auth-Z",
            description="Unmatched settlement of Auth-Z (no preceding authorization)",
        ),
        LedgerEvent(
            event_id="E7",
            booked_day=5,
            event_type=EventType.DEBIT,
            account_id="ACC-001",
            currency="AED",
            amount="620.00",
            value_date=2,
            description="Backdated debit (value_date Day 2)",
        ),
        LedgerEvent(
            event_id="E8",
            booked_day=5,
            event_type=EventType.AUTHORIZATION,
            account_id="ACC-001",
            currency="AED",
            amount="90.00",
            value_date=5,
            auth_id="Auth-B",
            description="Card authorization hold Auth-B (never settled in window)",
        ),
        LedgerEvent(
            event_id="E9",
            booked_day=6,
            event_type=EventType.REVERSAL,
            account_id="ACC-001",
            value_date=2,
            target_event_id="E7",
            description="Reversal of E7 (value_date Day 2)",
        ),
        LedgerEvent(
            event_id="E10",
            booked_day=5,
            event_type=EventType.CREDIT,
            account_id="ACC-002",
            currency="BHD",
            amount="10.000",
            value_date=5,
            instalments=3,
            description="BHD 10.000 credit posted as three equal instalments",
        ),
    )


def run_replay() -> tuple[Ledger, list[DayReport]]:
    """Build a fresh ledger and replay the default 6-day event stream."""
    ledger = Ledger(default_accounts())
    reports = ledger.replay(default_event_stream(), end_day=WINDOW_END_DAY)
    return ledger, reports


def format_replay_report(ledger: Ledger, reports: list[DayReport]) -> str:
    """Format human-readable per-day replay output."""
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("ACCOUNT LEDGER CORE — 6-DAY EVENT STREAM REPLAY (DAYS 1-6)")
    lines.append("=" * 78)

    for report in reports:
        lines.append("")
        lines.append(f"--- DAY {report.day} (End of Day {report.day}) " + "-" * 50)
        for account_id, snap in report.accounts.items():
            ccy = snap.currency
            lines.append(
                f"  [{account_id} ({ccy})] "
                f"Closing Ledger: {format_minor(ccy, snap.closing_ledger_balance_minor)} | "
                f"Active Holds: {format_minor(ccy, snap.active_holds_minor)} | "
                f"Available: {format_minor(ccy, snap.available_balance_minor)}"
            )

            # Show value-date history table when backdated postings or fees alter prior days
            if report.day > 1 and any(
                snap.pre_fee_value_date_balances[d] != snap.value_date_balances[d]
                or (
                    report.day >= 5
                    and any(
                        e.account_id == account_id
                        and e.recorded_day == report.day
                        and e.value_date < report.day
                        for e in ledger.entries
                    )
                )
                for d in range(1, report.day + 1)
            ):
                lines.append("    Value-dated closing balances (as of Day %d):" % report.day)
                for d in range(1, report.day + 1):
                    pre = format_minor(ccy, snap.pre_fee_value_date_balances[d])
                    post = format_minor(ccy, snap.value_date_balances[d])
                    if pre != post:
                        label = "pre-fee" if snap.fees_assessed else "pre-EOD"
                        lines.append(f"      Day {d}: {label} {pre} -> post-EOD {post}")
                    else:
                        lines.append(f"      Day {d}: {post}")

            if snap.fees_assessed:
                lines.append("    Fee assessments:")
                for fee in snap.fees_assessed:
                    lines.append(
                        f"      - {fee.entry_id}: {format_minor(ccy, fee.amount_minor)} "
                        f"(value_date=Day {fee.value_date}) — {fee.note}"
                    )
            else:
                lines.append("    Fee assessments: none")

            if snap.authorizations:
                lines.append("    Authorization states:")
                for auth_id, auth in snap.authorizations.items():
                    settled_str = (
                        format_minor(ccy, auth.settled_minor)
                        if auth.settled_minor is not None
                        else "-"
                    )
                    lines.append(
                        f"      - {auth_id}: {auth.status.value} "
                        f"(auth={format_minor(ccy, auth.authorized_minor)}, "
                        f"settled={settled_str}, "
                        f"hold={format_minor(ccy, auth.active_hold_minor)}) — {auth.note}"
                    )
            else:
                lines.append("    Authorization states: none")

            if snap.interest_accruals:
                lines.append("    Daily interest accruals (0.04%/day, cumulative carry-forward):")
                total_accrued = 0
                for accr in snap.interest_accruals:
                    total_accrued += accr.rounded_accrual_minor
                    lines.append(
                        f"      Day {accr.day}: bal={format_minor(ccy, accr.closing_balance_minor):>12} | "
                        f"exact={accr.exact_accrual:.6f} | "
                        f"cum={accr.cumulative_exact:.6f} | "
                        f"rounded={format_minor(ccy, accr.rounded_accrual_minor)}"
                    )
                cap = snap.capitalized_interest_entry
                cap_str = format_minor(ccy, cap.amount_minor) if cap else format_minor(ccy, 0)
                lines.append(
                    f"      Sum of rounded daily accruals: {format_minor(ccy, total_accrued)} "
                    f"== Capitalized credit: {cap_str}"
                )

        if report.errors:
            lines.append("  Errors / Warnings:")
            for err in report.errors:
                lines.append(
                    f"    - [{err.severity.value}] {err.code} ({err.source_event_id}, "
                    f"{err.account_id}): {err.message}"
                )
        else:
            lines.append("  Errors / Warnings: none")

    lines.append("")
    lines.append("=" * 78)
    lines.append(
        f"LEDGER AUDIT SUMMARY: {len(ledger.entries)} immutable entries | "
        f"{len(ledger.auth_log)} auth transitions | {len(ledger.errors)} errors/warnings"
    )
    lines.append("=" * 78)
    return "\n".join(lines)


def main() -> None:
    ledger, reports = run_replay()
    print(format_replay_report(ledger, reports))


if __name__ == "__main__":
    main()
