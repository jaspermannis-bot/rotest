from types import SimpleNamespace as NS

import pytest

from rotest.economy import (
    DAY, EconomyError, FeeConfig, blacklist_expired, blacklist_expiry, can_give_blacklist, can_join,
    can_review_requests, check_charge, completion_refund, counted_bugs, is_locked, lock_time,
    longest_streak, rank, reduce_blacklist, wallet_balance, withdraw,
)
from rotest.economy import tester_payout as payout  # alias so pytest does not collect it
from rotest.ui import FormState, checkout_totals, parse_form
from rotest.util import UserFacingError

STAFF = 1577302122721185943


def member(*roles, admin=False):
    return NS(roles=[NS(id=i, position=p) for i, p in roles], guild_permissions=NS(administrator=admin))


def test_fees_10_and_20_percent_from_tester_earnings():
    assert payout(500, True) == payout(500, True, FeeConfig())
    a, n = payout(500, True), payout(500, False)
    assert (a.fee, a.net, a.pct) == (50, 450, 10)
    assert (n.fee, n.net, n.pct) == (100, 400, 20)
    assert payout(105, False).fee == 21 and payout(0, True).net == 0
    with pytest.raises(EconomyError):
        payout(-1, True)
    assert FeeConfig().dev_hosting_fee == 0


def test_wallet_balance_carry_over_and_no_withdrawal():
    rows = [{"kind": "deposit", "amount": 3000}, {"kind": "charge", "amount": 2500}, {"kind": "refund", "amount": 500}]
    assert wallet_balance(rows) == 1000
    check_charge(1000, 1000)
    with pytest.raises(EconomyError, match="deposit 1 more"):
        check_charge(1000, 1001)
    with pytest.raises(EconomyError, match="Withdrawals are not allowed"):
        withdraw(1, 100)
    assert completion_refund(10, 100, 7) == 300
    assert completion_refund(10, 100, 12) == 0


def test_blacklist_rules():
    exp = blacklist_expiry(1_000, 30)
    assert exp == 1_000 + 30 * DAY
    assert reduce_blacklist(exp, 2) == exp - 2 * DAY
    assert not blacklist_expired(exp, exp - 1) and blacklist_expired(exp, exp)
    assert can_join("volunteer", True) and not can_join("paid", True) and not can_join("private", True)
    assert can_join("paid", False)


def test_volunteer_bug_cap_and_24h_lock():
    assert counted_bugs(0, 2) == (2, 2)
    assert counted_bugs(2, 5) == (3, 1)
    assert counted_bugs(3, 1) == (3, 0)
    lock = lock_time(1_000)
    assert lock == 1_000 + 24 * 3600
    assert not is_locked(lock, lock - 1) and is_locked(lock, lock) and not is_locked(None, 10**12)


def test_leaderboard_ordering_and_streak():
    assert rank({1: 50, 2: 300, 3: 300, 4: 0}) == [(2, 300), (3, 300), (1, 50)]
    ts = ["2026-11-01T10:00:00+00:00", "2026-11-02T10:00:00+00:00", "2026-11-03T10:00:00+00:00",
          "2026-11-03T12:00:00+00:00", "2026-11-10T10:00:00+00:00"]
    assert longest_streak(ts) == 3
    assert longest_streak([]) == 0


def test_staff_accept_decline_permission():
    assert can_review_requests(member((STAFF, 5)), [STAFF])
    assert can_review_requests(member(admin=True), [STAFF])
    assert not can_review_requests(member((999, 50)), [STAFF])
    assert not can_review_requests(None, [STAFF])


def test_blacklist_giver_must_be_above_staff():
    assert can_give_blacklist(member((1, 11)), staff_role_position=10)
    assert not can_give_blacklist(member((STAFF, 10)), staff_role_position=10)
    assert not can_give_blacklist(member((2, 3)), staff_role_position=10)
    assert can_give_blacklist(member(admin=True), staff_role_position=None)
    assert not can_give_blacklist(member((1, 99)), staff_role_position=None)


def test_checkout_and_form_parsing():
    test = {"tester_subtotal": 1000, "total_payment": 1200, "charged": 0}
    co = checkout_totals(test, balance=300)
    assert (co.reward, co.fees, co.total, co.deposit) == (1000, 200, 1200, 900)
    assert checkout_totals({**test, "charged": 1200}, 0).deposit == 0
    st = parse_form(FormState(user_id=1), looking_for="bugs", reward_amount="150", reward_cap="",
                    reward_requirements="find 1 bug", tester_limit="10")
    assert (st.reward_amount, st.tester_limit) == (150, 10)
    with pytest.raises(UserFacingError):
        parse_form(FormState(user_id=1), looking_for="x", reward_amount="a", reward_cap="",
                   reward_requirements="y", tester_limit="1")
