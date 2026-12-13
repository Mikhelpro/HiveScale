"""Local development without Docker.

  python tools/dev.py setup    install packages, build the dashboard, create .env, a local CA and a PostgreSQL cluster
  python tools/dev.py env      only create .env, which is all Docker Compose needs
  python tools/dev.py reset    rebuild the isolated demo database
  python tools/dev.py up       run database, broker, worker, API and simulator until Ctrl+C
  python tools/dev.py down     stop a running `up` from another terminal
  python tools/dev.py trial    prepare a separate, empty database for real scales on your own network
  python tools/dev.py scale ID create the identity of one real scale for the trial (--replace gives it a new one)
  python tools/dev.py up --trial   run the trial: reachable from phones and boards on this network, no simulator
  python tools/dev.py online ARGS  run `hivescale ARGS` against the online database. Asks for its external address
  python tools/dev.py drill    back up the demo database, restore it into a scratch database and compare
  python tools/dev.py test     run the automated checks
"""
import argparse
import datetime as dt
import getpass
import ipaddress
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
ENV = ROOT / ".env"
STOP = LOCAL / "stop"
WIN = os.name == "nt"
PY = ROOT / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
PG_PORT, MQTT_PORT, API_PORT = 55432, 58883, 8000


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def pg(name: str) -> str:
    """PG_BIN, then PATH, then common folders. Nothing is installed and no existing server is touched."""
    exe = name + (".exe" if WIN else "")
    spots = [Path(os.environ["PG_BIN"])] if os.environ.get("PG_BIN") else []
    if found := shutil.which(name):
        spots.append(Path(found).parent)
    if WIN:
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        spots += sorted(pf.glob("PostgreSQL/*/bin"), reverse=True) + sorted(pf.glob("Odoo*/PostgreSQL/bin"), reverse=True)
    else:
        spots += sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)
    for s in spots:
        if (s / exe).exists():
            return str(s / exe)
    sys.exit(f"{name} was not found. Set PG_BIN to a PostgreSQL 12+ bin folder, or use docker compose.")


def load_env() -> dict:
    env = dict(os.environ)
    for line in ENV.read_text("utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env.setdefault(k, v)
    return env


def certificates(folder: Path, hosts=("localhost",)):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = dt.datetime.now(dt.timezone.utc)
    pem, ca_name = serialization.Encoding.PEM, "HiveScale local CA"
    # This computer keeps its CA, so boards still trust the broker after its address changed.
    kept = folder / "ca.key" if folder == LOCAL else None
    known = bool(kept and kept.exists())
    ca_key = serialization.load_pem_private_key(kept.read_bytes(), None) if known else ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def build(subject, public, is_ca):
        return (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(ca_name)).public_key(public)
                .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
                .not_valid_after(now + dt.timedelta(days=825))
                .add_extension(x509.BasicConstraints(is_ca, 0 if is_ca else None), True)
                .add_extension(x509.KeyUsage(not is_ca, False, False, False, False, is_ca, is_ca, False, False), True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False))

    # An address is listed as a DNS name too: the TLS library on the board compares only those.
    san = [x509.DNSName(h) for h in hosts] + [x509.IPAddress(ipaddress.ip_address(h)) for h in ("127.0.0.1", *hosts) if h[0].isdigit()]
    ca = build(ca_name, ca_key.public_key(), True).sign(ca_key, hashes.SHA256())
    cert = (build(hosts[0], key.public_key(), False).add_extension(x509.SubjectAlternativeName(san), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False).sign(ca_key, hashes.SHA256()))
    folder.mkdir(parents=True, exist_ok=True)
    if not known:
        (folder / "ca.crt").write_bytes(ca.public_bytes(pem))
        if kept:
            kept.write_bytes(ca_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (folder / "broker.crt").write_bytes(cert.public_bytes(pem))
    (folder / "broker.key").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def pg_running() -> bool:
    return subprocess.run([pg("pg_ctl"), "-D", str(LOCAL / "pg"), "status"], capture_output=True).returncode == 0


def start_pg():
    if not pg_running():
        run(pg("pg_ctl"), "-D", LOCAL / "pg", "-l", LOCAL / "pg.log", "-w", "start",
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # the server must not keep our pipes


def stop_pg():
    if pg_running():
        run(pg("pg_ctl"), "-D", LOCAL / "pg", "-m", "fast", "stop", stdout=subprocess.DEVNULL)


def setup():
    if not PY.exists():
        run(sys.executable, "-m", "venv", ROOT / ".venv")
    pip = (PY, "-m", "pip", "install", "-q", "--disable-pip-version-check")
    run(*pip, "-r", ROOT / "requirements.lock")
    run(*pip, "--no-deps", "-e", ROOT)
    npm = shutil.which("npm") or sys.exit("Node.js 20 or newer is required")
    for folder in ("tools/broker", "apps/web"):
        run(npm, "ci", "--no-audit", "--no-fund", cwd=ROOT / folder)
    run(npm, "run", "build", cwd=ROOT / "apps" / "web")
    run(PY, __file__, "init")


def write_env():
    """Random secrets for this computer. An existing file keeps its values."""
    if not ENV.exists():
        db, mqtt, demo = (secrets.token_urlsafe(24) for _ in range(3))
        ENV.write_text(f"""# Generated by tools/dev.py for this computer only. Never commit it or reuse it in production.
HIVESCALE_ENV=development
HIVESCALE_AUTH_MODE=local
HIVESCALE_DATABASE_URL=postgresql://hivescale:{db}@127.0.0.1:{PG_PORT}/hivescale_demo
HIVESCALE_PUBLIC_URL=http://localhost:{API_PORT}
HIVESCALE_MQTT_HOST=localhost
HIVESCALE_MQTT_PORT={MQTT_PORT}
HIVESCALE_MQTT_CA_FILE={(LOCAL / 'ca.crt').as_posix()}
HIVESCALE_MQTT_PASSWORD={mqtt}
HIVESCALE_DEMO_PASSWORD={demo}
POSTGRES_PASSWORD={db}
""", "utf-8")
    elif "POSTGRES_PASSWORD" not in (text := ENV.read_text("utf-8")):
        with open(ENV, "a", encoding="utf-8") as f:
            f.write(f"POSTGRES_PASSWORD={text.split('postgresql://hivescale:')[1].split('@')[0]}\n")


def init():
    LOCAL.mkdir(exist_ok=True)
    write_env()
    if not (LOCAL / "ca.crt").exists():
        certificates(LOCAL)
    if not (LOCAL / "pg" / "PG_VERSION").exists():
        password = load_env()["HIVESCALE_DATABASE_URL"].split(":")[2].split("@")[0]
        pwfile = LOCAL / "pw.tmp"
        pwfile.write_text(password)
        try:
            run(pg("initdb"), "-D", LOCAL / "pg", "-U", "hivescale", "-A", "scram-sha-256", f"--pwfile={pwfile}",
                "-E", "UTF8", "--locale=C", stdout=subprocess.DEVNULL)
        finally:
            pwfile.unlink()
        with open(LOCAL / "pg" / "postgresql.conf", "a") as f:
            f.write(f"\nport = {PG_PORT}\nlisten_addresses = '127.0.0.1'\nshared_buffers = 64MB\n"
                    "max_wal_size = 256MB\nmax_connections = 40\n")
        start_pg()
        env = {**os.environ, "PGPASSWORD": password}
        for name in ("hivescale_demo", "hivescale_test"):
            run(pg("createdb"), "-h", "127.0.0.1", "-p", PG_PORT, "-U", "hivescale", name, env=env)
    print("Ready. Next: python tools/dev.py reset, then python tools/dev.py up")


def reset(days):
    start_pg()
    env = load_env()
    run(PY, "-m", "hivescale.cli", "reset-demo", env=env)
    run(PY, "-m", "hivescale.cli", "seed-demo", "--days", days, env=env)


def private(ip: str) -> bool:
    """Home and office ranges only. is_private alone would also accept loopback and documentation ranges."""
    return any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def lan_address() -> str:
    """The address other devices on this network use. --address or HIVESCALE_LAN_ADDRESS chooses another one."""
    ip = os.environ.get("HIVESCALE_LAN_ADDRESS") or route_address()
    if not private(ip):
        sys.exit(f"{ip} is not a home network address, so the trial would be open to the internet. Connect this computer and the\n"
                 "scale to a Wi-Fi router, or name the right address: --address 192.168.x.x (see ipconfig).")
    return ip


def route_address() -> str:
    """Connecting a datagram socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            sys.exit("This computer has no network connection")


def trial_env() -> dict:
    """Environment of the trial. The broker certificate follows the address of this computer."""
    from cryptography import x509
    env, ip = load_env(), lan_address()
    env["HIVESCALE_DATABASE_URL"] = env["HIVESCALE_DATABASE_URL"].rsplit("/", 1)[0] + "/hivescale_trial"
    env["HIVESCALE_PUBLIC_URL"] = f"http://{ip}:{API_PORT}"
    env["HIVESCALE_MQTT_HOST"] = ip
    san = x509.load_pem_x509_certificate((LOCAL / "broker.crt").read_bytes()).extensions.get_extension_for_class(x509.SubjectAlternativeName)
    if not (LOCAL / "ca.key").exists() or ip not in san.value.get_values_for_type(x509.DNSName):
        certificates(LOCAL, ("localhost", ip))
    return env


def trial(email, farm):
    """An empty database next to the demo one. Running it again changes nothing that exists."""
    start_pg()
    env = trial_env()
    admin = {**os.environ, "PGPASSWORD": env["HIVESCALE_DATABASE_URL"].split(":")[2].split("@")[0]}
    server = ("-h", "127.0.0.1", "-p", PG_PORT, "-U", "hivescale")

    def ask(db, sql):
        return run(pg("psql"), *server, "-d", db, "-Atc", sql, env=admin, capture_output=True, text=True).stdout.strip()

    if not ask("postgres", "select 1 from pg_database where datname='hivescale_trial'"):
        run(pg("createdb"), *server, "hivescale_trial", env=admin)
    run(PY, "-m", "hivescale.cli", "migrate", env=env)
    run(PY, "-m", "hivescale.cli", "service-credential", env=env)
    if ask("hivescale_trial", "select count(*) from users") == "0":
        email = email or input("Your email address: ").strip()
        password = env.get("HIVESCALE_OWNER_PASSWORD") or getpass.getpass("Choose a password, at least 12 characters: ")
        run(PY, "-m", "hivescale.cli", "create-org", "--name", farm, "--owner-email", email, "--owner-name", email.split("@")[0],
            env={**env, "HIVESCALE_OWNER_PASSWORD": password})
    print("Ready. Next: python tools/dev.py scale HS-0001, then python tools/dev.py up --trial")


def scale(device_id, replace):
    start_pg()
    env, file = trial_env(), LOCAL / f"{device_id}.txt"
    if subprocess.run([str(PY), "-m", "hivescale.cli", "provision-device", device_id, "--serial-file", str(file), "--broker",
                       f"{lan_address()}:{MQTT_PORT}", "--ca", str(LOCAL / "ca.crt"), *(["--replace"] if replace else [])], env=env).returncode:
        sys.exit(1)
    print("Write the setup code down now. It is not shown again.")


def online(args):
    """The free host has no shell, so operator commands run here. The address is asked for and never stored."""
    if not args:
        sys.exit("Example: python tools/dev.py online create-org --name \"My apiary\" --owner-email you@example.com --owner-name You")
    url = getpass.getpass("External Database URL from Render (not shown): ").strip()
    if not url.startswith(("postgres://", "postgresql://")) or "localhost" in url or "127.0.0.1" in url:
        sys.exit("That is not an online database address.")
    env = {**os.environ, "HIVESCALE_DATABASE_URL": url, "HIVESCALE_ENV": "production", "HIVESCALE_AUTH_MODE": "password",
           "PGSSLMODE": "require"}
    sys.exit(subprocess.run([str(PY), "-m", "hivescale.cli", *args], cwd=ROOT, env=env).returncode)


def broker(env):
    return subprocess.Popen([shutil.which("node"), str(ROOT / "tools" / "broker" / "broker.mjs")], cwd=ROOT, env={
        **env, "BROKER_PORT": str(env.get("HIVESCALE_MQTT_PORT", MQTT_PORT)), "BROKER_CERT": str(LOCAL / "broker.crt"),
        "BROKER_KEY": str(LOCAL / "broker.key"), "BROKER_HOST": env.get("BROKER_HOST", "127.0.0.1")})


def up(simulate, real=False):
    start_pg()
    env = trial_env() if real else load_env()
    bind = lan_address() if real else "127.0.0.1"  # only the home network address, never every interface
    env["BROKER_HOST"] = bind
    procs = {}

    def start(name, *args):
        procs[name] = subprocess.Popen([str(PY), *args], cwd=ROOT, env=env)

    try:
        procs["broker"] = broker(env)
        time.sleep(2)
        start("worker", "-m", "hivescale_worker.main")
        start("api", "-m", "uvicorn", "hivescale.main:create_app", "--factory", "--host", bind, "--port", str(API_PORT),
              "--no-access-log")
        if simulate and not real:
            start("simulator", "-m", "hivescale_sim.main")
        if real:
            print(f"\nOpen on this computer or on a phone in the same Wi-Fi   {env['HIVESCALE_PUBLIC_URL']}\n"
                  f"Boards connect to   {lan_address()}:{MQTT_PORT}\nUse a trusted network only. Stop with Ctrl+C.\n", flush=True)
        else:
            print(f"\nDashboard  http://localhost:{API_PORT}\nAPI docs   http://localhost:{API_PORT}/api/docs\n"
              f"Health     http://localhost:{API_PORT}/readyz\n"
              "Sign in as owner@addis.example with HIVESCALE_DEMO_PASSWORD from .env\n", flush=True)
        STOP.unlink(missing_ok=True)
        while not STOP.exists():
            for name, p in procs.items():
                if p.poll() is not None:
                    raise SystemExit(f"{name} stopped with code {p.returncode}")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in reversed(procs.values()):
            if p.poll() is None:
                p.terminate()
                p.wait(15)
        stop_pg()
        STOP.unlink(missing_ok=True)


def down():
    """Ask a running `up` to stop, then make sure the database is stopped too."""
    STOP.touch()
    for _ in range(40):
        if not STOP.exists():
            return
        time.sleep(0.5)
    STOP.unlink(missing_ok=True)
    stop_pg()


def drill():
    """Proves that a backup can be restored. The scratch database is removed afterwards."""
    from urllib.parse import urlsplit
    start_pg()
    url = load_env()["HIVESCALE_DATABASE_URL"]
    u = urlsplit(url)
    env = {**os.environ, "PGPASSWORD": u.password, "PGHOST": u.hostname, "PGPORT": str(u.port), "PGUSER": u.username}
    file, scratch = LOCAL / "drill.dump", "hivescale_drill"
    tables = "select relname from pg_class where relkind='r' and relnamespace='public'::regnamespace order by 1"

    def ask(db, sql):
        return run(pg("psql"), "-d", db, "-Atc", sql, env=env, capture_output=True, text=True).stdout.split()

    run(pg("dropdb"), "--if-exists", scratch, env=env, stderr=subprocess.DEVNULL)
    try:
        # One snapshot for both the counts and the dump would need a held transaction, so stop writers first.
        names = ask(u.path[1:], tables)
        count = "select " + "||' '||".join(f"(select count(*) from {n})" for n in names)
        before = ask(u.path[1:], count)
        run(pg("pg_dump"), "-Fc", "--no-owner", "-f", file, u.path[1:], env=env)
        run(pg("createdb"), scratch, env=env)
        run(pg("pg_restore"), "--exit-on-error", "--no-owner", "-d", scratch, file, env=env)
        after = ask(scratch, count)
        if before != after:
            sys.exit("Restored row counts differ. Stop `up` first, so nothing writes during the drill.")
        print(f"Restored {len(names)} tables and {sum(map(int, after))} rows from a {file.stat().st_size / 1e6:.1f} MB backup. All counts match.")
    finally:
        run(pg("dropdb"), "--if-exists", scratch, env=env, stderr=subprocess.DEVNULL)
        file.unlink(missing_ok=True)


def test(extra):
    start_pg()
    run(PY, "-X", "utf8", ROOT / "verify_bundle.py")
    run(shutil.which("node"), "testdebug.cjs", cwd=ROOT / "baseline")
    sys.exit(subprocess.run([str(PY), "-m", "pytest", *extra], cwd=ROOT, env=load_env()).returncode)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["setup", "env", "certs", "init", "reset", "up", "down", "trial", "scale", "online", "drill", "test"])
    p.add_argument("id", nargs="?", help="scale id such as HS-0001 (scale)")
    p.add_argument("--trial", action="store_true", help="real scales on this network (up)")
    p.add_argument("--replace", action="store_true", help="new secrets for an existing scale (scale)")
    p.add_argument("--email", help="owner address (trial)")
    p.add_argument("--farm", default="My apiary", help="organization name (trial)")
    p.add_argument("--days", default="14", help="days of synthetic history (reset)")
    p.add_argument("--no-sim", action="store_true", help="start without the simulator (up)")
    p.add_argument("--out", type=Path, default=LOCAL, help="folder for the local CA and broker certificate (certs)")
    p.add_argument("--host", action="append", help="name in the broker certificate (certs), may be repeated")
    p.add_argument("--address", help="home network address of this computer, if the wrong one is found (trial, scale, up --trial)")
    if sys.argv[1:2] == ["online"]:  # everything after it belongs to the hivescale command
        online(sys.argv[2:])
    a, extra = p.parse_known_args()
    if a.address:
        os.environ["HIVESCALE_LAN_ADDRESS"] = a.address
    {"setup": setup, "env": write_env, "certs": lambda: certificates(a.out, a.host or ("localhost",)), "init": init, "reset": lambda: reset(a.days), "up": lambda: up(not a.no_sim, a.trial),
     "trial": lambda: trial(a.email, a.farm), "scale": lambda: scale(a.id or p.error("give a scale id"), a.replace), "down": down, "drill": drill,
     "test": lambda: test(extra)}[a.cmd]()
