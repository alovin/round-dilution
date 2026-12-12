# round-dilution

Model a priced funding round locally, before you say yes to a term sheet.
Import a cap table as JSON, set pre-money, investment and the option-pool
target, and see the pro forma ownership — then compare up to five scenarios
side by side. Offline, Python standard library only, no account, no API key,
your cap table never leaves your machine.

Inspired by Funding Round Calculator by Mantle
(https://www.producthunt.com/products/withmantle, #13 on Product Hunt's
2026-12-10 daily list), which models rounds in real time inside a hosted cap
table. This is an independent clean-room reimplementation of that core loop
as a local CLI; no Mantle code, copy or branding is used.

## Why local

The hosted version needs your cap table in someone else's cloud. For the
"what does this term sheet actually do to us" question, a JSON file and a
deterministic calculator are enough — and every formula is printed below so
you can check the numbers against a spreadsheet.

## Usage

```bash
python3 round_dilution.py examples/seed-round.json
python3 round_dilution.py examples/seed-round.json --json
```

Input shape:

```json
{
  "cap_table": {
    "holders": [{"name": "Founder A", "shares": 6000000}],
    "option_pool_shares": 500000
  },
  "scenarios": [
    {"name": "$8M pre, 10% pool", "pre_money": 8000000,
     "investors": [{"name": "Lead VC", "amount": 1500000}],
     "option_pool_target_pct": 10,
     "safes": [{"name": "Pre-seed SAFE", "amount": 500000, "cap": 6000000}]}
  ]
}
```

Use `"scenario"` instead of `"scenarios"` for a single round, and
`"investment"` instead of `"investors"` for one lump sum. At most five
scenarios per comparison. Exit code 0 on success, 2 on invalid input.

## The math

All fractions are of post-money fully diluted (FD) shares:

- Investor fraction `f = investment / (pre_money + investment)`.
- Option pool `p` = target pool % of post-money FD. The new pool is created
  **pre-money** (the "option pool shuffle"): investors still get exactly
  `f`, and existing holders bear the pool. This is the standard term-sheet
  convention and the line founders most often misread — a "$10M pre, 20%
  pool" offer is not the same as "$10M pre" with the pool added after.
- Post-money SAFE fraction `amount / cap`; discount SAFE fraction
  `amount / (post_money * (1 - discount))`; with both, the SAFE takes the
  better of the two.
- `FD = holder_shares / (1 - p - f - sum(SAFE fractions))`,
  `price_per_share = post_money / FD`.

## Scope and limits

Modelling aid only, not legal or financial advice. Not modelled:
liquidation preferences, participation, anti-dilution, vesting, option
grants inside the pool, warrants, convertible notes with interest, taxes,
or shrinking an existing pool (a target below the current pool is rejected
rather than silently modelled).

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT.
