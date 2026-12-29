"""Run numbered checks for all four syntax and simulator combinations in one process."""
from collections.abc import Callable
from itertools import product
from typing import Literal

from .errors import Error
from .model import Vendor
from .session import Session

VENDORS = ("cisco", "huawei")


def require(condition: bool) -> None:
    if not condition:
        raise Error("E6001")


def deny(session: Session, command: str, code: str) -> None:
    before = session.device.snapshot()
    trace = list(session.device.trace)
    try:
        session.run(command)
    except Error as exc:
        if exc.d.error_code != code:
            raise
    else:
        raise Error("E6001")
    require(session.device.snapshot() == before and session.device.trace == trace and session.pending is None)


def sweep(first: int, last: int, *, limit: int, key: Literal["vlan", "case", "prefix", "step"],
          exercise: Callable[[int, Vendor, Vendor], None], quiet: bool) -> dict:
    label = {"vlan": "VLAN", "case": "Trunk", "prefix": "IPv4", "step": "Recovery"}[key]
    lower = 0 if key == "prefix" else 1
    if not lower <= first <= last <= limit:
        raise Error("E1003")
    total = (last - first + 1) * len(VENDORS) ** 2
    result = {"first": first, "last": last, "expected": total, "passed": 0, "failure": None}
    for number in range(first, last + 1):
        for syntax, target in product(VENDORS, repeat=2):
            try:
                exercise(number, syntax, target)
            except Error as exc:
                code = exc.d.error_code
            except Exception:  # noqa: BLE001 - Keep exception details out of the report.
                code = "E9000"
            else:
                result["passed"] += 1
                continue
            result["failure"] = {key: number, "syntax": syntax, "target": target, "error_code": code}
            return result
        if not quiet and (number - first + 1) % 50 == 0 and number < last:
            print(f"  {label} {first}–{number}   {result['passed']}/{total}", flush=True)
    return result
