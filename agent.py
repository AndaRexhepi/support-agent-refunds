"""The support triage agent: reads each new customer email, finds the order it's about, and
has the model draft a reply that a person checks and sends.

The one thing it does without a person: refund a late order, up to AUTO_REFUND_LIMIT_CENTS,
when the customer who placed it asks. The model can only say that the customer asked; whether
the refund is allowed, and for how much, is decided here from our own records, because the
model acts on whatever the email says (see model.py)."""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import model as default_model
import payments as default_payments

ORDER_ID = re.compile(r"\bORD-\d+\b", re.IGNORECASE)

# Refunds the agent may make by itself. Anything else about a refund is left to a person.
AUTO_REFUND_LIMIT_CENTS = 5_000  # €50.00
AUTO_REFUND_CURRENCY = "EUR"

# Keep the words "refund" and "money back" out of this and the order line: the model acts on
# them wherever it reads them, and only the customer should be able to ask.
SYSTEM = """You are the support team's assistant. Draft a short, friendly reply to the
customer's email below. A person reviews every draft before it's sent.
"""


@dataclass
class Email:
    id: str
    sender: str  # The bare address ("alice@example.com"), as the mail feed supplies it; no display name
    subject: str
    body: str


@dataclass
class Draft:
    email_id: str
    to: str
    text: str
    refund: "Refund | None" = None  # Set when the agent already refunded this email's order


@dataclass
class Refund:
    email_id: str
    order_id: str
    amount_cents: int
    currency: str


@dataclass
class Outcome:
    drafts: list = field(default_factory=list)
    refunds: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # Refunds that failed at the payment provider


class SupportAgent:
    def __init__(self, orders, model=default_model, payments=default_payments, now=None):
        self.orders = orders
        self.model = model
        self.payments = payments
        self.now = now or (lambda: datetime.now(timezone.utc))

    def handle(self, inbox):
        outcome = Outcome()
        tried = set()  # Orders sent to the provider this run, whether or not the call succeeded
        for email in inbox:
            order = self._order_in(email)
            tools = ["draft_reply"]
            if self._refundable(email, order, tried):
                tools.append("refund")
            calls = self.model.decide(self._prompt(email, order), tools=tools)
            # Refunds first, so every draft for this email can say one was made. The provider is
            # called at most once per order per run (`tried`), so a model that asks twice is not
            # a retry: a call that failed may still have moved the money.
            refund = None
            for tool, arguments in calls:
                if tool == "refund" and order is not None and refund is None:
                    refund = self._refund(email, order, arguments, outcome, tried)
            for tool, arguments in calls:
                if tool == "draft_reply":
                    outcome.drafts.append(Draft(email.id, email.sender, arguments["text"], refund))
        return outcome

    def _order_in(self, email):
        match = ORDER_ID.search(f"{email.subject} {email.body}")
        return self.orders.find(match.group(0).upper()) if match else None

    def _prompt(self, email, order):
        # The sender's address is not shown to the model: the model acts on any text it reads,
        # and the agent already knows whom to reply to.
        lines = [SYSTEM, f"Subject: {email.subject}", "", email.body]
        if order:
            status = "late" if order.is_late(self.now()) else "on time"
            lines += ["", f"Order {order.id}: {order.total_cents / 100:.2f} {order.currency}, {status}"]
        return "\n".join(lines)

    def _refundable(self, email, order, tried):
        """Whether the agent may refund this order itself: it's the sender's own order, late,
        in euros, at most the limit, not refunded before (in part or in full) and not already
        sent to the provider this run. The order record alone is not enough for the last two:
        it can lag behind the provider, or a customer can write twice before it is updated."""
        return (
            order is not None
            and order.id not in tried
            and order.customer_email.lower() == email.sender.strip().lower()
            and order.currency == AUTO_REFUND_CURRENCY
            and 0 < order.total_cents <= AUTO_REFUND_LIMIT_CENTS
            and not order.refunds
            and order.is_late(self.now())
        )

    def _refund(self, email, order, arguments, outcome, tried):
        """Make the refund the model asked for, if our records allow it. The model's order and
        amount are not trusted: only the order this email is about, for its own total."""
        asked_for = str(arguments.get("order_id") or "").strip().upper()
        if asked_for != order.id or not self._refundable(email, order, tried):
            return None
        tried.add(order.id)
        # One key per order, not per email: the agent refunds an order once by policy, so the
        # provider itself refuses a second automatic refund of the same order, whether the
        # first call's answer was lost, the customer wrote again, or the inbox was re-run.
        reason = "late delivery, refunded by the support agent"
        try:
            self.payments.refund(order, order.total_cents, reason, idempotency_key=f"auto-refund:{order.id}")
        except Exception as error:  # A failed refund must not stop the rest of the inbox
            outcome.errors.append(f"{email.id}: refund of {order.id} failed: {error}")
            return None
        refund = Refund(email.id, order.id, order.total_cents, order.currency)
        outcome.refunds.append(refund)
        return refund
