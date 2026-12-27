# The gates

The standard is **unexplained difference = zero**. Every line on the day board ends in one of
these states:

| State | Meaning | Stops the day being locked? |
|---|---|---|
| Balanced | Expected equals actual | No |
| Accounted for | A difference exists, and it is charged to someone or explained by a named person | No |
| Unexplained | A difference that nobody has answered for | **Yes** |
| Waiting | An entry is still to come | **Yes** |
| Rule not confirmed | The business has not settled the rule, so the numbers are for information | No |
| None today | Nothing of this kind happened | No |

A missing entry is never treated as zero. A gate that has nothing to check says so.

| Gate | What is compared | A shortage goes to | A surplus or mismatch |
|---|---|---|---|
| **G1–G2** | Litres on the vendor slip and litres measured. Also: a rate is on file, and the milk came before the cut-off | – | Explained |
| **G3** | Milk drawn, and milk packed plus recorded loss, per lot | – | Explained |
| **G4** | Output, and the accepted range per litre of milk | – | Explained |
| **G5–G6** | Challan sent, and hub received, per product and crate type | Nobody. See below | Explained |
| **G7** | Hub product stock, and closing count | – | Information only for now |
| **G8** | Bottles: each delivery person, then the hub balance | Delivery person, then hub incharge | Explained |
| **G9** | Crates: the hub balance, per crate type | Hub incharge, with no deduction | Explained |
| **G10** | Received back, and washed plus broken. Also: sent back by the hub, and received by the plant | Plant supervisor | Explained |
| **G11** | The true loss round the whole loop, and what has been answered for | – | Must reach zero through the other gates |

An explanation only counts if it covers **exactly** the open difference. If a later correction
changes the difference, the old explanation stops applying and the line opens again.

## Bottles, step by step

**Delivery person**

```
short = taken out + older bottles collected
      − brought back − held for exchange − damaged by customer − broken on route with GPS proof
```

- Broken bottles that came back are already inside "brought back". They are never taken off a
  second time.
- A result below zero means more was claimed than was taken out. It is flagged, never netted
  against another shortage.

**Hub**

```
expected = opening + received − taken out by routes + brought back by routes − sent to plant
short    = expected − counted
```

What a delivery person lost never reaches this formula, because it uses what they actually
brought back. That is why the hub cannot be charged for the same bottle.

**Example.** Karan takes 40 bottles and brings back 34. Customers hold 3 for exchange and one
damaged 1. The other 2 are charged to Karan, and the hub balance is unaffected.

## G11, the independent check

G11 does not add up the earlier gates. It uses only the end points of the loop:

```
still out = outside the plant this morning + sent today − received back today
located   = counted at the hubs + held by customers
true loss = still out − located
```

It then asks whether charges, customer damage, proven breakage and explanations cover exactly
that loss. If any stage missed a bottle, or charged one twice, the two would differ.

A property test proves this on hundreds of random days with arbitrary numbers:
`test_no_bottle_is_lost_or_charged_twice` in [`tests/test_engine.py`](../tests/test_engine.py).

## Score penalty

| Bottles short in the month | Marks |
|---|---|
| 1 to 5 | −2 |
| 6 to 10 | −4 |
| 11 or more | −6 |

This applies to delivery persons and hub incharges. Breakage proven by GPS costs marks but no
money.
