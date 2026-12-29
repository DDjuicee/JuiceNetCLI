"""Run numbered checks for all four syntax and simulator combinations in one process."""
from collections.abc import Callable
from itertools import product
from typing import Literal

from .errors import Error
from .model import Vendor

VENDORS = ("cisco", "huawei")


def sweep(first: int, last: int, *, limit: int, key: Literal["vlan", "case"],
          exercise: Callable[[int, Vendor, Vendor], None], quiet: bool) -> dict:
    label = "VLAN" if key == "vlan" else "Trunk"
    if not 1 <= first <= last <= limit:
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
