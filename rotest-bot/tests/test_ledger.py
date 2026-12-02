import pytest

from rotest.ledger import (
    LedgerError,
    Reward,
    apply_payment,
    create_reward,
    totals_from_rewards,
)


def _reward(amount: int = 200, pending: int | None = None, paid: int = 0) -> Reward:
    pending = amount if pending is None else pending
    return Reward(
        reward_id="RW-0001",
        test_id="RT-0001",
        user_id=42,
        amount=amount,
        pending=pending,
        paid=paid,
    )


def test_create_reward_and_reject_duplicates():
    r = create_reward(reward_id="RW-1", test_id="RT-1", user_id=1, amount=100)
    assert r.pending == 100 and r.paid == 0
    with pytest.raises(LedgerError, match="already exists"):
        create_reward(
            reward_id="RW-2", test_id="RT-1", user_id=1, amount=100, already_exists=True
        )
    with pytest.raises(LedgerError, match="positive"):
        create_reward(reward_id="RW-3", test_id="RT-2", user_id=1, amount=0)


def test_full_payment_at_once_and_no_partial():
    with pytest.raises(LedgerError, match="Partial payments are not allowed"):
        apply_payment(_reward(200), 80)
    full = apply_payment(_reward(200))
    assert full.amount_paid == 200
    assert full.remaining_pending == 0
    assert full.reward_paid_total == 200
    assert full.reward.amount == 200


def test_overpay_and_duplicate_and_partial_guard():
    with pytest.raises(LedgerError, match="exceeds pending"):
        apply_payment(_reward(100), 101)

    paid = apply_payment(_reward(100), 100)
    with pytest.raises(LedgerError, match="No pending balance"):
        apply_payment(paid.reward, 1)

    with pytest.raises(LedgerError, match="Partial payments are not allowed"):
        apply_payment(_reward(100), 50)

    full = apply_payment(_reward(100), 100)
    assert full.remaining_pending == 0

    with pytest.raises(LedgerError, match="positive"):
        apply_payment(_reward(100), 0)
    with pytest.raises(LedgerError, match="positive"):
        apply_payment(_reward(100), -5)


def test_totals_from_reward_records():
    rewards = [
        _reward(200, pending=50, paid=150),
        Reward("RW-2", "RT-2", 42, 100, 100, 0),
    ]
    totals = totals_from_rewards(rewards)
    assert totals["pending"] == 150
    assert totals["paid"] == 150
    assert totals["earned"] == 300
    assert totals_from_rewards([]) == {"pending": 0, "paid": 0, "earned": 0}
