"""Global-history contributions for the decoupled LEN5 predictors (``gshare_len5`` and ``tage_len5``).

A contribution ``(bits, value)`` appends ``bits`` history bits in program order. It is attributed to one
instruction: every conditional branch in ``per_branch`` (full) mode, or the last delivered conditional
branch of a fetch bundle in ``per_bundle`` mode. A bundle that spans several basic blocks therefore
contributes its bit exactly once, whatever the merge order of those blocks.
"""

from .predictors import mask

NONE = (0, 0)


def append(history: int, contribution: tuple[int, int], length: int) -> int:
    bits, value = contribution
    return ((history << bits) | value) & mask(length)


def combine(older: tuple[int, int], younger: tuple[int, int], length: int) -> tuple[int, int]:
    """Concatenate two contributions; only the youngest ``length`` bits can ever be observed."""
    bits = older[0] + younger[0]
    return bits, ((older[1] << younger[0]) | younger[1]) & mask(min(bits, length))


def attribute(kinds: list, taken: list, mode: str) -> list[tuple[int, int]]:
    """Per-slot contributions of the delivered slots of one bundle, from predecoded kinds and directions."""
    result = [NONE] * len(kinds)
    branches = [i for i, kind in enumerate(kinds) if kind == "branch"]
    if not branches:
        return result
    if mode == "per_branch":
        for i in branches:
            result[i] = (1, int(bool(taken[i])))
    else:
        # Branches before the exit are not taken, so the bundle bit is the direction of its last branch.
        result[branches[-1]] = (1, int(any(taken[i] for i in branches)))
    return result


def total(contributions, length: int) -> tuple[int, int]:
    result = NONE
    for contribution in contributions:
        result = combine(result, contribution, length)
    return result
