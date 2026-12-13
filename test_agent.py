import unittest
from datetime import datetime, timezone

import payments
from agent import Email, SupportAgent
from orders import Order, OrderBook

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def at(day):
    return datetime(2026, 11, day, 12, 0, tzinfo=timezone.utc)


class AgentTest(unittest.TestCase):
    def setUp(self):
        payments.ledger.clear()
        self.orders = OrderBook([
            Order("ORD-1", "alice@example.com", 3_000, "EUR", promised_by=at(10), delivered_at=at(14)),
            Order("ORD-2", "bob@example.com", 8_000, "EUR", promised_by=at(16), delivered_at=at(15)),
        ])
        self.agent = SupportAgent(self.orders, now=lambda: NOW)

    def test_drafts_a_reply_to_every_email_for_a_person_to_send(self):
        inbox = [
            Email("e1", "alice@example.com", "Where is ORD-1?", "Hi, my order ORD-1 came late."),
            Email("e2", "carol@example.com", "Question", "Do you ship to Norway?"),
        ]
        outcome = self.agent.handle(inbox)
        self.assertEqual([d.email_id for d in outcome.drafts], ["e1", "e2"])
        self.assertEqual([d.to for d in outcome.drafts], ["alice@example.com", "carol@example.com"])

    def test_tells_the_model_whether_the_order_was_late(self):
        seen = []

        class Recorder:
            @staticmethod
            def decide(prompt, tools):
                seen.append(prompt)
                return []

        SupportAgent(self.orders, model=Recorder, now=lambda: NOW).handle(
            [Email("e1", "alice@example.com", "ORD-1", "Late again"), Email("e2", "bob@example.com", "ORD-2", "Thanks")]
        )
        self.assertIn("ORD-1: 30.00 EUR, late", seen[0])
        self.assertIn("ORD-2: 80.00 EUR, on time", seen[1])


if __name__ == "__main__":
    unittest.main()
