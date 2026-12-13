import unittest
from datetime import datetime, timezone

import payments
from orders import Order


def late_order():
    return Order("ORD-1", "alice@example.com", 3_000, "EUR", promised_by=datetime(2026, 11, 10, tzinfo=timezone.utc))


class RefundTest(unittest.TestCase):
    def setUp(self):
        payments.ledger.clear()

    def test_the_same_idempotency_key_twice_moves_the_money_once(self):
        order = late_order()
        first = payments.refund(order, 3_000, "late", idempotency_key="e1:ORD-1")
        second = payments.refund(order, 3_000, "late", idempotency_key="e1:ORD-1")
        self.assertEqual(len(payments.ledger), 1)
        self.assertEqual(len(order.refunds), 1)
        self.assertIs(second, first)

    def test_different_keys_are_separate_refunds(self):
        order = late_order()
        payments.refund(order, 1_000, "late", idempotency_key="e1:ORD-1")
        payments.refund(order, 1_000, "goodwill", idempotency_key="e2:ORD-1")
        self.assertEqual(len(payments.ledger), 2)


if __name__ == "__main__":
    unittest.main()
