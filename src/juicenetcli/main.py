"""Command-line entry points for JuiceNetCLI."""
import argparse
import json
import os
import stat
import sys
from contextlib import ExitStack
from pathlib import Path

from . import __version__
from .audit import Journal
from .check import recovery_demo, run_checks
from .errors import Error
from .model import SYNTAX
from .query_report import LiveReport
from .session import Session
from .simulator import FAULTS, Simulator
from .start import run_demo, start
from .terminal import is_console, shell
from .trunk_check import TOTAL as TRUNK_CASES
from .vlan_check import FAILURE_STEPS

BRAND = f"JuiceNetCLI {__version__}   /   Different Vendors. One Language.\nDeveloped by DDjuice"


class _SingleInput(argparse.Action):
    """Reject duplicates before a later value can silently replace the first one."""

    kind: str

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{self.option_strings[0]} accepts only one {self.kind}")
        setattr(namespace, self.dest, values)


class _SingleOption(_SingleInput):
    kind = "value"


class _SinglePath(_SingleInput):
    kind = "file"


class _SingleRange(_SingleInput):
    kind = "range"


def arguments() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="jncli", description=BRAND)
    root.add_argument("--version", action="version", version="JuiceNetCLI " + __version__)
    root.add_argument("--no-banner", action="store_true")
    sub = root.add_subparsers(dest="action", required=True)
    menu = sub.add_parser("start", help="Open offline demos, practice and Huawei eNSP file checks")
    menu.add_argument("--lang", choices=("zh", "en"), default="zh")
    opening = sub.add_parser("open", allow_abbrev=False,
                             help="Choose a read-only eNSP or SSH destination in an interactive terminal")
    opening.add_argument("--lang", choices=("zh", "en"), default="zh")
    opening.add_argument("--ephemeral", action="store_true", help="Keep SSH audit in memory only")
    check = sub.add_parser("check", help="Run offline checks for this simulator installation")
    check.add_argument("--lang", choices=("zh", "en"), default="zh")
    check.add_argument("--json", action="store_true", help="Print a machine-readable summary")
    check.add_argument("--vlan-range", type=int, nargs=2, action=_SingleRange, metavar=("FIRST", "LAST"),
                       help="Also exercise each VLAN in the inclusive range, 1 to 4094")
    check.add_argument("--failure-range", type=int, nargs=2, action=_SingleRange, metavar=("FIRST", "LAST"),
                       help=f"Reject each VLAN batch step in a simulation, 1 to {FAILURE_STEPS}")
    check.add_argument("--route-range", type=int, nargs=2, action=_SingleRange, metavar=("FIRST", "LAST"),
                       help="Check IPv4 route destination prefix lengths, 0 to 32 inclusive")
    check.add_argument("--trunk-range", type=int, nargs=2, action=_SingleRange, metavar=("FIRST", "LAST"),
                       help=f"Check numbered Trunk transitions, 1 to {TRUNK_CASES}")
    doctor = sub.add_parser("doctor", help="Check installed versions and run offline simulator checks")
    doctor.add_argument("--lang", choices=("zh", "en"), default="zh")
    doctor.add_argument("--json", action="store_true", help="Print a machine-readable report")
    doctor.add_argument("--require-metadata", action="store_true", help="Fail if no package record is visible")
    exercise = sub.add_parser("practice", help="Practice an access-port change or a trunk preview step by step")
    exercise.add_argument("--lesson", choices=("access", "trunk"), default="access")
    exercise.add_argument("--vendor", choices=("cisco", "huawei"), action=_SingleOption,
                          help="Target simulator (default: huawei)")
    exercise.add_argument("--lang", choices=("zh", "en"), default="zh")
    recovery = sub.add_parser("recovery-demo", help="Watch a simulated partial change recover and verify")
    recovery.add_argument("--lang", choices=("zh", "en"), default="zh")
    demo = sub.add_parser("demo", help="Run a self-contained, in-memory cross-vendor lab")
    demo.add_argument("--vendor", choices=("cisco", "huawei"), action=_SingleOption,
                      help="Target simulator (default: huawei)")
    demo.add_argument("--lang", choices=("zh", "en"), default="zh")
    demo.add_argument("--simple", action="store_true", help="Explain each step and restore the entire lab")
    demo_check = sub.add_parser("preflight-demo", help="Preview and fix one script on two offline simulators")
    demo_check.add_argument("--lang", choices=("zh", "en"), default="zh")
    example = sub.add_parser("compare-demo", help="See why two scripts agree on only one simulator")
    example.add_argument("--lang", choices=("zh", "en"), default="zh")
    compare = sub.add_parser("compare", help="Compare the final simulated configurations of two scripts")
    compare.add_argument("--vendor", choices=("cisco", "huawei", "both"), action=_SingleOption, required=True,
                         help="One simulator or both JN-SIM-4 targets with matching lab port numbers")
    compare.add_argument("--cisco-file", type=Path, required=True, action="append", help="One Cisco IOS script")
    compare.add_argument("--huawei-file", type=Path, required=True, action="append", help="One Huawei VRP script")
    compare.add_argument("--trunk", action="store_true", help="Start both simulations with the trunk fixture")
    compare.add_argument("--dry-run", action="store_true", help="Compare cumulative previews")
    compare.add_argument("--explain", action="store_true", help="Locate the last changes to differing fields")
    compare.add_argument("--require-change", action="store_true", help="Fail if both end at the initial state")
    compare.add_argument("--lang", choices=("zh", "en"), default="zh")
    compare.add_argument("--json", action="store_true", help="Print counts and fields without user input")
    preflight = sub.add_parser("preflight", help="Check independent scripts in disposable offline simulators")
    preflight.add_argument("--vendor", choices=("cisco", "huawei", "both"), action=_SingleOption, required=True,
                           help="Run on one simulator or both JN-SIM-4 targets with an explicit --syntax")
    preflight.add_argument("--syntax", choices=("cisco", "huawei", "native"), action=_SingleOption)
    preflight.add_argument("--file", type=Path, required=True, nargs="+", action="extend",
                           help="1 to 32 UTF-8 scripts in total, repeatable")
    preflight.add_argument("--trunk", action="store_true", help="Use the preconfigured trunk fixture")
    preflight.add_argument("--dry-run", action="store_true", help="Check cumulative previews only")
    preflight.add_argument("--require-change", action="store_true", help="Require a net change in every script")
    preflight.add_argument("--explain", action="store_true", help="Explain change types, risks and undo origins")
    preflight.add_argument("--lang", choices=("zh", "en"), default="zh")
    preflight.add_argument("--json", action="store_true", help="Output counts and diagnostics without input text")
    live = sub.add_parser("ensp-connect", allow_abbrev=False,
                          help="Operate a running local Huawei eNSP node on Windows with read-only queries")
    live.add_argument("project", type=Path, help="Trusted local .topo for the running project")
    live.add_argument("--node", required=True, action=_SingleOption, help="Node label in that project")
    live.add_argument("--syntax", choices=("cisco", "huawei"), action=_SingleOption,
                      help="Restrict input to one syntax. The default accepts either syntax")
    live.add_argument("-c", "--command", action="append",
                      help='Repeatable version or IP summary query, e.g. "sh ver" or "sh ip int br". '
                           'Omit for interactive input')
    live.add_argument("--lang", choices=("zh", "en"), default="zh")
    topology = sub.add_parser("ensp-topology", help="Inspect nodes and wired links in a local eNSP project")
    topology.add_argument("file", type=Path, help="Local .topo file, read without opening eNSP")
    topology.add_argument("--lang", choices=("zh", "en"), default="zh")
    topology.add_argument("--json", action="store_true", help="Print the offline inventory as JSON")
    ensp = sub.add_parser("ensp-check", help="Compare two saved Huawei console exchanges with a lab reference")
    ensp.add_argument("directory", type=Path, help="Folder with the three sanitized Huawei lab files")
    ensp.add_argument("--paged-brief", action="store_true",
                      help="Use huawei-paged.txt instead of huawei-brief.txt and verify the page breaks")
    ensp.add_argument("--lang", choices=("zh", "en"), default="zh")
    ensp.add_argument("--json", action="store_true", help="Print the offline comparison report as JSON")
    query = sub.add_parser("ensp-query", allow_abbrev=False,
                           help="Answer a Cisco or Huawei query from verified local Huawei captures")
    query.add_argument("directory", type=Path, help="Folder with the three sanitized Huawei lab files")
    query.add_argument("command", help='Quoted command, e.g. "show version" or "display ip interface brief"')
    query.add_argument("--paged-brief", action="store_true", help="Read and verify huawei-paged.txt")
    query.add_argument("--lang", choices=("zh", "en"), default="zh")
    display = query.add_mutually_exclusive_group()
    display.add_argument("--json", action="store_true", help="Print the summary without device values")
    display.add_argument("--show-values", action="store_true",
                         help="Reveal verified model and release or interfaces, addresses and VPNs locally")
    suite = sub.add_parser("replay-suite", help="Check both vendors' plain and paged captures offline")
    suite.add_argument("directory", type=Path, help="Directory with the ten sanitized replay files")
    suite.add_argument("--json", action="store_true", help="Print a machine-readable offline report")
    suite.add_argument("--explain", action="store_true", help="Locate invalid references and capture differences")
    suite.add_argument("--lang", choices=("zh", "en"), default="zh")
    replay = sub.add_parser("replay", help="Check sanitized UTF-8 outputs offline and print JSON")
    replay.add_argument("--vendor", choices=("cisco", "huawei"), action=_SingleOption, required=True,
                        help="Expected vendor")
    replay.add_argument("--version-file", type=Path, action=_SinglePath, required=True, help="Version output")
    replay.add_argument("--brief-file", type=Path, action=_SinglePath, required=True, help="IP interface summary")
    replay.add_argument("--config-file", type=Path, action=_SinglePath, help="Optional sanitized configuration excerpt")
    replay.add_argument("--expect-file", type=Path, action=_SinglePath, help="Compare against an independent JSON reference")
    replay.add_argument("--paged-brief", action="store_true",
                        help="Check a saved multi-page interface summary (requires --expect-file)")
    replay.add_argument("--vrp-console", action="store_true",
                        help="Require matching Huawei user prompts around version and IP brief output")
    replay.add_argument("--explain", action="store_true",
                        help="Locate invalid references and capture differences (requires --expect-file)")
    sim = sub.add_parser("simulate", help="Stateful in-memory lab")
    sim.add_argument("--vendor", choices=("cisco", "huawei"), action=_SingleOption, required=True)
    sim.add_argument("--trunk", action="store_true", help="Preconfigure trunk port 2 and VLANs 10,20,30,40")
    sim.add_argument("--fault", choices=FAULTS)
    sim.add_argument("--read-only", action="store_true")
    sim.add_argument("--manual", action="store_true", help="Confirm every change")
    translate = sub.add_parser("translate", allow_abbrev=False,
                               help="Preview a read-only batch offline, including full device queries")
    translate.add_argument("--target", choices=("huawei", "cisco", "ensp"), action=_SingleOption, required=True,
                           help="SSH target vendor or the local Huawei eNSP console grammar")
    translate.add_argument("-c", "--command", action="append", required=True, help="Repeat for each input command")
    translate.add_argument("--syntax", choices=("cisco", "huawei", "native"), action=_SingleOption)
    translate.add_argument("--lang", choices=("zh", "en"), default="zh")
    translate.add_argument("--json", action="store_true", help="Command sequence and local action names only")
    ssh = sub.add_parser("connect", help="Authorized OpenSSH read-only connection")
    ssh.add_argument("host")
    ssh.add_argument("--target", choices=("huawei", "cisco"), action=_SingleOption,
                     help="Pin the target vendor, start in the other syntax and only probe its version")
    ssh.add_argument("-c", "--command", action="append",
                     help="Run one query and exit. Repeat for a batch. Requires --target, excludes --file")
    ssh.add_argument("-p", "--port", type=int, default=22)
    ssh.add_argument("-u", "--user")
    ssh.add_argument("--timeout", type=int, default=10)
    ssh.add_argument("--known-hosts", type=Path)
    for item in (ssh, live):
        report = item.add_mutually_exclusive_group()
        report.add_argument("--json", action="store_true",
                            help="One JSON object for -c version and IP summary queries. Includes addresses")
        report.add_argument("--verify-only", action="store_true",
                            help="Check -c queries against --expect-file without showing device values")
        report.add_argument("--stats-only", action="store_true",
                            help="JSON counts for -c IP summaries. Omits identity, interface names and addresses")
        item.add_argument("--expect-file", type=Path, action=_SinglePath,
                          help="Compare every full IP summary with a local JSON reference. Use --json or --verify-only")
    for item in (menu, opening, sim, ssh):
        terminal = item.add_mutually_exclusive_group()
        terminal.add_argument("--basic-terminal", action="store_true",
                              help="Use built-in terminal input (default on Windows)")
        terminal.add_argument("--enhanced-terminal", action="store_false", dest="basic_terminal",
                              help="Use prompt_toolkit if installed (default on other platforms)")
        item.set_defaults(basic_terminal=os.name == "nt")
    for item in (sim, ssh):
        item.add_argument("--syntax", choices=("cisco", "huawei", "native"), action=_SingleOption)
        item.add_argument("--dry-run", action="store_true")
        item.add_argument("--no-banner", action="store_true", default=argparse.SUPPRESS)
        item.add_argument("--lang", choices=("zh", "en"), default="zh")
        item.add_argument("--errors", choices=("brief", "standard", "debug"), default="standard")
        item.add_argument("--file", type=Path, action="append", help="One UTF-8 command file, fail fast")
        item.add_argument("--ephemeral", action="store_true", help="In-memory audit only")
    caps = sub.add_parser("capabilities", help="List a simulation profile")
    caps.add_argument("--vendor", choices=("huawei", "cisco"), action=_SingleOption,
                      help="Target simulator (default: huawei)")
    sub.add_parser("devices", help="Local SSH inventory").add_argument("operation", choices=["list"])
    return root


def _regular_file(stream) -> bool:
    # Windows pipes may advertise seekability. Only a real file has a finite tail to inspect.
    try:
        return stat.S_ISREG(os.fstat(stream.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not is_console(stream):
            stream.reconfigure(encoding="utf-8")
    parser = arguments()
    args = parser.parse_args(["open"] if len(sys.argv) == 1 and is_console(sys.stdin) else None)
    initial = ""
    if args.action == "open":
        if is_console(sys.stdin) and is_console(sys.stdout):
            from .launch import choose

            try:
                launch = choose(args.lang, basic=args.basic_terminal, ephemeral=args.ephemeral)
            except KeyboardInterrupt:
                return 130
            except (OSError, UnicodeError):
                print(Error("E1005").d.render(args.lang, "brief"), file=sys.stderr)
                return 1
            if launch is None:
                return 0
            initial = launch.initial
            args = parser.parse_args((["--no-banner"] if args.no_banner else []) + list(launch.argv))
        else:
            # The ZIP launcher also serves legacy menu scripts. Redirects are offline-only.
            args.action = "start"
    # Apply implicit choices only after rejecting repeated explicit selections.
    if args.action in ("practice", "demo", "capabilities") and args.vendor is None:
        args.vendor = "huawei"
    if args.action in ("connect", "translate") and args.target in ("huawei", "cisco") and args.syntax is None:
        args.syntax = "cisco" if args.target == "huawei" else "huawei"
    if args.action in ("simulate", "connect", "preflight") and args.syntax is None:
        args.syntax = "native"
    if args.action == "check" and args.vlan_range and not 1 <= args.vlan_range[0] <= args.vlan_range[1] <= 4094:
        parser.error("--vlan-range requires 1 <= FIRST <= LAST <= 4094")
    if (args.action == "check" and args.failure_range
            and not 1 <= args.failure_range[0] <= args.failure_range[1] <= FAILURE_STEPS):
        parser.error(f"--failure-range requires 1 <= FIRST <= LAST <= {FAILURE_STEPS}")
    if args.action == "check" and args.route_range and not 0 <= args.route_range[0] <= args.route_range[1] <= 32:
        parser.error("--route-range requires 0 <= FIRST <= LAST <= 32")
    if (args.action == "check" and args.trunk_range
            and not 1 <= args.trunk_range[0] <= args.trunk_range[1] <= TRUNK_CASES):
        parser.error(f"--trunk-range requires 1 <= FIRST <= LAST <= {TRUNK_CASES}")
    if args.action == "replay":
        from .replay import inspect_captures

        if args.vrp_console and (args.vendor != "huawei" or args.config_file is not None):
            parser.error("--vrp-console requires --vendor huawei and cannot use --config-file")
        if args.explain and args.expect_file is None:
            parser.error("--explain requires --expect-file for replay")
        report = inspect_captures(args.vendor, args.version_file, args.brief_file, args.config_file,
                                  args.expect_file, paged_brief=args.paged_brief, vrp_console=args.vrp_console,
                                  explain=args.explain)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 1
    lang = getattr(args, "lang", "zh")
    if args.action in ("simulate", "connect") and args.file:
        if len(args.file) != 1:
            parser.error("--file accepts only one script for this command")
        args.file = args.file[0]
    commands = args.command if args.action == "connect" else None
    if commands and not args.target:
        parser.error("--command requires --target")
    if commands and args.file:
        parser.error("--command cannot be combined with --file")
    live_report = None
    if args.action in ("connect", "ensp-connect"):
        if args.expect_file and not (args.json or args.verify_only):
            parser.error("--expect-file requires --json or --verify-only")
        if args.verify_only and not args.expect_file:
            parser.error("--verify-only requires --expect-file")
        if args.json or args.verify_only or args.stats_only:
            if not args.command:
                flag = "--stats-only" if args.stats_only else "--verify-only" if args.verify_only else "--json"
                parser.error(flag + " requires --command")
            live_report = LiveReport("ssh" if args.action == "connect" else "ensp", args.expect_file,
                                     verify_only=args.verify_only, stats_only=args.stats_only, lang=lang)
    if args.action == "translate" and args.target == "ensp" and args.syntax == "native":
        parser.error("--target ensp accepts --syntax cisco or huawei, or omit --syntax to allow both")
    try:
        if args.action == "translate":
            from .translation import translate_batch

            return translate_batch(args.target, args.syntax, args.command, lang=lang, as_json=args.json)
        if commands:
            from .ssh import validate_queries
            syntax = args.target if args.syntax == "native" else args.syntax
            has_brief = validate_queries(commands, syntax, live_report)
            if live_report is not None:
                live_report.connect(args.target, has_brief)
        if (not commands and args.action in ("simulate", "connect", "start", "practice", "ensp-connect")
                and not getattr(args, "file", None)
                and hasattr(sys.stdin, "reconfigure") and not is_console(sys.stdin)):
            sys.stdin.reconfigure(encoding="utf-8-sig", errors="strict", newline=None)
        if args.action == "ensp-connect":
            from .ensp_live import run_console

            status = run_console(args.project, args.node, args.command, syntax=args.syntax, lang=lang,
                                 file_input=_regular_file(sys.stdin), report=live_report)
            return live_report.emit() if live_report is not None else status
        if args.action == "ensp-topology":
            from .topology import run_topology

            return run_topology(args.file, lang=lang, as_json=args.json)
        if args.action == "ensp-check":
            from .suite import run_ensp

            return run_ensp(args.directory, paged=args.paged_brief, lang=lang, as_json=args.json)
        if args.action == "ensp-query":
            from .ensp_query import run_query

            return run_query(args.directory, args.command, paged=args.paged_brief, lang=lang,
                             as_json=args.json, show_values=args.show_values)
        if args.action == "replay-suite":
            from .suite import run_suite

            return run_suite(args.directory, lang=lang, as_json=args.json, explain=args.explain)
        if args.action == "preflight-demo":
            from .preflight import preflight_demo

            return preflight_demo(lang)
        if args.action == "compare-demo":
            from .compare import compare_demo

            return compare_demo(lang)
        if args.action == "compare":
            from .compare import run_comparison

            if len(args.cisco_file) != 1 or len(args.huawei_file) != 1:
                parser.error("compare accepts exactly one --cisco-file and one --huawei-file")
            return run_comparison(args.vendor, args.cisco_file[0], args.huawei_file[0], trunk=args.trunk,
                                  dry_run=args.dry_run, require_change=args.require_change,
                                  as_json=args.json, lang=lang, explain=args.explain)
        if args.action == "preflight":
            from .preflight import MAX_FILES, run_preflight

            if args.vendor == "both" and args.syntax == "native":
                parser.error("preflight --vendor both requires --syntax cisco or --syntax huawei")
            if len(args.file) > MAX_FILES:
                parser.error(f"--file accepts at most {MAX_FILES} scripts")
            return run_preflight(args.file, args.vendor, args.syntax, trunk=args.trunk, dry_run=args.dry_run,
                                 lang=lang, as_json=args.json, require_change=args.require_change,
                                 explain=args.explain)
        if args.action == "doctor":
            from .doctor import run_doctor

            return run_doctor(lang, as_json=args.json, require_metadata=args.require_metadata)
        if args.action == "check":
            bounds = tuple(args.vlan_range) if args.vlan_range else None
            trunk_bounds = tuple(args.trunk_range) if args.trunk_range else None
            route_bounds = tuple(args.route_range) if args.route_range else None
            failure_bounds = tuple(args.failure_range) if args.failure_range else None
            return run_checks(lang, as_json=args.json, vlan_range=bounds, trunk_range=trunk_bounds,
                              route_range=route_bounds, failure_range=failure_bounds)
        with ExitStack() as stack:
            ephemeral = getattr(args, "ephemeral", False) or args.action in (
                "capabilities", "demo", "start", "practice", "recovery-demo")
            path = None
            if not ephemeral:
                home = os.environ.get("JNCLI_HOME")
                path = (Path(home) if home else Path.home() / ".juicenetcli") / "audit.sqlite3"
            log = Journal(path)
            stack.callback(log.close)
            if args.action == "devices":
                print(log.devices())
                return 0
            if args.action == "capabilities":
                print(Session(Simulator(args.vendor), journal=log).run(":capabilities"))
                return 0
            if args.action == "practice":
                from .practice import practice

                return 0 if practice(args.vendor, lang, log, file_input=_regular_file(sys.stdin),
                                     trunk=args.lesson == "trunk") else 1
            if args.action == "recovery-demo":
                return recovery_demo(lang, log)
            if args.action == "demo":
                return run_demo(args.vendor, lang, log, simple=args.simple)
            if args.action == "start":
                return start(lang, log, basic=args.basic_terminal, file_input=_regular_file(sys.stdin),
                             initial=initial)
            stream = stack.enter_context(args.file.open(encoding="utf-8-sig")) if args.file else sys.stdin
            if not args.no_banner and not commands:
                print(BRAND + "\n")
            if args.action == "simulate":
                device = Simulator(args.vendor, args.fault or "", not args.read_only, args.trunk)
            else:
                from .ssh import OpenSSH, Remote
                transport = OpenSSH(args.host, args.port, args.user, args.timeout, args.known_hosts)
                try:
                    device = Remote(transport, target=args.target, reuse_version_probe=bool(commands))
                except Error as exc:
                    exc.d.destination = transport.destination
                    exc.d.source_syntax = SYNTAX.get(args.syntax, "native")
                    exc.d.current_view = "connect"
                    exc.d.target_vendor = exc.d.target_vendor or "UNKNOWN"
                    exc.d.target_model = exc.d.target_model or "UNKNOWN"
                    raise
                log.register(transport.destination, device.profile.vendor)
                if live_report is not None:
                    profile = device.profile
                    live_report.identity(profile.vendor, profile.model, profile.os_version,
                                         profile.vrp_software_version)
            session = Session(device, args.syntax, dry_run=args.dry_run, manual=getattr(args, "manual", False),
                              lang=lang, journal=log, live_report=live_report,
                              strict_queries=bool(commands) or args.file is not None or not is_console(stream))
            session.errors = args.errors
            if commands:
                for number, command in enumerate(commands, 1):
                    if live_report is not None:
                        live_report.query(number)
                    try:
                        result = session.run(command)
                    except Error:
                        if live_report is None:
                            print(f"-c {number}", file=sys.stderr)
                        raise
                    if result and live_report is None:
                        print(result, flush=True)
            else:
                return shell(session, stream, basic=args.basic_terminal,
                             file_input=_regular_file(stream))
        return live_report.emit() if live_report is not None else 0
    except Error as exc:
        if live_report is not None:
            return live_report.emit(exc.d.error_code)
        print(exc.d.render(lang, getattr(args, "errors", "standard")), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as exc:
        if live_report is not None:
            return live_report.emit("E1005")
        err = Error("E1005", type(exc).__name__, hints=("检查路径、权限和文件编码",))
        print(err.d.render(lang, getattr(args, "errors", "standard")), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - Keep unexpected tracebacks and device data off the terminal.
        if live_report is not None:
            return live_report.emit("E9000")
        err = Error("E9000", type(exc).__name__)
        err.d.configuration_state, err.d.rollback_state = "unknown", "unconfirmed"
        print(err.d.render(lang), file=sys.stderr)
        return 1
