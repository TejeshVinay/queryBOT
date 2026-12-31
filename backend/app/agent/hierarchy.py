"""Path-aware expansion over a saved, authorized parent/child query."""
from collections import defaultdict, deque
from decimal import Decimal, InvalidOperation
import time

from app.contracts.errors import AppError, ErrorCode

HIERARCHY = "querybot/hierarchy:v1"


def expand(edges, root, levels, deadline, *, previous=None, cancelled=None):
    children = defaultdict(list)
    for parent, child, quantity in edges:
        if parent is None:
            continue
        try:
            weight = Decimal(str(quantity))
        except InvalidOperation:
            raise AppError(ErrorCode.INVALID_ARGS, "Each relationship requires a numeric quantity.") from None
        if child is None or not weight.is_finite() or weight < 0:
            raise AppError(ErrorCode.INVALID_ARGS, "Check child identifiers and nonnegative finite quantities.")
        children[str(parent)].append((str(child), weight))

    if previous:
        pending = deque(previous["pending_paths"])
        totals = {node: Decimal(qty) for node, qty in previous["rows"]}
        cycles = list(previous["cycles"])
        limit = previous["depth_limit"] + levels
        depth = previous["max_depth"]
    else:
        pending = deque([[[str(root)], "1"]])
        totals, cycles, depth = {}, [], 0
        limit = levels
    frontier = []
    while pending:
        if cancelled is not None and cancelled.is_set():
            raise AppError(ErrorCode.CANCELLED, "Hierarchy expansion cancelled.")
        if time.monotonic() >= deadline:
            raise AppError(ErrorCode.SQL_TIMEOUT, "Hierarchy expansion timed out.")
        path, quantity = pending.popleft()
        level = len(path) - 1
        # A leaf exactly at the limit is complete. Only unvisited outgoing edges require continuation.
        incomplete = False
        for child, weight in children[path[-1]]:
            if child in path:
                # The previous pass already checked outgoing edges at its frontier.
                if not previous or level != previous["depth_limit"]:
                    cycles.append([*path, child])
            elif level == limit:
                incomplete = True
            else:
                amount = Decimal(quantity) * weight
                totals[child] = totals.get(child, Decimal(0)) + amount
                depth = max(depth, level + 1)
                pending.append([[*path, child], str(amount)])
        if incomplete:
            frontier.append([path, quantity])
        if len(pending) + len(frontier) + len(cycles) > 10000:
            raise AppError(ErrorCode.QUERY_CAP, "Too many paths. Narrow the hierarchy or choose a smaller depth.")
    return {"root": str(root), "depth_limit": limit, "max_depth": depth, "cycles": cycles,
            "pending_paths": frontier, "rows": [[node, str(qty)] for node, qty in sorted(totals.items())],
            "columns": ["component", "total_quantity"],
            "status": "partial" if frontier or cycles else "complete"}


def boundary_message(info):
    lines = ["**Partial investigation**"]
    if info["pending_count"]:
        count = info["pending_count"]
        paths = "path" if count == 1 else "paths"
        lines.append(f"Reached level {info['depth_limit']} with {count} unfinished {paths}. "
                     "The totals in Evidence cover only the levels explored so far. "
                     "Reply **continue** for 20 more levels, or specify a number, such as **continue 5 more levels**.")
    if info["cycle_count"]:
        path = " → ".join(info["first_cycle"])
        count = info["cycle_count"]
        label = "a cycle" if count == 1 else f"{count} cyclic paths"
        lines.append(f"Detected {label}. Example: {path}. "
                     "The repeated edge was excluded. Which relationship should be corrected or excluded?")
    return "\n\n".join(lines)
