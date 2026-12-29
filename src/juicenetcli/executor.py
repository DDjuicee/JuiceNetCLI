"""Verified in-memory transactions and guarded compensation, never blind restore."""
from __future__ import annotations

from contextlib import AbstractContextManager, ExitStack
from dataclasses import replace
from threading import RLock
from typing import Protocol

from .errors import Error, clean
from .model import Plan, Profile, State, Support
from .planner import plan_change


class Device(Protocol):
    profile: Profile
    view: str
    simulation: bool
    connected: bool

    def snapshot(self) -> State: ...


class Writable(Device, Protocol):
    lock: RLock

    def batch(self, steps: int) -> AbstractContextManager[None]: ...
    def start(self, scope: str) -> None: ...
    def execute(self, cmd: str, *, compensating: bool = False) -> None: ...
    def finish(self) -> None: ...


def verify(device: Device, expected: State) -> None:
    if device.snapshot() != expected:
        raise Error("E6001")


def _uncertain(exc: Error) -> Error:
    exc.d.configuration_state = "unknown"
    exc.d.rollback_state = "unconfirmed"
    return exc


def _guard(device: Writable, profile: Profile, state: State, view: str) -> None:
    """Check the actual destination and the approved capabilities immediately before each send."""
    if (device.snapshot() != state or device.view != view or not device.simulation
            or not device.profile.writable or device.profile != profile):
        raise Error("E6003")


def _undo(device: Writable, plan: Plan, count: int, profile: Profile) -> None:
    for i in reversed(range(count)):
        step = plan.steps[i]
        if len(step.inverse_checks) != len(step.inverse) - 1 or device.snapshot() != step.expected:
            raise Error("E6003")
        device.start(plan.scope)
        try:
            for index, cmd in enumerate(step.inverse):
                if index:
                    check = step.inverse_checks[index - 1]
                    _guard(device, profile, check.state, check.view)
                    if profile.support(check.feature) != Support.YES:
                        raise Error("E6003")
                else:
                    _guard(device, profile, step.expected, plan.scope or "global")
                device.execute(cmd, compensating=True)
        finally:
            device.finish()
        verify(device, plan.steps[i-1].expected if i else plan.before)
    verify(device, plan.before)


def _check_plan(device: Writable, plan: Plan, expected: State) -> Profile:
    """Recheck current permissions, evidence and snapshot under the device lock."""
    if not device.simulation or not device.profile.writable:
        raise Error("E7001")
    current = device.profile
    profile = replace(current, features=current.features.copy(), aliases=current.aliases.copy())
    if device.snapshot() != expected or plan_change(profile, plan.before, plan.intent) != plan:
        raise Error("E6003")
    return profile


def check_pending(device: Writable, plan: Plan) -> None:
    """Validate an approval offer without starting a transaction or consuming a fault."""
    if not device.simulation:
        raise Error("E7001")
    with device.lock:
        _check_plan(device, plan, plan.before)


def check_rollback(device: Writable, plan: Plan) -> None:
    if not device.simulation:
        raise Error("E7001")
    with device.lock:
        _check_plan(device, plan, plan.after)


def rollback(device: Writable, plan: Plan) -> None:
    if not device.simulation:
        raise Error("E7001")
    with device.lock:
        profile = _check_plan(device, plan, plan.after)
        try:
            _undo(device, plan, len(plan.steps), profile)
        except KeyboardInterrupt as exc:
            raise _uncertain(Error("E6002", "interrupted")) from exc
        except Error as exc:
            if exc.d.error_code.startswith("E2") or exc.d.error_code == "E6003":
                raise _uncertain(exc)
            err = Error("E6002", exc.d.error_code)
            try:
                observed = device.snapshot()
            except (Error, KeyboardInterrupt) as read_error:
                # A second failure cannot prove that the inverse made no changes.
                raise _uncertain(err) from read_error
            err.d.configuration_state = "changed" if observed == plan.after else "partial"
            err.d.rollback_state = "failed"
            raise err from exc


def execute(device: Writable, plan: Plan) -> None:
    if not device.simulation or not device.profile.writable:
        raise Error("E7001")
    with device.lock, ExitStack() as execution:
        profile = _check_plan(device, plan, plan.before)
        execution.enter_context(device.batch(len(plan.steps)))
        done = 0
        for step in plan.steps:
            acknowledged = False
            expected = plan.steps[done-1].expected if done else plan.before
            try:
                if device.snapshot() != expected:
                    raise Error("E6003")
                device.start(plan.scope)
                try:
                    _guard(device, profile, expected, plan.scope or "global")
                    device.execute(step.command)
                    acknowledged = True
                finally:
                    device.finish()
                verify(device, step.expected)
                done += 1
            except (Error, KeyboardInterrupt) as cause:
                err = cause if isinstance(cause, Error) else Error("E5002", "interrupted")
                d = err.d
                d.generated_commands = tuple(clean(s.command) for s in plan.steps)
                d.executed_commands = d.generated_commands[:done]
                d.failed_command = clean(step.command)
                d.device_raw_response = clean(d.root_cause)
                # Matching a planned state is not evidence that this session created it.
                if d.error_code.startswith("E2") or d.error_code == "E6003":
                    raise _uncertain(err)
                try:
                    observed = device.snapshot()
                    # A rejected or interrupted command may race an identical external change.
                    if acknowledged and observed == step.expected:
                        done += 1
                    elif observed != expected:
                        raise _uncertain(err)
                    if done:
                        _undo(device, plan, done, profile)
                        d.configuration_state, d.rollback_state = "restored", "verified"
                except KeyboardInterrupt as recovery:
                    raise _uncertain(err) from recovery
                except Error as recovery:
                    if recovery is err:
                        raise
                    if recovery.d.error_code.startswith("E2") or recovery.d.error_code == "E6003":
                        raise _uncertain(err) from recovery
                    d.configuration_state, d.rollback_state = "partial", "failed"
                    d.root_cause += " / compensation " + recovery.d.error_code
                raise err
