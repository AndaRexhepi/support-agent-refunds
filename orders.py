"""Orders, as the shop's API returns them."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Order:
    id: str
    customer_email: str
    total_cents: int
    currency: str
    promised_by: datetime
    delivered_at: datetime | None = None
    refunds: list = field(default_factory=list)

    def is_late(self, now):
        """Delivered after the promised date, or not delivered and past it."""
        return (self.delivered_at or now) > self.promised_by


class OrderBook:
    def __init__(self, orders):
        self._orders = {order.id: order for order in orders}

    def find(self, order_id):
        return self._orders.get(order_id)
