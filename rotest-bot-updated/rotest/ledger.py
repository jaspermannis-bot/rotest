"""Pending / paid Robux ledger with overpay and duplicate guards."""

from __future__ import annotations

from dataclasses import dataclass, replace


class LedgerError(ValueError):
    """Invalid reward creation or payment."""


@dataclass(frozen=True)
class Reward:
    reward_id: str
    test_id: str
    user_id: int
    amount: int
    pending: int
    paid: int

    @property
    def remaining_pending(self) -> int:
        return self.pending


@dataclass(frozen=True)
class PaymentApplication:
    reward: Reward
    amount_paid: int
    remaining_pending: int
    reward_paid_total: int


def create_reward(
    *,
    reward_id: str,
    test_id: str,
    user_id: int,
    amount: int,
    already_exists: bool = False,
) -> Reward:
    if already_exists:
        raise LedgerError("A reward already exists for this user and test")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise LedgerError("Reward amount must be a positive integer")
    if not reward_id or not test_id:
        raise LedgerError("Reward and test IDs are required")
    return Reward(
        reward_id=reward_id,
        test_id=test_id,
        user_id=int(user_id),
        amount=amount,
        pending=amount,
        paid=0,
    )


def apply_payment(reward: Reward, amount: int | None = None) -> PaymentApplication:
    """Pay a pending reward in full, at once (``amount`` defaults to the pending balance).

    Partial payouts are not supported: testers are paid in full from the dev's advance.
    Rejects non-positive amounts, overpayment, fully paid rewards, and partial amounts.
    """
    if amount is None:
        amount = reward.pending
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise LedgerError("Payment amount must be a positive integer")
    if reward.pending <= 0:
        raise LedgerError("No pending balance remains for this reward")
    if amount > reward.pending:
        raise LedgerError(
            f"Amount exceeds pending balance ({reward.pending} Robux pending)"
        )
    if amount != reward.pending:
        raise LedgerError(
            "Partial payments are not allowed; pay the full pending amount"
        )
    updated = replace(reward, pending=reward.pending - amount, paid=reward.paid + amount)
    return PaymentApplication(
        reward=updated,
        amount_paid=amount,
        remaining_pending=updated.pending,
        reward_paid_total=updated.paid,
    )


def totals_from_rewards(rewards: list[Reward]) -> dict[str, int]:
    """Source-of-truth totals from reward rows, never guessed counters."""
    pending = sum(r.pending for r in rewards)
    paid = sum(r.paid for r in rewards)
    return {
        "pending": pending,
        "paid": paid,
        "earned": pending + paid,
    }
