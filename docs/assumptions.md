# Assumptions and open questions

The project overview leaves some rules open. Where a choice was needed to build something that
works, it is listed here so that it can be confirmed or changed. Nothing here should be read as
Paavni's decision.

## Needs an answer from the business

| # | Question | What the app does until then |
|---|---|---|
| 1 | **Who bears a loss on the van?** The rules name three people who can be charged, and the van is not one of them | Charges nobody. The Head of Distribution has to explain it before the day can lock |
| 2 | Where is the MilkMaster boundary for G7? | Shows the numbers, but G7 cannot pass, fail or stop a lock. `MILKMASTER_BOUNDARY_CONFIRMED=true` turns it on |
| 3 | PostgreSQL or MongoDB? The overview plans Cloud SQL, while the review handover describes a MongoDB backend | Uses PostgreSQL |
| 4 | Should any gate compare **accepted litres with litres pasteurised**? G1–G2 stop at collection and G3 starts at the draw, so a loss in between is not checked by any listed gate | Not checked |
| 5 | Do the penalty tiers also apply to the plant supervisor? | Shows "Not set" |
| 6 | Is a deduction a deposit forfeit or a new receivable? | Posts the amount only |
| 7 | Real cut-off times, deduction rates and recipe standards | Made-up values |

## Readings of the rules

- **Proven breakage counts towards the penalty tier.** The overview says it carries a penalty but no
  charge, without giving a separate scale.
- **Older bottles collected** is a separate number. Without it, a customer returning last week's
  bottle would look like an over-claim.
- **Loads in transit** (hub to plant) are checked inside G10, because no gate is named for them.
- **Charges are posted when a site signs.** Before that they are shown as "not posted yet".
- **Every active vendor needs an entry for each shift**, even if it is "no supply", so a forgotten
  collection is visible.

## Not built

- Farmer billing, the two staff scorecards beyond the bottle penalty, temperature and hygiene
  checks, and FEFO stock.
- Any link to the live AppSheet app, Google Sheets, MilkMaster or bookkeeping.
- Screens to edit master data. Sites, products, rates and routes are loaded by script for now.
- Customer excess-bottle flags, which need customer-level data from MilkMaster.

## Before real use

- Serve it over HTTPS. Browsers need that for offline use, and PINs must not travel in the clear.
- Load real master data, create staff with `python -m dayclose add-person`, and keep
  `DEMO_MODE=false`.
- Give the app a database user that does not own the tables, so it cannot disable the triggers.
- Set up backups and test a restore.
- Pilot it next to the current process on real phones. It has only been tested with made-up data.
