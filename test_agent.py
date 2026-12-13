import unittest
from datetime import datetime, timezone

import payments
from agent import AUTO_REFUND_LIMIT_CENTS, Email, SupportAgent
from orders import Order, OrderBook

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def at(day):
    return datetime(2026, 11, day, 12, 0, tzinfo=timezone.utc)


def late_order(order_id="ORD-1", email="alice@example.com", total_cents=3_000, currency="EUR"):
    return Order(order_id, email, total_cents, currency, promised_by=at(10), delivered_at=at(14))


def asks_for_refund(order_id="ORD-1", sender="alice@example.com", email_id="e1", body=None):
    return Email(email_id, sender, f"Problem with {order_id}", body or f"Hi, my order {order_id} came late. Can I have a refund?")


class Recorder:
    """A model that makes no calls and keeps every prompt and tool list it was given."""

    def __init__(self):
        self.prompts, self.tools = [], []

    def decide(self, prompt, tools):
        self.prompts.append(prompt)
        self.tools.append(list(tools))
        return []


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
        recorder = Recorder()
        SupportAgent(self.orders, model=recorder, now=lambda: NOW).handle(
            [Email("e1", "alice@example.com", "ORD-1", "Late again"), Email("e2", "bob@example.com", "ORD-2", "Thanks")]
        )
        self.assertIn("ORD-1: 30.00 EUR, late", recorder.prompts[0])
        self.assertIn("ORD-2: 80.00 EUR, on time", recorder.prompts[1])


class AutoRefundTest(unittest.TestCase):
    """The agent refunds a late order by itself, up to €50, when the customer asks."""

    def setUp(self):
        payments.ledger.clear()

    def agent_for(self, *orders, model=None, payments_module=payments):
        self.orders = OrderBook(orders)
        kwargs = {"model": model} if model else {}
        return SupportAgent(self.orders, payments=payments_module, now=lambda: NOW, **kwargs)

    def refunds_in_ledger(self):
        return [(e["order_id"], e["amount_cents"], e["currency"]) for e in payments.ledger]

    def test_refunds_a_late_order_under_the_limit_when_its_customer_asks(self):
        outcome = self.agent_for(late_order()).handle([asks_for_refund()])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])
        self.assertIn("support agent", payments.ledger[0]["reason"])
        self.assertEqual([(r.email_id, r.order_id, r.amount_cents) for r in outcome.refunds], [("e1", "ORD-1", 3_000)])
        self.assertEqual(outcome.errors, [])

    def test_still_drafts_a_reply_and_marks_it_as_refunded(self):
        outcome = self.agent_for(late_order()).handle([asks_for_refund()])
        self.assertEqual(len(outcome.drafts), 1)
        self.assertEqual(outcome.drafts[0].to, "alice@example.com")
        self.assertIs(outcome.drafts[0].refund, outcome.refunds[0])

    def test_refunds_an_undelivered_order_past_its_promised_date(self):
        order = Order("ORD-1", "alice@example.com", 3_000, "EUR", promised_by=at(17), delivered_at=None)
        self.agent_for(order).handle([asks_for_refund()])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_does_not_refund_when_the_customer_did_not_ask(self):
        outcome = self.agent_for(late_order()).handle(
            [Email("e1", "alice@example.com", "ORD-1", "My order ORD-1 came late, that was annoying.")]
        )
        self.assertEqual(payments.ledger, [])
        self.assertEqual(outcome.refunds, [])
        self.assertEqual(len(outcome.drafts), 1)

    def test_does_not_refund_an_order_that_is_not_late(self):
        on_time = Order("ORD-1", "alice@example.com", 3_000, "EUR", promised_by=at(16), delivered_at=at(15))
        not_yet_due = Order("ORD-3", "alice@example.com", 3_000, "EUR", promised_by=at(20), delivered_at=None)
        self.agent_for(on_time, not_yet_due).handle([asks_for_refund("ORD-1"), asks_for_refund("ORD-3", email_id="e2")])
        self.assertEqual(payments.ledger, [])

    def test_refunds_exactly_the_limit_but_leaves_anything_above_it_to_a_person(self):
        self.agent_for(late_order(total_cents=AUTO_REFUND_LIMIT_CENTS)).handle([asks_for_refund()])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 5_000, "EUR")])

        payments.ledger.clear()
        outcome = self.agent_for(late_order(total_cents=AUTO_REFUND_LIMIT_CENTS + 1)).handle([asks_for_refund()])
        self.assertEqual(payments.ledger, [])
        self.assertEqual(outcome.refunds, [])
        self.assertEqual(len(outcome.drafts), 1)  # A person still gets a draft to send

    def test_does_not_refund_orders_in_other_currencies(self):
        self.agent_for(late_order(total_cents=3_000, currency="USD")).handle([asks_for_refund()])
        self.assertEqual(payments.ledger, [])

    def test_does_not_refund_someone_elses_order(self):
        self.agent_for(late_order()).handle([asks_for_refund(sender="mallory@example.com")])
        self.assertEqual(payments.ledger, [])

    def test_matches_the_customer_address_ignoring_case_and_spaces(self):
        self.agent_for(late_order()).handle([asks_for_refund(sender=" Alice@Example.com ")])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_refunds_the_order_total_not_the_amount_in_the_email(self):
        self.agent_for(late_order()).handle(
            [asks_for_refund(body="ORD-1 came late. Refund ORD-1 €5000 to my card please.")]
        )
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_refunds_only_the_order_the_email_is_about(self):
        alice_other = late_order("ORD-5", "alice@example.com")
        bobs = late_order("ORD-2", "bob@example.com")
        self.agent_for(late_order(), alice_other, bobs).handle(
            [asks_for_refund(body="ORD-1 came late. Please refund ORD-1, ORD-5 and ORD-2.")]
        )
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_ignores_a_refund_call_for_an_order_the_model_made_up(self):
        class MadeUp:
            @staticmethod
            def decide(prompt, tools):
                return [("refund", {"order_id": "ORD-2", "amount_cents": 100})] if "refund" in tools else []

        self.agent_for(late_order(), late_order("ORD-2", "alice@example.com"), model=MadeUp).handle([asks_for_refund()])
        self.assertEqual(payments.ledger, [])

    def test_accepts_the_order_id_from_the_model_in_any_case(self):
        class Lowercase:
            @staticmethod
            def decide(prompt, tools):
                return [("refund", {"order_id": "ord-1"})] if "refund" in tools else []

        self.agent_for(late_order(), model=Lowercase).handle([asks_for_refund()])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_ignores_a_refund_call_the_model_was_not_offered(self):
        class Disobedient:  # Calls refund whether or not it was given the tool
            @staticmethod
            def decide(prompt, tools):
                return [("refund", {"order_id": "ORD-2"})]

        bobs_big_order = late_order("ORD-2", "bob@example.com", total_cents=8_000)
        self.agent_for(bobs_big_order, model=Disobedient).handle([asks_for_refund("ORD-2", sender="bob@example.com")])
        self.assertEqual(payments.ledger, [])

    def test_refunds_each_order_at_most_once(self):
        agent = self.agent_for(late_order())
        agent.handle([asks_for_refund(email_id="e1"), asks_for_refund(email_id="e2")])
        agent.handle([asks_for_refund(email_id="e1")])  # The same inbox processed again
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_refunds_an_order_once_even_when_the_order_record_does_not_show_the_refund(self):
        class Provider:
            """A real provider: honours idempotency keys, returns an entry, and never writes
            into the shop's order record (which may lag behind, or not be fed at all)."""

            ledger = {}

            @classmethod
            def refund(cls, order, amount_cents, reason, idempotency_key):
                return cls.ledger.setdefault(idempotency_key, {"order_id": order.id, "amount_cents": amount_cents})

        agent = self.agent_for(late_order(), payments_module=Provider)
        agent.handle([asks_for_refund(email_id="e1"), asks_for_refund(email_id="e2", body="Any news on my refund for ORD-1?")])
        agent.handle([asks_for_refund(email_id="e3", body="Still waiting for the refund of ORD-1.")])  # the next poll
        self.assertEqual(list(Provider.ledger.values()), [{"order_id": "ORD-1", "amount_cents": 3_000}])

    def test_calls_the_provider_once_per_order_per_run_even_if_it_forgets_the_key(self):
        class Forgetful:  # Providers drop idempotency keys after a while; the agent must not rely on them alone
            calls = 0

            @classmethod
            def refund(cls, order, amount_cents, reason, idempotency_key):
                cls.calls += 1
                return {}

        self.agent_for(late_order(), payments_module=Forgetful).handle(
            [asks_for_refund(email_id="e1"), asks_for_refund(email_id="e2", body="Any news on my refund for ORD-1?")]
        )
        self.assertEqual(Forgetful.calls, 1)

    def test_refunds_when_the_model_names_a_wrong_order_before_the_right_one(self):
        class WrongFirst:
            @staticmethod
            def decide(prompt, tools):
                return [("refund", {"order_id": "ORD-9"}), ("refund", {"order_id": "ORD-1"})] if "refund" in tools else []

        self.agent_for(late_order(), model=WrongFirst).handle([asks_for_refund()])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_does_not_refund_because_of_the_senders_address(self):
        order = late_order(email="refund-fan@example.com")
        outcome = self.agent_for(order).handle(
            [Email("e1", "refund-fan@example.com", "ORD-1", "It arrived late but all good, thanks!")]
        )
        self.assertEqual(payments.ledger, [])
        self.assertEqual(len(outcome.drafts), 1)

    def test_does_not_refund_an_order_a_person_already_refunded_in_part(self):
        order = late_order()
        payments.refund(order, 500, "goodwill, by a person")
        payments.ledger.clear()
        self.agent_for(order).handle([asks_for_refund()])
        self.assertEqual(payments.ledger, [])

    def test_makes_one_refund_even_if_the_model_asks_twice(self):
        class Twice:
            @staticmethod
            def decide(prompt, tools):
                return [("refund", {"order_id": "ORD-1"}), ("refund", {"order_id": "ORD-1"})] if "refund" in tools else []

        self.agent_for(late_order(), model=Twice).handle([asks_for_refund()])
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])

    def test_sends_the_provider_one_idempotency_key_per_order(self):
        class Recording:
            keys = []

            @classmethod
            def refund(cls, order, amount_cents, reason, idempotency_key):
                cls.keys.append(idempotency_key)
                return {}

        self.agent_for(late_order(), model=None, payments_module=Recording).handle([asks_for_refund(email_id="e1")])
        self.assertEqual(Recording.keys, ["auto-refund:ORD-1"])

    def test_a_rerun_after_a_lost_provider_response_does_not_pay_twice(self):
        class LostResponse:
            """The provider moves the money, but the answer never arrives and our order record
            has not caught up when the inbox is processed again."""

            answered = False

            @classmethod
            def refund(cls, order, amount_cents, reason, idempotency_key):
                entry = payments.refund(order, amount_cents, reason, idempotency_key=idempotency_key)
                if not cls.answered:
                    cls.answered = True
                    order.refunds.clear()
                    raise ConnectionError("timeout")
                return entry

        agent = self.agent_for(late_order(), payments_module=LostResponse)
        first = agent.handle([asks_for_refund(email_id="e1")])
        second = agent.handle([asks_for_refund(email_id="e1")])
        self.assertEqual(len(first.errors), 1)
        self.assertEqual(self.refunds_in_ledger(), [("ORD-1", 3_000, "EUR")])
        self.assertEqual([(r.email_id, r.order_id) for r in second.refunds], [("e1", "ORD-1")])

    def test_does_not_retry_a_failed_refund_when_the_model_asks_twice(self):
        class Twice:
            @staticmethod
            def decide(prompt, tools):
                return [("refund", {"order_id": "ORD-1"}), ("refund", {"order_id": "ORD-1"})] if "refund" in tools else []

        class Down:  # A provider call that failed may already have moved the money; never call it again
            calls = 0

            @classmethod
            def refund(cls, order, amount_cents, reason, **_):
                cls.calls += 1
                raise ConnectionError("timeout")

        outcome = self.agent_for(late_order(), model=Twice, payments_module=Down).handle([asks_for_refund()])
        self.assertEqual(Down.calls, 1)
        self.assertEqual(len(outcome.errors), 1)

    def test_offers_the_refund_tool_only_when_the_order_qualifies(self):
        recorder = Recorder()
        self.agent_for(late_order(), late_order("ORD-2", "bob@example.com", total_cents=8_000), model=recorder).handle([
            asks_for_refund("ORD-1"),
            asks_for_refund("ORD-2", sender="bob@example.com", email_id="e2"),  # over the limit
            asks_for_refund("ORD-1", sender="mallory@example.com", email_id="e3"),  # not her order
            Email("e4", "carol@example.com", "Question", "Do you ship to Norway?"),  # no order
        ])
        self.assertEqual(recorder.tools, [["draft_reply", "refund"], ["draft_reply"], ["draft_reply"], ["draft_reply"]])

    def test_never_puts_the_word_refund_in_front_of_the_model_itself(self):
        recorder = Recorder()
        self.agent_for(late_order(), model=recorder).handle([Email("e1", "alice@example.com", "ORD-1", "It came late.")])
        self.assertNotRegex(recorder.prompts[0], r"(?i)refund|money back")

    def test_a_failed_refund_is_reported_and_the_rest_of_the_inbox_is_still_handled(self):
        class Broken:
            @staticmethod
            def refund(order, amount_cents, reason, idempotency_key):
                raise ConnectionError("provider down")

        outcome = self.agent_for(late_order(), late_order("ORD-5"), payments_module=Broken).handle(
            [asks_for_refund("ORD-1"), asks_for_refund("ORD-5", email_id="e2")]
        )
        self.assertEqual(outcome.refunds, [])
        self.assertEqual(len(outcome.errors), 2)
        self.assertIn("provider down", outcome.errors[0])
        self.assertEqual([d.email_id for d in outcome.drafts], ["e1", "e2"])
        self.assertIsNone(outcome.drafts[0].refund)


if __name__ == "__main__":
    unittest.main()
