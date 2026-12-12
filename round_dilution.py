#!/usr/bin/env python3
"""round-dilution: model a priced funding round locally, before you sign.

Clean-room reimplementation of the core loop of a hosted funding-round
calculator: import a cap table, set pre-money / investment / option-pool
target, see the pro forma ownership update, and compare scenarios side by
side. Everything is offline, standard library only, no account, no API key.

Math (all fractions are of post-money fully diluted shares):
  investor fraction  f = investment / (pre_money + investment)
  option pool        p = target pool % of post-money FD (pool shuffle:
                         the new pool is created pre-money, so existing
                         holders bear it -- this is the standard term-sheet
                         convention and the thing founders most often miss)
  post-money SAFE    s_i = amount_i / cap_i
  discount SAFE      s_i = amount_i / (post_money * (1 - discount_i))
  FD = (existing_shares - existing_pool) / (1 - p - f - sum(s_i))
  price per share = post_money / FD

This is a modelling aid, not legal or financial advice. Liquidation
preferences, participation, anti-dilution, vesting and tax are out of scope.
"""
import argparse
import json
import sys


class ModelError(ValueError):
    pass


def _num(value, field, minimum=0.0, exclusive_minimum=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelError(f"{field} must be a number")
    if exclusive_minimum and not value > minimum:
        raise ModelError(f"{field} must be > {minimum}")
    if not exclusive_minimum and value < minimum:
        raise ModelError(f"{field} must be >= {minimum}")
    return float(value)


def model_round(cap_table, scenario):
    """Return the pro forma result dict for one scenario."""
    holders = cap_table.get("holders")
    if not isinstance(holders, list) or not holders:
        raise ModelError("cap_table.holders must be a non-empty list")
    existing = []
    seen = set()
    for h in holders:
        name = h.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ModelError("each holder needs a name")
        if name in seen:
            raise ModelError(f"duplicate holder: {name}")
        seen.add(name)
        existing.append((name, _num(h.get("shares"), f"holders[{name}].shares",
                                     exclusive_minimum=True)))
    holder_shares = sum(s for _, s in existing)
    existing_pool = _num(cap_table.get("option_pool_shares", 0),
                         "option_pool_shares")
    # Fully diluted before = holder shares + existing (unissued) pool.
    existing_shares = holder_shares + existing_pool

    pre = _num(scenario.get("pre_money"), "pre_money", exclusive_minimum=True)
    investors_in = scenario.get("investors")
    if investors_in is None:
        total_inv = _num(scenario.get("investment"), "investment",
                         exclusive_minimum=True)
        investors_in = [{"name": "New investors", "amount": total_inv}]
    if not isinstance(investors_in, list) or not investors_in:
        raise ModelError("investors must be a non-empty list")
    investors = []
    for inv in investors_in:
        name = inv.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ModelError("each investor needs a name")
        if name in seen:
            raise ModelError(f"investor name collides with holder: {name}")
        seen.add(name)
        investors.append((name, _num(inv.get("amount"),
                                     f"investors[{name}].amount",
                                     exclusive_minimum=True)))
    investment = sum(a for _, a in investors)
    post = pre + investment

    pool_target = scenario.get("option_pool_target_pct")
    if pool_target is None:
        pool_frac = None  # keep existing pool share count, no shuffle
    else:
        pool_frac = _num(pool_target, "option_pool_target_pct") / 100.0
        if pool_frac >= 1:
            raise ModelError("option_pool_target_pct must be < 100")

    safes = []
    for safe in scenario.get("safes", []) or []:
        name = safe.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ModelError("each SAFE needs a name")
        if name in seen:
            raise ModelError(f"SAFE name collides with holder: {name}")
        seen.add(name)
        amount = _num(safe.get("amount"), f"safes[{name}].amount",
                      exclusive_minimum=True)
        cap = safe.get("cap")
        discount = safe.get("discount_pct")
        if cap is None and discount is None:
            raise ModelError(f"safes[{name}] needs a cap and/or discount_pct")
        fracs = []
        if cap is not None:
            fracs.append(amount / _num(cap, f"safes[{name}].cap",
                                       exclusive_minimum=True))
        if discount is not None:
            d = _num(discount, f"safes[{name}].discount_pct") / 100.0
            if d >= 1:
                raise ModelError(f"safes[{name}].discount_pct must be < 100")
            fracs.append(amount / (post * (1 - d)))
        # Post-money SAFE: holder takes the better (larger) of cap/discount.
        safes.append((name, amount, max(fracs)))

    investor_frac = investment / post
    safe_frac = sum(f for _, _, f in safes)
    if pool_frac is None:
        # No pool shuffle: FD = existing + investor + SAFE shares.
        denom = 1 - investor_frac - safe_frac
        if denom <= 0:
            raise ModelError("investor + SAFE fractions leave nothing for "
                             "existing holders")
        fd = existing_shares / denom
        pool_shares = existing_pool
    else:
        denom = 1 - pool_frac - investor_frac - safe_frac
        if denom <= 0:
            raise ModelError("pool + investor + SAFE fractions leave nothing "
                             "for existing holders")
        fd = holder_shares / denom
        pool_shares = pool_frac * fd
        if pool_shares < existing_pool - 1e-9:
            raise ModelError(
                "option_pool_target_pct is below the existing pool; "
                "shrinking the pool is not modelled")
    price = post / fd
    new_pool_shares = pool_shares - existing_pool

    rows = []
    for name, shares in existing:
        rows.append({"name": name, "kind": "existing", "shares": shares,
                     "pct_before": shares / existing_shares * 100,
                     "pct_after": shares / fd * 100})
    if existing_pool > 0:
        rows.append({"name": "Option pool (existing)", "kind": "pool",
                     "shares": existing_pool,
                     "pct_before": existing_pool / existing_shares * 100,
                     "pct_after": existing_pool / fd * 100})
    if new_pool_shares > 1e-9:
        rows.append({"name": "Option pool (new)", "kind": "pool",
                     "shares": new_pool_shares, "pct_before": 0.0,
                     "pct_after": new_pool_shares / fd * 100})
    for name, amount, frac in safes:
        rows.append({"name": name, "kind": "safe", "shares": frac * fd,
                     "amount": amount, "pct_before": 0.0,
                     "pct_after": frac * 100})
    for name, amount in investors:
        shares = amount / price
        rows.append({"name": name, "kind": "investor", "shares": shares,
                     "amount": amount, "pct_before": 0.0,
                     "pct_after": shares / fd * 100})
    return {
        "scenario": scenario.get("name", "Scenario"),
        "pre_money": pre, "investment": investment, "post_money": post,
        "price_per_share": price,
        "fully_diluted_before": existing_shares,
        "fully_diluted_after": fd,
        "option_pool_shares_after": pool_shares,
        "option_pool_pct_after": pool_shares / fd * 100,
        "new_pool_shares": max(new_pool_shares, 0.0),
        "rows": rows,
    }


def compare(cap_table, scenarios):
    if not isinstance(scenarios, list) or not scenarios:
        raise ModelError("scenarios must be a non-empty list")
    if len(scenarios) > 5:
        raise ModelError("compare at most 5 scenarios")
    return [model_round(cap_table, s) for s in scenarios]


def render(results):
    lines = []
    for r in results:
        lines.append(f"== {r['scenario']} ==")
        lines.append(
            f"pre ${r['pre_money']:,.0f} + investment ${r['investment']:,.0f}"
            f" = post ${r['post_money']:,.0f} | price/share "
            f"${r['price_per_share']:.4f} | FD shares "
            f"{r['fully_diluted_before']:,.0f} -> "
            f"{r['fully_diluted_after']:,.0f} | pool "
            f"{r['option_pool_pct_after']:.2f}% after")
        lines.append(f"{'holder':<28} {'shares':>14} {'before':>8} {'after':>8}")
        for row in r["rows"]:
            lines.append(f"{row['name']:<28} {row['shares']:>14,.0f} "
                         f"{row['pct_before']:>7.2f}% {row['pct_after']:>7.2f}%")
        total = sum(row["pct_after"] for row in r["rows"])
        lines.append(f"{'TOTAL shown':<28} "
                     f"{'':>14} {'':>8} {total:>7.2f}%")
        lines.append("")
    if len(results) > 1:
        lines.append("== existing-holder ownership by scenario ==")
        names = [row["name"] for row in results[0]["rows"]
                 if row["kind"] == "existing"]
        header = f"{'holder':<28}" + "".join(
            f"{r['scenario'][:14]:>15}" for r in results)
        lines.append(header)
        for name in names:
            cells = ""
            for r in results:
                pct = next(row["pct_after"] for row in r["rows"]
                           if row["name"] == name)
                cells += f"{pct:>14.2f}%"
            lines.append(f"{name:<28}{cells}")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Model a priced funding round locally (offline).")
    ap.add_argument("input", help="JSON file: {cap_table, scenario} or "
                                  "{cap_table, scenarios[<=5]}")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as fh:
            data = json.load(fh)
        cap_table = data["cap_table"]
        if "scenarios" in data:
            results = compare(cap_table, data["scenarios"])
        else:
            results = [model_round(cap_table, data["scenario"])]
    except (OSError, json.JSONDecodeError, KeyError, ModelError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(render(results), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
