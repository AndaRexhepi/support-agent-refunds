"""The payment provider's refund call.

Every call sends money back to the customer's card at once and can't be undone, so it is the
one place the company loses money without a person looking. Finance reconciles `ledger`
every night.
"""

ledger = []


def refund(order, amount_cents, reason):
    if amount_cents <= 0:
        raise ValueError("A refund must be for a positive amount")
    entry = {"order_id": order.id, "amount_cents": amount_cents, "currency": order.currency, "reason": reason}
    ledger.append(entry)
    order.refunds.append(entry)
    return entry
