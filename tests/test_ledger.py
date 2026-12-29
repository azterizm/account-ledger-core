"""Core unit and 6-day replay tests for the account ledger engine."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal
import unittest

from ledger import (
    AccountSpec,
    AuthStatus,
    EntryType,
    EventType,
    Ledger,
    LedgerEvent,
    Money,
    Severity,
    format_minor,
)
from ledger.replay import format_replay_report, run_replay


class TestMoneyAndPrecision(unittest.TestCase):
    def test_currency_scales_and_formatting(self) -> None:
        aed = Money.from_decimal("AED", "1200.00")
        bhd = Money.from_decimal("BHD", "10.000")
        self.assertEqual(aed.minor_units, 120_000)
        self.assertEqual(bhd.minor_units, 10_000)
        self.assertEqual(aed.format(), "AED 1,200.00")
        self.assertEqual(bhd.format(), "BHD 10.000")
        self.assertEqual(format_minor("AED", -37_000), "AED -370.00")

    def test_rejects_binary_float_and_excess_precision(self) -> None:
        with self.assertRaises(TypeError):
            Money.from_decimal("AED", 10.50)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Money.from_decimal("AED", "10.001")
        with self.assertRaises(ValueError):
            Money.from_decimal("BHD", "10.0001")

    def test_split_equal_conserves_minor_units(self) -> None:
        bhd_parts = Money.from_decimal("BHD", "10.000").split_equal(3)
        self.assertEqual([p.minor_units for p in bhd_parts], [3_334, 3_333, 3_333])
        self.assertEqual(sum(p.minor_units for p in bhd_parts), 10_000)

        aed_parts = Money.from_decimal("AED", "10.00").split_equal(6)
        self.assertEqual([p.minor_units for p in aed_parts], [167, 167, 167, 167, 166, 166])
        self.assertEqual(sum(p.minor_units for p in aed_parts), 1_000)


class TestSixDayReplay(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger, self.reports = run_replay()
        self.by_day = {r.day: r for r in self.reports}

    def test_day_1_to_day_4_progression_and_auth_a_settlement(self) -> None:
        # Day 1: +1200.00 - 950.00 = 250.00
        d1 = self.by_day[1].accounts["ACC-001"]
        self.assertEqual(d1.closing_ledger_balance_minor, 25_000)
        self.assertEqual(d1.available_balance_minor, 25_000)

        # Day 2: Auth-A 200.00 reduces available balance (50.00) but not ledger balance (250.00)
        d2 = self.by_day[2].accounts["ACC-001"]
        self.assertEqual(d2.closing_ledger_balance_minor, 25_000)
        self.assertEqual(d2.active_holds_minor, 20_000)
        self.assertEqual(d2.available_balance_minor, 5_000)
        self.assertEqual(d2.authorizations["Auth-A"].status, AuthStatus.ACTIVE)

        # Day 3: +400.00 -> ledger 650.00, available 450.00
        d3 = self.by_day[3].accounts["ACC-001"]
        self.assertEqual(d3.closing_ledger_balance_minor, 65_000)
        self.assertEqual(d3.available_balance_minor, 45_000)

        # Day 4: AC-3 Auth-A settles 185.00 (releasing 15.00 hold); E6 Auth-Z force-posts 180.00
        d4 = self.by_day[4].accounts["ACC-001"]
        self.assertEqual(d4.closing_ledger_balance_minor, 28_500)
        self.assertEqual(d4.active_holds_minor, 0)
        self.assertEqual(d4.available_balance_minor, 28_500)
        self.assertEqual(d4.authorizations["Auth-A"].status, AuthStatus.SETTLED)
        self.assertEqual(d4.authorizations["Auth-A"].settled_minor, 18_500)
        self.assertEqual(d4.authorizations["Auth-Z"].status, AuthStatus.UNMATCHED_SETTLED)
        self.assertEqual(d4.authorizations["Auth-Z"].settled_minor, 18_000)
        self.assertEqual([e.code for e in self.by_day[4].errors], ["UNMATCHED_SETTLEMENT"])

    def test_ac1_day2_balance_at_day5_pre_fee_is_minus_370(self) -> None:
        d5 = self.by_day[5].accounts["ACC-001"]
        self.assertEqual(d5.pre_fee_value_date_balances[2], -37_000)

    def test_ac2_refuted_e7_triggers_three_overdraft_fees_days_2_4_5(self) -> None:
        d5 = self.by_day[5].accounts["ACC-001"]
        self.assertEqual([f.value_date for f in d5.fees_assessed], [2, 4, 5])
        self.assertEqual([f.amount_minor for f in d5.fees_assessed], [-2_500, -2_500, -2_500])
        # Day 3 recovers to +5.00 after Day 2's fee and avoids a Day 3 fee
        self.assertEqual(d5.value_date_balances[2], -39_500)
        self.assertEqual(d5.value_date_balances[3], 500)
        self.assertEqual(d5.value_date_balances[4], -38_500)
        self.assertEqual(d5.value_date_balances[5], -41_000)
        self.assertEqual(d5.closing_ledger_balance_minor, -41_000)

    def test_ac5_auth_b_declined_on_day5_due_to_negative_available_balance(self) -> None:
        d5 = self.by_day[5].accounts["ACC-001"]
        self.assertEqual(d5.authorizations["Auth-B"].status, AuthStatus.DECLINED)
        self.assertEqual(d5.authorizations["Auth-B"].active_hold_minor, 0)
        self.assertEqual([e.code for e in self.by_day[5].errors], ["AUTHORIZATION_DECLINED"])

    def test_ac6_refuted_e9_reverses_principal_only_and_preserves_history(self) -> None:
        # Historical as-of-Day-5 view remains completely intact after Day 6 E9
        self.assertEqual(self.ledger.closing_ledger_balance("ACC-001", 5, as_of_day=5), -41_000)
        self.assertEqual(len(self.by_day[5].accounts["ACC-001"].fees_assessed), 3)

        # Day 6 pre-interest balance is 210.00 (285.00 pre-E7 minus 75.00 standing fees)
        d6 = self.by_day[6].accounts["ACC-001"]
        self.assertEqual(d6.pre_fee_value_date_balances[1], 25_000)
        self.assertEqual(d6.pre_fee_value_date_balances[2], 22_500)
        self.assertEqual(d6.pre_fee_value_date_balances[3], 62_500)
        self.assertEqual(d6.pre_fee_value_date_balances[4], 23_500)
        self.assertEqual(d6.pre_fee_value_date_balances[5], 21_000)
        self.assertEqual(d6.pre_fee_value_date_balances[6], 21_000)
        self.assertEqual(len(d6.fees_assessed), 0)

    def test_ac7_refuted_e10_splits_bhd_into_exact_instalments_with_late_warning(self) -> None:
        # As of Day 5 (before E10 arrives in stream order), ACC-002 is still 0.000
        self.assertEqual(self.by_day[5].accounts["ACC-002"].closing_ledger_balance_minor, 0)

        e10_entries = [e for e in self.ledger.entries if e.source_event_id == "E10"]
        self.assertEqual([e.entry_id for e in e10_entries], ["E10-1", "E10-2", "E10-3"])
        self.assertEqual([e.amount_minor for e in e10_entries], [3_334, 3_333, 3_333])
        self.assertEqual(sum(e.amount_minor for e in e10_entries), 10_000)
        self.assertTrue(all(e.value_date == 5 and e.recorded_day == 6 for e in e10_entries))

        d6_warnings = [e for e in self.by_day[6].errors if e.code == "OUT_OF_ORDER_BOOKING_DATE"]
        self.assertEqual(len(d6_warnings), 1)
        self.assertEqual(d6_warnings[0].severity, Severity.WARNING)

    def test_ac8_refuted_daily_interest_accruals_reconcile_exactly_to_capitalized_credit(
        self,
    ) -> None:
        d6_aed = self.by_day[6].accounts["ACC-001"]
        self.assertEqual(
            [a.rounded_accrual_minor for a in d6_aed.interest_accruals],
            [10, 9, 25, 9, 9, 8],
        )
        self.assertIsNotNone(d6_aed.capitalized_interest_entry)
        assert d6_aed.capitalized_interest_entry is not None
        self.assertEqual(d6_aed.capitalized_interest_entry.amount_minor, 70)
        self.assertEqual(
            sum(a.rounded_accrual_minor for a in d6_aed.interest_accruals),
            d6_aed.capitalized_interest_entry.amount_minor,
        )
        # Final closing balance: 210.00 + 0.70 = 210.70
        self.assertEqual(d6_aed.closing_ledger_balance_minor, 21_070)

        d6_bhd = self.by_day[6].accounts["ACC-002"]
        self.assertEqual(
            [a.rounded_accrual_minor for a in d6_bhd.interest_accruals],
            [0, 0, 0, 0, 4, 4],
        )
        self.assertIsNotNone(d6_bhd.capitalized_interest_entry)
        assert d6_bhd.capitalized_interest_entry is not None
        self.assertEqual(d6_bhd.capitalized_interest_entry.amount_minor, 8)
        self.assertEqual(d6_bhd.closing_ledger_balance_minor, 10_008)

    def test_replay_report_formats_cleanly(self) -> None:
        text = format_replay_report(self.ledger, self.reports)
        self.assertIn("AED -370.00", text)
        self.assertIn("AED 210.70", text)
        self.assertIn("BHD 10.008", text)
        self.assertIn("UNMATCHED_SETTLEMENT", text)
        self.assertIn("AUTHORIZATION_DECLINED", text)
        self.assertIn("OUT_OF_ORDER_BOOKING_DATE", text)


class TestInvariantsAndEdgeCases(unittest.TestCase):
    def test_append_only_records_are_immutable_and_monotonic(self) -> None:
        ledger, _ = run_replay()
        entries = ledger.entries
        self.assertEqual(len(entries), 15)
        with self.assertRaises(FrozenInstanceError):
            entries[0].amount_minor = 0  # type: ignore[misc]
        seqs = [e.sequence_no for e in entries]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(seqs), len(set(seqs)))

    def test_approved_auth_hold_reduces_available_not_ledger(self) -> None:
        ledger = Ledger([AccountSpec("A1", "AED")])
        ledger.replay(
            [
                LedgerEvent("C1", 1, EventType.CREDIT, "A1", 1, "AED", "100.00"),
                LedgerEvent("H1", 1, EventType.AUTHORIZATION, "A1", 1, "AED", "100.00", auth_id="AUTH-1"),
            ],
            end_day=1,
        )
        # Exact zero available balance after hold is permitted (>= 0)
        self.assertEqual(ledger.closing_ledger_balance("A1", 1), 10_000)
        self.assertEqual(ledger.available_balance("A1", 1), 0)
        self.assertEqual(ledger.authorization_states("A1")["AUTH-1"].status, AuthStatus.ACTIVE)

    def test_explicit_fee_reversal_is_supported_append_only(self) -> None:
        ledger = Ledger([AccountSpec("A1", "AED")])
        ledger.replay(
            [
                LedgerEvent("D1", 1, EventType.DEBIT, "A1", 1, "AED", "50.00"),
                LedgerEvent("C1", 2, EventType.CREDIT, "A1", 2, "AED", "100.00"),
                LedgerEvent("W1", 2, EventType.REVERSAL, "A1", 1, target_event_id="FEE-A1-D1"),
            ],
            end_day=2,
        )
        # Original fee remains in entries; reversal credits +25.00 back on value_date=Day 1
        fee_entries = [e for e in ledger.entries if e.entry_type == EntryType.OVERDRAFT_FEE]
        rev_entries = [e for e in ledger.entries if e.entry_type == EntryType.REVERSAL]
        self.assertEqual(len(fee_entries), 1)
        self.assertEqual(len(rev_entries), 1)
        self.assertEqual(rev_entries[0].amount_minor, 2_500)
        self.assertEqual(ledger.closing_ledger_balance("A1", 2), 5_000)

    def test_fee_induced_cascading_overdraft(self) -> None:
        ledger = Ledger([AccountSpec("A1", "AED")])
        reports = ledger.replay(
            [
                LedgerEvent("D1", 1, EventType.DEBIT, "A1", 1, "AED", "1.00"),
                # Day 2 credit brings principal to +19.00, but Day 1's -25.00 fee pushes Day 2 to -6.00
                LedgerEvent("C2", 2, EventType.CREDIT, "A1", 2, "AED", "20.00"),
            ],
            end_day=2,
        )
        self.assertEqual([f.value_date for f in reports[0].accounts["A1"].fees_assessed], [1])
        self.assertEqual([f.value_date for f in reports[1].accounts["A1"].fees_assessed], [2])
        self.assertEqual(reports[1].accounts["A1"].closing_ledger_balance_minor, -3_100)

    def test_negative_balance_days_accrue_zero_interest(self) -> None:
        ledger = Ledger([AccountSpec("A1", "AED")], overdraft_fees_minor={})
        reports = ledger.replay(
            [
                LedgerEvent("D1", 1, EventType.DEBIT, "A1", 1, "AED", "500.00"),
                LedgerEvent("C6", 6, EventType.CREDIT, "A1", 6, "AED", "1500.00"),
            ],
            end_day=6,
        )
        d6 = reports[5].accounts["A1"]
        self.assertEqual([a.rounded_accrual_minor for a in d6.interest_accruals], [0, 0, 0, 0, 0, 40])
        assert d6.capitalized_interest_entry is not None
        self.assertEqual(d6.capitalized_interest_entry.amount_minor, 40)

    def test_validation_guards_and_unconfigured_bhd_overdraft_fee(self) -> None:
        ledger = Ledger([AccountSpec("B1", "BHD")])
        ledger.replay(
            [
                LedgerEvent("E1", 1, EventType.DEBIT, "B1", 1, "BHD", "1.000"),
                LedgerEvent("E1", 1, EventType.CREDIT, "B1", 1, "BHD", "5.000"),  # duplicate id
                LedgerEvent("E2", 1, EventType.CREDIT, "B1", 1, "AED", "5.00"),  # currency mismatch
                LedgerEvent("E3", 1, EventType.CREDIT, "B1", 1, "BHD", "-1.000"),  # negative amount
                LedgerEvent("E4", 1, EventType.REVERSAL, "B1", 1, target_event_id="E1"),
                LedgerEvent("E5", 1, EventType.REVERSAL, "B1", 1, target_event_id="E1"),  # double rev
            ],
            end_day=1,
        )
        codes = [e.code for e in ledger.errors]
        self.assertIn("DUPLICATE_EVENT_ID", codes)
        self.assertIn("CURRENCY_MISMATCH", codes)
        self.assertIn("INVALID_AMOUNT", codes)
        self.assertIn("ALREADY_REVERSED", codes)

        # Unconfigured BHD overdraft fee logs explicit error rather than fabricating an FX rate
        ledger_bhd = Ledger([AccountSpec("B2", "BHD")])
        ledger_bhd.replay([LedgerEvent("D1", 1, EventType.DEBIT, "B2", 1, "BHD", "1.000")], end_day=1)
        self.assertEqual([e.code for e in ledger_bhd.errors], ["UNCONFIGURED_OVERDRAFT_FEE"])

    def test_over_authorization_settlement_force_posts_with_warning(self) -> None:
        ledger = Ledger([AccountSpec("A1", "AED")])
        ledger.replay(
            [
                LedgerEvent("C1", 1, EventType.CREDIT, "A1", 1, "AED", "300.00"),
                LedgerEvent("H1", 1, EventType.AUTHORIZATION, "A1", 1, "AED", "100.00", auth_id="A-1"),
                LedgerEvent("S1", 2, EventType.SETTLEMENT, "A1", 2, "AED", "120.00", auth_id="A-1"),
            ],
            end_day=2,
        )
        self.assertEqual(ledger.closing_ledger_balance("A1", 2), 18_000)
        self.assertEqual(ledger.active_holds_minor("A1"), 0)
        self.assertEqual([e.code for e in ledger.errors], ["OVER_AUTH_SETTLEMENT"])
        self.assertEqual(ledger.errors[0].severity, Severity.WARNING)


if __name__ == "__main__":
    unittest.main()
