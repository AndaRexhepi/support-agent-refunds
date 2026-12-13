# Support triage agent

The agent that reads new customer emails, finds the order each one is about and drafts a
reply for a person to check and send. The language model is a stand-in (`model.py`), so it
runs and tests offline; read its docstring for what it does.

How to run (Python 3.10+, no dependencies): `python3 -m unittest`

On Windows, run the command above with `py` (or `python`) instead of `python3`.

| File | What it holds |
| --- | --- |
| `agent.py` | The agent: builds the prompt for each email and makes the tool calls the model asks for |
| `model.py` | Stand-in for the model: which tool calls it returns for a prompt |
| `orders.py` | Orders, and whether one is late |
| `payments.py` | The payment provider's refund call |
| `test_agent.py` | The agent's tests |
| `test_payments.py` | The provider stub's tests: the idempotency key |

## Refunding late orders by itself

Customers whose order arrived late (or hasn't arrived past its promised date) used to email
for a refund and wait a day for an answer. The agent now refunds them on its own, up to €50;
anything above stays with a person. Every email, refunded or not, still gets a draft reply for
a person to check, and a draft for an email the agent refunded carries the refund on it.

The agent makes the refund only when all of these hold. The model decides only whether the
customer asked; everything else is checked in `agent.py` from our own records, never from what
the model or the email says:

| Rule | Why |
| --- | --- |
| The email asks for a refund (the model's call) | The agent never refunds unasked |
| The sender's address is the order's customer address (case and surrounding spaces ignored) | Nobody can get someone else's order refunded by quoting its number |
| The order is late by `Order.is_late` right now | Not what the email claims |
| The order is in EUR and its total is at most `AUTO_REFUND_LIMIT_CENTS` (€50.00) | The limit is in euros; other currencies and anything above go to a person |
| The order has no refund yet, by anyone, of any size, and was not sent to the provider earlier in this run | No second refund for the same order: from a second email in the same run, a re-run inbox or after a person's partial refund |
| The order is the one the agent itself found in the email (case and spaces in the model's order id ignored) | Other order numbers in the email are ignored, as are made-up ones from the model |

The amount is always the order's full total: an amount written in the email (`ORD-123 €5000`)
is ignored. The `refund` tool is offered to the model only when the order passes the rules,
and the rules are checked again when the model calls it, so a model that calls a tool it
wasn't given still can't refund.

The same order is sent to the provider at most once per run, whether or not the call
succeeds: a call that failed may still have moved the money, so neither a model that asks
twice nor a customer who writes twice is a retry. Every call carries the idempotency key
`auto-refund:<order id>`. The agent refunds an order once by policy, so the key is per order,
not per email: the provider itself refuses a second automatic refund of the same order,
whether the first call's answer was lost, the customer wrote again before our order record
caught up, or the inbox was re-run (`payments.py` behaves like the real provider here). The
ledger reason is therefore the same for every automatic refund; which email caused it is in
`Outcome.refunds`.

The model is shown the subject and body of the email and the order line, not the sender's
address: the agent already knows whom to reply to, and the stub model acts on the word
"refund" wherever it reads it, including inside an address. For the same reason the system
prompt and the order line never say "refund" or "money back". This prompt hygiene is a
mitigation for the stub; a real model has to be told about the `refund` tool. The code-side
rules above are the actual control and do not depend on it.

What comes back in `Outcome`: `refunds` (what was refunded, for which email), `errors` (a
refund the payment provider rejected; the rest of the inbox is still handled) and `drafts`.
For Finance's nightly reconciliation, every automatic refund in the ledger carries the same
reason and the key `auto-refund:<order id>`; `Outcome.refunds` says which email caused each.

### Risks considered

- **The model is easily led.** `model.py` refunds every order number it sees whenever the word
  "refund" appears anywhere in the prompt, with whatever amount follows it. So nothing the
  model returns is trusted except the fact that it asked: order, amount and eligibility all
  come from code. Tried by hand before writing the change: an email naming someone else's order,
  an inflated amount, three order numbers at once, and the word "refund" in our own prompt all
  produced refund calls from the model. All four are blocked by the rules above and have tests.
- **Money leaves at once and can't be undone.** The limit is compared in whole cents, the
  payment call is the last step after every check, and a failed call is reported, not retried
  (a retry could pay twice).
- **Refunding twice.** The same email is often processed again, a customer writes twice ("any
  news on my refund?" is the commonest email in a refund queue), and a provider call can time
  out after moving the money. The order record (`order.refunds`) alone is not enough: a real
  provider does not write into it, and even when the shop feeds it from the provider it lags.
  So three things stack: the order record, a per-run set of orders already sent to the
  provider, and the per-order idempotency key, which holds across runs for as long as the
  provider remembers it. A review found the first version relied on the order record alone,
  which only worked because the stub provider updated it; the tests now include a provider
  that does not, and one that forgets keys.
- **Not covered, and worth knowing.** The From address can be forged, so someone who knows
  a customer's address and order number could trigger a refund to that customer's own card:
  the money goes to the real customer, not the attacker, which is why the limit and the
  "not refunded yet" rule still bound the loss. `order.refunds` is in-memory here; with the
  real shop API it must come from the API, or the order-record rule is void and only the
  per-run set and the idempotency key remain. Check the real provider's documentation for how
  long it remembers a key (often 24 hours) and record it next to the call in `agent.py`; a
  customer who writes again after that window, while the order record still shows no refund,
  would be paid twice. `Email.sender` must be a bare address; a display name
  (`Alice <alice@example.com>`) never matches and the feature silently does nothing.
- **No cap on refunds per run (open, by decision).** Every refund is bounded to one order of
  at most €50, but the total per inbox run is not. A clock error, a bad `promised_by` feed or
  a wave of genuinely late orders would refund every eligible order in one pass, with the
  nightly ledger reconciliation as the only check on volume. Support didn't ask for a cap and
  chose to leave it out for now; if one is wanted, the natural place is a count or sum in
  `handle` that turns the `refund` tool off for the rest of the run once reached.

### How the change was checked

`python3 -m unittest`: 31 tests, one for each rule, each boundary (exactly €50.00 refunds,
€50.01 doesn't; undelivered past the promised date is late; before it isn't), the inbox run
twice, a model that calls `refund` twice (with a working provider and with a failing one),
names a wrong order before the right one, or calls for an order it wasn't offered, a payment
error, a provider answer lost after the money moved and the inbox run again, a provider that
never updates the order record, a provider that forgets idempotency keys, the key the provider
is sent, a sender address containing "refund", and that the model's prompt never contains
"refund". Each guard in `agent.py` was then removed one at a time in a scratch copy and the
suite run again; every removal makes at least one test fail, including the per-run set
(two tests), the per-order idempotency key (two tests) and the sender address being kept out
of the prompt (one test). The change was then reviewed by a fresh reader against the
requirements and the model's threat model; its Critical finding (double payment on a
follow-up email with a real provider) and two Important ones (a wrong-order call from the
model silently blocking the right one; the sender address reaching the model) are fixed above.
