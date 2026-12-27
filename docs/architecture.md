# Architecture

```mermaid
flowchart LR
  subgraph Phone["Phone or computer"]
    UI["Web app"] --- Q["Saved entries<br/>when offline"]
  end
  subgraph Server["FastAPI"]
    G["Write gateway<br/>role, site, duplicate and order checks"]
    E["Reconciliation engine<br/>pure functions"]
    S["Sign-off and lock"]
  end
  subgraph DB["PostgreSQL"]
    J[("Journal<br/>append-only")]
    C[("Charges, sign-offs, locks<br/>append-only")]
    M[("Masters")]
  end
  UI -- "entry + idempotency key" --> G --> J
  J --> E --> UI
  M --> E
  E --> S --> C
```

## The day

```mermaid
sequenceDiagram
  participant P as Packing operator
  participant D as Van driver
  participant H as Hub incharge
  participant S as Plant supervisor
  participant O as Head of Distribution
  participant F as Founder
  P->>D: Load the van, split by hub
  D->>H: Confirm the load
  H->>H: Confirm receipt, issue to routes, record returns
  H->>S: Send empties back
  S->>S: Confirm empties, record wash
  H->>H: Closing count, sign the hub
  S->>S: Sign the plant
  O->>O: Explain any difference on the van
  F->>F: Lock the day
```

## Decisions

**A journal, not editable tables.** Each entry is one row that is never changed. The day's
position is worked out from the rows. A mistake is corrected by a reversal, so the original
stays visible. Refused attempts are kept too, with the reason.

**The database protects history.** Triggers refuse updates and deletes on the journal, charges,
sign-offs and locks. Application code cannot get round them by accident.

**Two guards against double recording.** The idempotency key catches a retry of the *same*
request and returns the first result. A unique natural key, such as "this trip, this hub, this
date", catches a *second* request for the same thing. Both are unique indexes, so they hold when
two people press the button together. The tests race 12 writers at once.

**One lock per day.** On PostgreSQL, writes for the same business date take turns through an
advisory lock, while different dates carry on in parallel. Closing a day waits for everyone, so no
late entry can slip in underneath a signature.

**The engine is pure.** [`engine.py`](../dayclose/engine.py) knows nothing about the database, the
clock or HTTP. It takes facts and returns results, which is what makes property testing possible.

**Balances carry forward from the last lock.** A lock stores the closing position. The next day
starts from there, so reading a day does not mean replaying history. An open day in between is
replayed, and has to be locked first.

**The seal.** Locking stores a SHA-256 fingerprint of the day's entries, charges, sign-offs,
results and balances. The board recomputes it each time and warns if anything no longer matches.
It detects a change, but it does not stop someone with full database access from replacing the seal
as well. Keep a printed or emailed copy of the seal if that matters.

**No front-end build step.** The web app is one HTML, one CSS and one JavaScript file. Text is
always inserted as text, never as HTML, and the content security policy blocks inline scripts.

## Code map

| File | Job |
|---|---|
| [`engine.py`](../dayclose/engine.py) | The gates, charging rules and penalty tiers |
| [`operations.py`](../dayclose/operations.py) | What can be recorded, and by whom |
| [`service.py`](../dayclose/service.py) | Write gateway, sign-off, lock, seal, read views |
| [`facts.py`](../dayclose/facts.py) | Journal rows to engine facts, and balances carried forward |
| [`api.py`](../dayclose/api.py) | HTTP routes and what each role may see |
| [`security.py`](../dayclose/security.py) | PIN sign-in, lockout, sessions |
| [`models.py`](../dayclose/models.py) | Tables |
| [`seed.py`](../dayclose/seed.py) | Made-up demo data, sent through the normal gateway |
| [`tools/demo.py`](../tools/demo.py) | Browser walk-through, screenshots and video |
