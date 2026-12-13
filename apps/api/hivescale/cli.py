"""Operator commands. Run `hivescale --help`."""
import argparse
import json
import os
import re
import secrets
from pathlib import Path

from alembic import command as alembic
from alembic.config import Config
from sqlalchemy import select, text

from .config import ROOT, get_settings
from .db import engine, new_session
from .models import Device, Membership, Organization, User
from .security import hash_password, mqtt_credential, new_setup_code, pairing_key


# DigiCert Global Root G2, as published by EMQX for its Serverless plan.
EMQX_CLOUD_CA = Path(__file__).with_name("emqx-cloud-ca.pem")


def migrate():
    alembic.upgrade(Config(ROOT / "apps" / "api" / "alembic.ini"), "head")


def provision(db, device_id: str, synthetic=False) -> tuple[str, str]:
    """Create a scale identity, or give an existing one new secrets. They are returned once and stored only in derived form."""
    password, code = secrets.token_urlsafe(32), new_setup_code()
    if device := db.get(Device, device_id):
        device.pairing_key = pairing_key(code)  # its hive, readings and empty weight stay
    else:
        db.add(Device(id=device_id, pairing_key=pairing_key(code), synthetic=synthetic))
    db.merge(mqtt_credential(device_id, password))
    db.flush()
    return password, code


def service_credential(db):
    s = get_settings()
    if not s.mqtt_password:
        raise SystemExit("HIVESCALE_MQTT_PASSWORD is required")
    db.merge(mqtt_credential(s.mqtt_username, s.mqtt_password, is_service=True))


def reset_demo():
    """Drops everything, but only in development, on this machine, in a database named *_demo or *_test."""
    s, url = get_settings(), engine().url
    if s.production or url.host not in ("localhost", "127.0.0.1", "db") or not (url.database or "").endswith(("_demo", "_test")):
        raise SystemExit(f"Refusing to reset '{url.database}' on {url.host}: not an isolated demo database.")
    with engine().begin() as c:
        c.execute(text("drop schema public cascade"))
        c.execute(text("create schema public"))
    engine().dispose()
    migrate()


def set_password(user, password):
    s = get_settings()
    if s.production and not s.passwords:
        raise SystemExit("Passwords are only used with HIVESCALE_AUTH_MODE=password")
    if len(password) < 12:
        raise SystemExit("Use at least 12 characters")
    user.password_hash = hash_password(password)


def ask_password() -> str:
    import getpass
    first = getpass.getpass("New password, at least 12 characters (not shown): ")
    if first != getpass.getpass("The same again: "):
        raise SystemExit("The two passwords differ. Nothing was changed.")
    return first


def create_org(db, name, email, person):
    email = email.lower()
    user = db.scalar(select(User).where(User.email == email)) or User(email=email, display_name=person)
    if password := os.environ.get("HIVESCALE_OWNER_PASSWORD"):  # set by `dev.py trial`
        set_password(user, password)
    org = Organization(name=name)
    db.add_all([user, org])
    db.flush()
    db.add(Membership(user_id=user.id, org_id=org.id, role="owner"))
    return f"Created {org.id}. The owner signs in with the verified address {email}."


def serial_line(device_id, password, code, broker, ca) -> str:
    """What firmware/HiveScaleCloud expects once over USB."""
    host, port = broker.rsplit(":", 1)
    if "BEGIN CERTIFICATE" not in ca or len(ca) >= 2400 or len(host) >= 96:
        raise SystemExit("The CA file must hold one PEM certificate shorter than 2400 characters")
    return "HIVESCALE " + json.dumps({"device_id": device_id, "mqtt_password": password, "setup_code": code, "host": host,
                                      "port": int(port), "ca": ca}) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(prog="hivescale")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="apply database migrations")
    a = sub.add_parser("provision-device", help="create a board identity and print its secrets once")
    a.add_argument("device_id")
    a.add_argument("--serial-file", type=Path, help="write the USB line for the board here, - for the screen, instead of showing the MQTT password")
    a.add_argument("--replace", action="store_true", help="new secrets for an existing board. The old ones stop working")
    a.add_argument("--broker", metavar="HOST:PORT", help="broker address stored on the board (with --serial-file)")
    a.add_argument("--ca", type=Path, help="PEM file of the CA that signs the broker certificate (with --serial-file). Not needed for *.emqxsl.com")
    sub.add_parser("service-credential", help="store the worker's broker credential from HIVESCALE_MQTT_PASSWORD")
    a = sub.add_parser("create-org", help="create an organization with its first owner")
    for name in ("--name", "--owner-email", "--owner-name"):
        a.add_argument(name, required=True)
    a = sub.add_parser("set-password", help="set the sign-in password of a person, asked for without showing it")
    a.add_argument("email")
    sub.add_parser("reset-demo", help="empty the isolated local demo database")
    a = sub.add_parser("seed-demo", help="create two synthetic organizations and 21 scales")
    a.add_argument("--days", type=int, default=14)
    a = sub.add_parser("validate-scale", help="compare readings with reference masses from a CSV file")
    a.add_argument("device_id")
    a.add_argument("csv", type=Path)
    args = p.parse_args(argv)
    if not get_settings().database_url:
        raise SystemExit("HIVESCALE_DATABASE_URL is required")
    if args.cmd == "migrate":
        return migrate()
    if args.cmd == "reset-demo":
        return reset_demo()
    if args.cmd == "seed-demo":
        from .demo import seed
        return seed(args.days)
    with new_session() as db:
        if args.cmd == "provision-device":
            if not re.fullmatch(r"HS-[0-9A-Z]{4,16}", args.device_id):
                raise SystemExit("Device ids look like HS-0007")
            if bool(db.get(Device, args.device_id)) != args.replace:
                raise SystemExit("There is no such device" if args.replace else "This device already exists. --replace gives it new secrets")
            if args.broker and args.broker.split(":")[0].endswith(".emqxsl.com"):
                args.ca = args.ca or EMQX_CLOUD_CA
            if args.serial_file and not (args.broker and args.ca and re.fullmatch(r"[^:]+:\d+", args.broker)):
                raise SystemExit("--serial-file needs --broker HOST:PORT and --ca FILE")
            password, code = provision(db, args.device_id)
            screen = str(args.serial_file) == "-"
            print(f"QR text:        HIVESCALE:1:{args.device_id}\n"
                  f"Setup code:     {code}   (separate protected label)\n"
                  + (f"USB line:       {'below' if screen else args.serial_file}   (send it to the board, then delete it)" if args.serial_file
                     else f"MQTT password:  {password}   (write to the board, then discard)"))
            if args.serial_file:
                line = serial_line(args.device_id, password, code, args.broker, args.ca.read_text())
                print(line) if screen else args.serial_file.write_text(line, "utf-8")
        elif args.cmd == "validate-scale":
            from . import validation
            print(json.dumps(validation.report(db, args.device_id, validation.load(args.csv)), indent=2))
        elif args.cmd == "set-password":
            user = db.scalar(select(User).where(User.email == args.email.lower())) or SystemExit("No person with this address")
            if isinstance(user, SystemExit):
                raise user
            set_password(user, os.environ.get("HIVESCALE_OWNER_PASSWORD") or ask_password())
            print(f"Password set for {user.email}.")
        elif args.cmd == "service-credential":
            service_credential(db)
        elif args.cmd == "create-org":
            print(create_org(db, args.name, args.owner_email, args.owner_name))
        db.commit()


if __name__ == "__main__":
    main()
