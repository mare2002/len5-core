"""Dynamic state keyed by monotonic allocation identity, independent of ROB slot."""

from dataclasses import dataclass, field

from .config import CDBPort
from .instruction import Instruction, Register
from .workload import Timing


@dataclass
class Version:
    uid: int
    ready: bool = False


@dataclass
class Entry:
    uid: int
    index: int
    slot: int
    instruction: Instruction
    timing: Timing
    dispatched: int
    waiting: dict[int, Register]
    operands: dict[Register, int]
    ready_since: int
    version: Version | None = None
    physical: tuple[str, int] | None = None
    write_enabled: bool = False
    checkpoint: dict[Register, Version] | None = None
    valid: bool = True
    done: bool = False
    completed: int = 0
    issued: int = 0
    prepared: int = 0
    faulted: bool = False
    authorized: int = 0
    serviced: bool = False
    launched: bool = False
    conflict_seen: bool = False
    mem_clear: bool = False
    result: int = 0
    thread_id: int = 0
    thread_sequence: int = 0
    iteration: int | None = None
    fetch: object = None          # Frontend record (prediction, history and RAS checkpoints)
    wrong_path: bool = False
    rs_index: int = -1
    cdb_port: CDBPort | None = None  # Once bound, a waiting result stays on this output.

    @property
    def kind(self) -> str:
        return self.instruction.kind
