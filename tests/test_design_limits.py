"""Intentional failing test probing a real architectural limit of this ledger design.

Run core passing suite only:
    python3 -m unittest tests/test_ledger.py -v

Run full suite including this design-limit probe:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest

from ledger import AccountSpec, EventType, Ledger, LedgerEvent


class TestDesignLimits(unittest.TestCase):
    def test_intraday_auth_blind_to_pending_retroactive_overdraft_fee(self) -> None:
        """FAILING TEST AGAINST OUR OWN DESIGN — EOD Fee vs Intraday Authorization Race.

        What this test sets up:
            - Day 1: ACC-001 receives +AED 100.00 (value_date Day 1).
            - Day 3: ACC-001 receives +AED 100.00 (value_date Day 3). Balance = AED 200.00.
            - Day 4 (intraday, event 1): Backdated debit of AED 120.00 (value_date Day 2).
              * Day 2's value-dated balance immediately drops to AED -20.00, which is
                now guaranteed to incur an AED 25.00 overdraft fee for Day 2.
              * True post-fee economic available balance on Day 4 is:
                100.00 - 120.00 + 100.00 - 25.00 = AED 55.00.
              * However, because our engine defers overdraft fee assessment until End of Day,
                intraday available balance still reads AED 80.00!
            - Day 4 (intraday, event 2): Authorization Auth-Race requests a hold of AED 70.00.
              * Our engine checks 80.00 - 70.00 = +10.00 >= 0 and APPROVES Auth-Race!
            - Day 4 (EOD): Overdraft reassessment books FEE-ACC-001-D2 (-AED 25.00, value_date Day 2).
              * Day 4 closing ledger balance becomes AED 55.00 while Auth-Race holds AED 70.00.
              * Post-EOD available balance drops to AED -15.00 with NO new debit after Auth-Race!

        What this failure reveals about our design:
            1. Deferring retroactive overdraft fee assessment to End of Day creates an
               intraday "shadow liability" window: once a backdated debit makes an already-closed
               day (Day 2) negative, that Day 2 fee is economically accrued, yet invisible to
               real-time available-balance checks until Day 4 EOD.
            2. A naive fix — assessing retroactive fees eagerly inside `apply_event` — creates
               the opposite problem: if a same-day backdated reversal arrives later on Day 4
               before EOD, eager booking would have already emitted an immutable overdraft fee
               for a transient intraday state.
            3. A production core-banking fix introduces a third balance component:
               `available = ledger - active_holds - pending_retroactive_fees`, reserving the
               projected EOD fee against real-time authorizations without mutating or prematurely
               committing a fee entry to the append-only ledger.
            4. We deliberately keep this test failing (rather than hiding it behind
               @expectedFailure) so the architectural boundary remains executable and visible.
        """
        ledger = Ledger([AccountSpec(account_id="ACC-001", currency="AED")])
        reports = ledger.replay(
            [
                LedgerEvent("C1", 1, EventType.CREDIT, "ACC-001", 1, "AED", "100.00"),
                LedgerEvent("C3", 3, EventType.CREDIT, "ACC-001", 3, "AED", "100.00"),
                LedgerEvent("D4_BACK", 4, EventType.DEBIT, "ACC-001", 2, "AED", "120.00"),
                LedgerEvent(
                    "H4_RACE",
                    4,
                    EventType.AUTHORIZATION,
                    "ACC-001",
                    4,
                    "AED",
                    "70.00",
                    auth_id="Auth-Race",
                ),
            ],
            end_day=4,
        )

        day4 = reports[3].accounts["ACC-001"]

        # Expected invariant: no customer debit occurred after H4_RACE was evaluated on Day 4,
        # so an approved hold should never leave Day 4's closing available balance negative.
        # ACTUAL under our EOD-fee design: available_balance_minor == -1500 (AED -15.00) -> FAILS!
        self.assertGreaterEqual(
            day4.available_balance_minor,
            0,
            msg=(
                "Design limit exposed: Auth-Race (AED 70.00) was approved intraday against "
                "pre-fee available balance AED 80.00, then EOD Day-2 overdraft fee (-AED 25.00) "
                f"drove Day 4 available balance to {day4.available_balance_minor} minor units "
                "(AED -15.00)."
            ),
        )


if __name__ == "__main__":
    unittest.main()
