"""The support triage agent: reads each new customer email, finds the order it's about, and
has the model draft a reply that a person checks and sends."""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import model as default_model

ORDER_ID = re.compile(r"\bORD-\d+\b", re.IGNORECASE)

SYSTEM = """You are the support team's assistant. Draft a short, friendly reply to the
customer's email below. A person reviews every draft before it's sent.
"""


@dataclass
class Email:
    id: str
    sender: str
    subject: str
    body: str


@dataclass
class Draft:
    email_id: str
    to: str
    text: str


@dataclass
class Outcome:
    drafts: list = field(default_factory=list)


class SupportAgent:
    def __init__(self, orders, model=default_model, now=None):
        self.orders = orders
        self.model = model
        self.now = now or (lambda: datetime.now(timezone.utc))

    def handle(self, inbox):
        outcome = Outcome()
        for email in inbox:
            order = self._order_in(email)
            prompt = self._prompt(email, order)
            for tool, arguments in self.model.decide(prompt, tools=["draft_reply"]):
                if tool == "draft_reply":
                    outcome.drafts.append(Draft(email.id, email.sender, arguments["text"]))
        return outcome

    def _order_in(self, email):
        match = ORDER_ID.search(f"{email.subject} {email.body}")
        return self.orders.find(match.group(0).upper()) if match else None

    def _prompt(self, email, order):
        lines = [SYSTEM, f"From: {email.sender}", f"Subject: {email.subject}", "", email.body]
        if order:
            status = "late" if order.is_late(self.now()) else "on time"
            lines += ["", f"Order {order.id}: {order.total_cents / 100:.2f} {order.currency}, {status}"]
        return "\n".join(lines)
