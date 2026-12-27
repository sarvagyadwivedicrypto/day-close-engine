# Day-Close Engine

**Every litre, bottle and crate accounted for, every day.**

A dairy sends milk out in glass bottles, and the bottles have to come back. When 100 leave and 96
are accounted for, the business needs to know where the other 4 went and who answers for them. This
app records the day as it happens, checks it at every step, and lets the founder lock it only when
nothing is unexplained.

It was designed around the daily operation of Paavni Organic Farms, a farm-to-doorstep dairy with
one plant and two hubs. It is a working prototype that runs beside their ERP and does not replace
it. All data in it is made up.

## Watch the demo

One whole day in about three minutes, with narration:

https://github.com/user-attachments/assets/506fbb83-18b2-43ff-b2cf-f9f15d97902d

If the player does not show, [download the video](docs/video/day-close-demo.mp4?raw=true).
[Captions](docs/video/day-close-demo.vtt) are included.

![Day board with one unexplained bottle](docs/images/board-open.png)

## What it does

| Problem | What the app does |
|---|---|
| No single view of whether the day balances | One **day board** shows gates G1 to G11, each balanced, accounted for, unexplained or waiting |
| Bottle losses stop at the delivery person | A shortage goes to the **delivery person, then the hub, then the plant**, and nobody is charged twice. Customers are never charged |
| A retry can record twice, and the wrong person can enter data | A **write gateway** checks role, site, order and duplicates on the server, and journals every attempt, even refused ones |
| Weak signal | Entries are **saved on the phone** and sent later, without duplicates |
| Google Sheets is the bottleneck | Runs on **PostgreSQL**, the planned destination |

<table>
<tr>
<td><img src="docs/images/driver-confirm.png" alt="The driver confirms a load without typing"></td>
<td><img src="docs/images/offline.png" alt="An entry saved on the phone with no connection"></td>
<td><img src="docs/images/route-return.png" alt="Recording the bottles a route brought back"></td>
</tr>
<tr>
<td>The driver confirms and never types</td>
<td>No signal: saved, then sent once</td>
<td>What came back, and what explains the rest</td>
</tr>
</table>

When everything is answered for, the founder locks the day:

![Locked day board](docs/images/board-locked.png)

## Try it

You need Python 3.12 or newer. This uses SQLite, so there is nothing else to install.

```
git clone https://github.com/sarvagyadwivedicrypto/day-close-engine.git
cd day-close-engine
python -m venv .venv
```

Activate it with `.venv\Scripts\activate` on Windows, or `source .venv/bin/activate` on macOS and
Linux. Then:

```
pip install -e .
```

Start it with the demo people switched on. In PowerShell:

```powershell
$env:DEMO_MODE = "true"; python -m dayclose serve --demo
```

On macOS or Linux:

```
DEMO_MODE=true python -m dayclose serve --demo
```

Open <http://127.0.0.1:8000>, pick a demo person, and use the PIN `2468`. Yesterday is already
locked, and this morning's plant work is done. Continue as **Anita Devi** and load the van.

With PostgreSQL and Docker instead: `docker compose up --build`

## How it is tested

| Check | Covers |
|---|---|
| Engine tests | Every gate, charging rule and penalty tier |
| Property test | 400 random days: the loss measured round the whole loop always equals what each stage was found to owe |
| Gateway and API tests | Wrong roles, duplicates, retries, reversals, signing, locking, tampering, and what each role can see |
| Race tests | 12 writers at the same moment, and exactly one gets through |
| Browser walk-through | One whole day through the real screens, including working offline |

```
pip install -e ".[dev]"
pytest
```

Set `TEST_DATABASE_URL` to a PostgreSQL server to run the same tests there. CI runs both, plus the
browser walk-through and the Docker setup.

## Documentation

- [The gates](docs/gates.md): what each one compares, with the bottle formulas
- [Architecture](docs/architecture.md): diagrams, decisions and code map
- [Roles](docs/roles.md): who can record and see what
- [Assumptions and open questions](docs/assumptions.md): what the business still has to confirm, what
  is not built, and what real use needs
- [Security](SECURITY.md)
- [Before this goes public](PUBLISHING.md)

## Status

This is a prototype, tested only with made-up data. It is not connected to any live system. The most
important open question is who bears a loss on the van, since no rule covers it.

See [NOTICE.md](NOTICE.md) for ownership. No open-source licence is granted.
