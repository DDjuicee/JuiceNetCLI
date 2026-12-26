"""Command-line entry points for JuiceNetCLI."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import sys

from . import __version__
from .audit import Journal
from .errors import Error
from .model import SYNTAX
from .session import Session
from .simulator import Simulator, FAULTS
from .terminal import shell

BRAND = f"JuiceNetCLI {__version__}   /   Different Vendors. One Language.\nDeveloped by DDjuice"


def arguments() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="jncli", description=BRAND)
    root.add_argument("--version", action="version", version="JuiceNetCLI " + __version__)
    root.add_argument("--no-banner", action="store_true")
    sub = root.add_subparsers(dest="action", required=True)
    sim = sub.add_parser("simulate", help="Stateful in-memory lab")
    sim.add_argument("--vendor", choices=("cisco", "huawei"), required=True)
    sim.add_argument("--trunk", action="store_true", help="Preconfigure trunk port 2 and VLANs 10,20,30,40")
    sim.add_argument("--fault", choices=FAULTS)
    sim.add_argument("--read-only", action="store_true")
    sim.add_argument("--manual", action="store_true", help="Confirm every change")
    ssh = sub.add_parser("connect", help="Authorized OpenSSH read-only connection")
    ssh.add_argument("host")
    ssh.add_argument("-p", "--port", type=int, default=22)
    ssh.add_argument("-u", "--user")
    ssh.add_argument("--timeout", type=int, default=10)
    ssh.add_argument("--known-hosts", type=Path)
    for item in (sim, ssh):
        item.add_argument("--syntax", choices=("cisco", "huawei", "native"), default="native")
        item.add_argument("--dry-run", action="store_true")
        item.add_argument("--no-banner", action="store_true", default=argparse.SUPPRESS)
        item.add_argument("--lang", choices=("zh", "en"), default="zh")
        item.add_argument("--errors", choices=("brief", "standard", "debug"), default="standard")
        item.add_argument("--file", type=Path, help="UTF-8 command file, fail fast")
        item.add_argument("--ephemeral", action="store_true", help="In-memory audit only")
    caps = sub.add_parser("capabilities", help="List a simulation profile")
    caps.add_argument("--vendor", choices=("huawei", "cisco"), default="huawei")
    sub.add_parser("devices", help="Local SSH inventory").add_argument("operation", choices=["list"])
    return root


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    args = arguments().parse_args()
    lang = getattr(args, "lang", "zh")
    path = Path(os.environ.get("JNCLI_HOME", Path.home() / ".juicenetcli")) / "audit.sqlite3"
    try:
        with ExitStack() as stack:
            ephemeral = getattr(args, "ephemeral", False) or args.action == "capabilities"
            log = Journal(None if ephemeral else path)
            stack.callback(log.close)
            if args.action == "devices":
                print(log.devices())
                return 0
            if args.action == "capabilities":
                print(Session(Simulator(args.vendor), journal=log).run(":capabilities"))
                return 0
            stream = stack.enter_context(args.file.open(encoding="utf-8-sig")) if args.file else sys.stdin
            if not args.no_banner:
                print(BRAND + "\n")
            if args.action == "simulate":
                device = Simulator(args.vendor, args.fault or "", not args.read_only, args.trunk)
            else:
                from .ssh import OpenSSH, Remote
                device = Remote(OpenSSH(args.host, args.port, args.user, args.timeout, args.known_hosts))
                log.register(f"{args.host}:{args.port}", device.profile.vendor)
            session = Session(device, args.syntax, dry_run=args.dry_run, manual=getattr(args, "manual", False),
                              lang=lang, journal=log)
            session.errors = args.errors
            return shell(session, stream)
    except Error as exc:
        if args.action == "connect" and not exc.d.source_syntax:
            syntax = getattr(args, "syntax", "native")
            exc.d.source_syntax = SYNTAX.get(syntax, "native")
            exc.d.current_view = exc.d.current_view or "connect"
            exc.d.target_model = exc.d.target_model or args.host
            if getattr(args, "port", 22) != 22 and args.host not in exc.d.root_cause:
                exc.d.root_cause = f"{args.host}:{args.port}"
        print(exc.d.render(lang, getattr(args, "errors", "standard")), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as exc:
        err = Error("E1005", type(exc).__name__, hints=("检查路径、权限和文件编码",))
        print(err.d.render(lang, getattr(args, "errors", "standard")), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        err = Error("E9000", type(exc).__name__)
        err.d.configuration_state, err.d.rollback_state = "unknown", "unconfirmed"
        print(err.d.render(lang), file=sys.stderr)
        return 1
