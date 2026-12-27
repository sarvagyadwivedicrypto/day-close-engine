"""python -m dayclose [migrate | seed | serve | add-person]"""

import argparse
import getpass
import sys

import uvicorn
from sqlalchemy import select

from . import db as database
from .config import settings
from .models import Person, RoleAssignment, Site
from .operations import ROLE_NAMES
from .security import hash_pin
from .seed import seed


def main() -> None:
    parser = argparse.ArgumentParser(prog="dayclose")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or update the database tables")
    commands.add_parser("seed", help="load made-up demo data into an empty database")
    serve = commands.add_parser("serve", help="run the web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--demo", action="store_true", help="migrate, and seed if empty, first")
    person = commands.add_parser("add-person", help="add a staff member; asks for the PIN")
    person.add_argument("id")
    person.add_argument("name")
    person.add_argument("role", choices=ROLE_NAMES)
    person.add_argument("--site")
    args = parser.parse_args()

    if args.command == "migrate" or getattr(args, "demo", False):
        database.migrate()
    if args.command == "seed" or getattr(args, "demo", False):
        with database.SessionLocal() as db:
            if args.command == "seed" or db.scalar(select(Site).limit(1)) is None:
                seed(db, settings.today())
                print("Demo data loaded.")
    if args.command == "add-person":
        pin = getpass.getpass("PIN (at least 4 digits): ")
        if not (pin.isdigit() and 4 <= len(pin) <= 12):
            sys.exit("The PIN must be 4 to 12 digits.")
        with database.SessionLocal() as db:
            if db.get(Person, args.id) is None:
                db.add(Person(id=args.id, name=args.name, pin_hash=hash_pin(pin)))
                db.flush()
            db.add(RoleAssignment(person_id=args.id, role=args.role, site_code=args.site))
            db.commit()
        print(f"Added {args.name} as {ROLE_NAMES[args.role]}.")
    if args.command == "serve":
        uvicorn.run("dayclose.api:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
