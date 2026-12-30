from .errors import Error
from .model import Context, Intent, Profile, State


def navigate(ctx: Context, op: Intent, profile: Profile, state: State) -> Context | None:
    """Only virtual mode transitions. No device authentication is performed here."""
    c = ctx.syntax == "cisco"
    top = "priv" if c else "user"
    if op.resource == "enable":
        return Context(ctx.syntax, "priv")
    if op.resource == "disable":
        return Context(ctx.syntax)
    if op.resource == "global":
        return Context(ctx.syntax, "global")
    if op.resource == "interface":
        actual = profile.resolve(op.target, state)
        if actual is None:
            unknown = not state.ports or profile.evidence != "simulation"
            if profile.evidence != "simulation" and not state.ports:
                hint = "do show ip interface brief" if c else "display ip interface brief"
                raise Error("E3003", op.target, hints=(hint,))
            raise Error("E3003" if unknown else "E3002", op.target,
                        level="" if unknown else "L5", hints=tuple(state.ports) or (":device info",))
        return Context(ctx.syntax, "interface", actual)
    if op.resource == "end":
        return Context(ctx.syntax, top)
    if ctx.view in ("interface", "vlan"):
        return Context(ctx.syntax, "global")
    if ctx.view == "global":
        return Context(ctx.syntax, top)
    return None
