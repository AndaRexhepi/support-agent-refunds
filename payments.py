"""The payment provider's refund call.

Every call sends money back to the customer's card at once and can't be undone, so it is the
one place the company loses money without a person looking. Finance reconciles `ledger`
every night.

Like the real provider, a call that repeats an earlier call's `idempotency_key` moves no money
and returns the earlier entry, so a caller whose first answer was lost can safely ask again.
"""

ledger = []


def refund(order, amount_cents, reason, idempotency_key=None):
    if amount_cents <= 0:
        raise ValueError("A refund must be for a positive amount")
    if idempotency_key is not None:
        for earlier in ledger:
            if earlier.get("idempotency_key") == idempotency_key:
                return earlier
    entry = {
        "order_id": order.id,
        "amount_cents": amount_cents,
        "currency": order.currency,
        "reason": reason,
        "idempotency_key": idempotency_key,
    }
    ledger.append(entry)
    order.refunds.append(entry)
    return entry
