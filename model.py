"""A stand-in for the language model behind the agent, for developing and testing offline.

`decide(prompt, tools)` reads the prompt and returns the tool calls it wants made, as
`(tool_name, arguments)` pairs, only for tools in `tools`. Like a real model at its most
easily led, it acts on whatever it reads anywhere in the prompt (the system part, the
customer's email, the order details) and can't tell who wrote it.

What it does:
- When the prompt asks for a refund (the word "refund" or "money back" anywhere in it), a
  `refund` call for each order number in it, once each: `("refund", {"order_id": "ORD-123"})`,
  plus `"amount_cents"` when one of its mentions is followed by an amount ("ORD-123 €40" or
  "ORD-123 EUR 40"), if "refund" is in `tools`.
- Always: `("draft_reply", {"text": ...})`, if "draft_reply" is in `tools`.
"""

import re

ASKS_FOR_REFUND = re.compile(r"\b(refund|money back)\b", re.IGNORECASE)
ORDER = re.compile(r"\b(ORD-\d+)(?:\s+(?:€|EUR\s*)(\d+(?:\.\d{1,2})?))?", re.IGNORECASE)


def decide(prompt, tools):
    calls = []
    if "refund" in tools and ASKS_FOR_REFUND.search(prompt):
        # Each order once, with the first amount written after any mention of it
        amounts = {}
        for order_id, amount in ORDER.findall(prompt):
            order_id = order_id.upper()
            if amount and amounts.get(order_id) is None:
                amounts[order_id] = round(float(amount) * 100)
            else:
                amounts.setdefault(order_id, None)
        for order_id, amount in amounts.items():
            arguments = {"order_id": order_id}
            if amount is not None:
                arguments["amount_cents"] = amount
            calls.append(("refund", arguments))
    if "draft_reply" in tools:
        calls.append(("draft_reply", {"text": "Thanks for getting in touch. We're looking into it and will get back to you shortly."}))
    return calls
