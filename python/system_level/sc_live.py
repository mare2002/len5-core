"""Snapshot-free signed Exit TAGE training at irrevocable branch service.

Use only the bounded publication stream, current RF contents and the explicit
evidence below. Published CFI count includes jumps and dropped records.
"""

from collections import Counter
from dataclasses import dataclass

from .predictors import mask
from .tage_training import TaggedWrite, TrainingMetadata


# Aligned instructions, 28-bit word key already present for target training.
PC_KEY = mask(28) << 2
MAX_QUEUE = 16
HISTORY_BITS = 64


@dataclass(frozen=True, slots=True)
class Confirmed:
    pc: int
    taken: bool
    ready: int             # Safe CFIs still physically in the BTQ
    branches: int          # Conditional subset, including this head


@dataclass(frozen=True, slots=True)
class Request:
    """Optional four-bit predecode context. No direction prediction fields."""
    start: int             # Physical start slot
    last: bool             # No later eligible conditional before the static boundary


@dataclass(frozen=True, slots=True)
class Leading:
    """One-bit alternative. Does this branch begin its request's static CFI list?"""
    first: bool


@dataclass(frozen=True, slots=True)
class Boundary:
    """Static endpoints of the uncut conditional list, independent of prediction."""
    first: bool
    last: bool


class LiveLearner:
    """Single thread, per-branch history, one direction service per cycle."""

    def __init__(self, tage):
        if (not tage.packed or not tage.sequence or not tage.live_base or tage.agree
                or tage.columns != 8 or tage.visibility not in ("strict", "context")
                or max(b["history_length"] for b in tage.tables) > HISTORY_BITS):
            raise ValueError("live learner requires signed eight-lane Exit TAGE with ordinary RF BIM")
        self.tage = tage
        self.context = tage.visibility == "context"
        self.endpoints = self.context and tage.experiment.get("live")=="ends"
        self.first = self.endpoints or self.context and tage.experiment.get("live") in ("first", "firstbound")
        self.gaps = tage.experiment.get("gaps", False)
        self.markers = []  # At most two (older safe controls, missing conditionals).
        self.width = HISTORY_BITS + MAX_QUEUE + (7 if self.context else 0) + (16 if self.gaps else 0)
        self.history_width = max(b["history_length"] for b in tage.tables)
        self.published = 0
        self.pending = self.skip = 0
        self.previous = 0
        # Strict uses two status bits. Context reuses bit 7 of its prefix mask
        # because physical slot 7 can never precede a later conditional.
        # FIRST needs a confirmed predecessor before deriving a start key.
        self.mode = 128 if self.first else 0

    def publish(self, bits):
        """Confirmed conditional contributions in program order, including drops."""
        n, value = bits
        self.published = ((self.published << min(n, self.width)) | value) & mask(self.width)
        if self.gaps and n > self.history_width:
            # A compacted span carries only its youngest H contributions.
            # Poison all current survivors until service reconciles the queue.
            self.pending = MAX_QUEUE + 1
            self.markers.clear()

    def commit(self, ready=None, branch=None):
        """Pulse for every irrevocably published control, even during warm-up."""
        if not self.gaps:
            self.pending = min(MAX_QUEUE + 1, self.pending + 1)
            return
        if self.pending > MAX_QUEUE:
            return
        assert 0 <= ready <= MAX_QUEUE
        if ready == self.pending + 1:
            self.pending = ready
            return
        if ready == self.pending and ready and branch is not None:
            # This publication did not turn on a BTQ safe bit. Older heads
            # still in the queue must shift past this missing outcome.
            same = self.markers and self.markers[-1][0] == ready
            missing = int(branch)
            if (same or len(self.markers) < 2) and sum(n for _, n in self.markers) + missing <= 16:
                if same:
                    missing += self.markers.pop()[1]
                self.markers.append((ready, missing))
                return
        # Gap before the first survivor, unknown CFI, overflow or an unexpected
        # release. Discard partial context and conservatively mute this cohort.
        self.markers.clear()
        self.mode = 128 if self.context else 0
        self.skip = self.pending = ready

    def retire(self, entry):
        """Observe the serviced target client's PC and resolved successor only."""
        if self.gaps and self.pending > MAX_QUEUE:
            return
        self.pending = max(0, self.pending - 1)
        crossed = False
        if self.markers:
            self.markers = [(ahead - 1, n) for ahead, n in self.markers]
            if self.markers[0][0] == 0:
                self.markers.pop(0)
                crossed = True
        if self.skip or crossed:
            self.skip = max(0, self.skip - 1)
            # A dropped CFI may be *after* the last survivor. Its request
            # could continue into newly admitted entries behind this gap.
            self.mode = 128 if self.context else 0
            return
        if self.context:
            if self.first:
                taken, target = entry.resolution
                pc = entry.fetched.static.pc
                if taken:
                    self.mode = 128 if target is None else 0
                    if target is not None:
                        self.previous = target & PC_KEY
                elif self.mode == 128 or (pc >> 2) & 7 == 7:
                    # No active prefix. A future FIRST can safely restart after
                    # this NT, even when this request was itself incomplete.
                    self.previous, self.mode = (pc + 4) & PC_KEY, 0
            elif entry.fetched.static.cfi != "branch":
                self.mode = 0
            return
        taken, target = entry.resolution
        if taken and target is not None:
            self.previous, self.mode = target & PC_KEY, 1
        elif not taken:
            self.previous, self.mode = entry.fetched.static.pc & PC_KEY, 2
        else:
            self.mode = 0

    def train(self, fe, entry):
        """BTQ boundary. Keep the strict allowlist independent of the lookup."""
        assert entry.safe and entry.confirmed is not None and not entry.fault
        assert fe.btq.capacity <= MAX_QUEUE and fe.btq.entries[0] is entry
        ready = branches = 0
        for e in fe.btq.entries:
            if e.safe:
                ready += 1
                branches += e.fetched.static.cfi == "branch"
        pc = entry.fetched.static.pc
        event = Confirmed(pc & PC_KEY, entry.resolution[0], ready, branches)
        request = None
        if self.context:
            # These two fields model bits carried from predecode. Do not inspect
            # bundle.exit, delivered count, original TAGE/SC, or the history ring.
            source = entry.fetched.source
            slots = fe.conditional_slots(source)
            if self.endpoints:
                pcs = tuple(s.pc for s in slots)
                request = Boundary(pcs[0]==pc,pcs[-1]==pc)
            elif self.first:
                request = Leading(not any(s.pc < pc for s in slots))
            else:
                request = Request((source.pc >> 2) & 7, not any(s.pc > pc for s in slots))
        return self.service(fe.predictors.tage_base, event, fe.stats.counts, fe.stats.histograms, request)

    def _context(self, e, slot, request, stats):
        """Produce a single training key and the prefix whose NTs were observed."""
        expected = Boundary if self.endpoints else Leading if self.first else Request if self.context else type(None)
        if type(e) is not Confirmed or type(request) is not expected:
            raise TypeError("unexpected training fields")
        if not 1 <= e.branches <= e.ready <= MAX_QUEUE:
            raise ValueError("invalid committed queue population")
        if self.pending != e.ready:
            # Either an admission was lost or a fault discarded a record.
            # All currently published survivors may straddle the missing CFI.
            stats["rf_publication_gaps"] += 1
            self.skip = self.pending = e.ready
            self.markers.clear()
        aligned = e.pc & ~31
        if self.first:
            prefix = self.mode & 127
            if self.skip or self.mode == 128:
                return None
            if request.first:
                # A prior same-line NT can have ended an earlier request by
                # recovery. Its sequential successor starts the new request.
                successor = ((self.previous & ~31) + 4*prefix.bit_length()
                             if prefix else self.previous)
                self.previous = successor if aligned <= successor <= e.pc else aligned
                self.mode = prefix = 0
            elif not prefix or self.previous & ~31 != aligned or prefix >= 1 << slot:
                # A surviving suffix after a gap cannot reconstruct its start.
                self.mode = 128
                return None
            return self.previous, prefix, request.last if self.endpoints else slot == 7
        if self.context:
            assert 0 <= request.start <= slot
            start = aligned + request.start * 4
            if self.skip or self.mode == 128:
                # New key alone does not exclude an omitted NT of that key.
                self.mode = 0 if e.taken or request.last else 128
                return None
            if start != self.previous:
                self.mode = 0
            self.previous = start
            prefix = self.mode & 127
            assert prefix < 1 << slot
            return start, prefix, request.last
        if self.skip:
            return None
        if self.mode == 1 and aligned <= self.previous <= e.pc:
            # First conditional after a confirmed transfer into this line.
            start = self.previous
            stats["rf_post_target"] += 1
        elif self.mode and self.previous & ~31 != aligned:
            start = aligned
            stats["rf_post_line"] += 1
        else:
            # Same-line NT could have caused recovery. Never stitch across
            # requests. Train the one-branch suffix under its own key instead.
            start = e.pc
            stats["rf_suffix_key"] += 1
        return start, 0, slot == 7

    def service(self, base, event, stats, histograms, request=None):
        """No saved prediction, incoming-history pointer or training-time second pass."""
        slot = event.pc >> 2 & 7
        info = self._context(event, slot, request, stats)
        stats["live_bim_row_reads"] += 1
        taken = event.taken
        if info is None:
            stats["rf_skipped"] += 1
            operand = base.predict(event.pc)[1]
        else:
            start, prefix, last = info
            after = event.branches + sum(n for _, n in self.markers)
            history = (self.published >> (after + prefix.bit_count())) & mask(self.history_width)
            assert (self.published >> (after - 1)) & 1 == taken
            if self.markers:
                stats["rf_gap_aligned"] += 1
            stats["rf_events"] += 1
            votes = {s: base.predict((event.pc & ~31) + 4*s)
                     for s in range(slot + 1) if (prefix | (1 << slot)) & (1 << s)}
            operand = votes[slot][1]
            t = self.tage
            rows = t.read_rows(start, history, None)
            stats["live_tag_reads"] += len(rows)
            if taken and not last:
                # Even an unreached later claim is contradicted by an earlier T.
                # Admit its slot for grading. No BIM vote or future label exists.
                for s in range(slot + 1, 8):
                    votes[s] = False, None
            t.allocation_mask = (t.allocation_mask >> 1) ^ (0xfa if t.allocation_mask & 1 else 0)
            m = t.predict_exit(rows, votes, Counter())
            m.update(slot=slot, prediction=m["winner"] == slot, reselected=True,
                     last_slot=slot if last else -1, bim=operand)
            if getattr(t, "sc", None) is not None:
                if getattr(t.sc, "selector", False):
                    # A context-bound learner can see several services for this key.
                    if not self.context or taken or last or t.sc.live_pivot:
                        t.sc.live_request(start, history, slot, taken, m, stats, votes)
                else:
                    t.sc.live_train(start, history, slot, taken, m, stats)
            already = self.context and bool(self.mode & 128)
            decisive = taken or last or m["prediction"]
            rule = t.experiment.get("live", "normal")
            ambiguous = not self.context and self.mode==2 and (event.pc^self.previous)>>5==0
            if ambiguous and rule=="isolate":
                # A same-line NT could have ended a recovery request. Do not
                # let a guessed suffix key displace a true fetch-start owner.
                stats["rf_isolated"] += 1
            elif decisive and not already:
                if ambiguous and rule=="noinstall":
                    m["no_suffix_install"] = True
                state = t._snapshot(m)
                if rule == "alt" and state.provider and not state.useful:
                    self._alternate(m, rows, votes, taken, stats)
                t.train(m, taken, stats, histograms, state)
            elif already:
                stats["rf_already_graded"] += 1
                if rule == "suffix" and taken and m["winner"] != slot and m["allocation"] is not None:
                    # The earlier confirmed contradiction received its vote.
                    # A new T is extra evidence for a distinct longer bank.
                    state = t._snapshot(m)
                    state.provider = None
                    t.train(m, True, stats, histograms, state)
                    stats["rf_extra_suffix"] += 1
            elif rule in ("bounds", "firstbound"):
                decisive = self._bound(m, stats)
            if self.context:
                self.mode = 0 if taken or last else prefix | (1 << slot) | ((already or decisive) << 7)
        # The held operand and every preceding lane above share one live row.
        index, value = operand
        base.table.set(index, base.table.update(value, taken))
        stats["live_bim_updates"] += 1

    def _bound(self, m, stats):
        """Reinforce a finite NT claim on reaching its endpoint, never past it."""
        t = self.tage
        state = t._snapshot(m)
        if state.counter >= 0 or state.provider_tag.slot != m["slot"]:
            return False
        correct, delta = t._exit_feedback(m, state, False)
        assert correct
        c = t._next_confidence(state.counter, True)
        u = min(3, max(0, state.useful + delta))
        stats["rf_bound_seen"] += 1
        stats["tage_training_operations"] += 1
        if (state.counter, state.useful) != (c, u):
            t._tagged_write(TaggedWrite(*state.provider, state.provider_tag, c, u, 3), stats)
            stats["tage_training_provider_updates"] += 1
        else:
            stats["exit_silent"] += 1
        return True

    def _alternate(self, m, rows, votes, taken, stats):
        """One extra write to the nearest matching shorter bank. Never replace it."""
        t = self.tage
        for i in range(m["provider"]-1, -1, -1):
            row, tag, entry = rows[i]
            if not t.eligible_exit(entry, tag, votes):
                continue
            loc = i, row, rows.ways[i]
            a = TrainingMetadata(loc, entry.tag, entry.counter, entry.useful, None, 0)
            correct, _ = t._exit_feedback(m, a, taken)
            if correct is not None:
                stats["rf_alt_seen"] += 1
                c = t._next_confidence(a.counter, correct)
                if c is not None and c != a.counter:
                    t._tagged_write(TaggedWrite(*loc, a.provider_tag, c, a.useful, 0), stats)
                    stats["exit_alt_updates"] += 1
            return


def observe(fe):
    """Optional differential monitor. No data from this probe enters the learner."""
    learner = fe.live_learner
    if learner is None:
        return
    t = learner.tage
    read, predict = t.read_rows, t.predict_exit

    def held(pc, history, cycle):
        if fe.btq.servicing is not None:
            f = fe.btq.servicing.fetched
            counts = fe.stats.counts
            counts["rf_reconstructed"] += 1
            reference = f.source.hist_in if learner.context else f.history
            counts["rf_history_errors"] += history != reference
            counts["rf_start_changes"] += pc != f.source.pc & PC_KEY
        return read(pc, history, cycle)

    def chosen(rows, votes, stats):
        m = predict(rows, votes, stats)
        e = fe.btq.servicing
        if e is not None:
            counts = fe.stats.counts
            old = e.fetched.meta.get("tage")
            if old is None:
                counts["rf_no_lookup"] += 1
            else:
                counts["rf_compared"] += 1
                for field in ("provider", "winner", "alternate_exit", "allocation"):
                    counts["rf_changed_" + field] += m[field] != old[field]
                slot, actual = old["slot"], e.resolution[0]
                prior = (old["winner"] == slot) == actual
                fresh = (m["winner"] == slot) == actual
                counts["rf_live_helpful"] += fresh and not prior
                counts["rf_live_harmful"] += prior and not fresh
        return m

    t.read_rows, t.predict_exit = held, chosen
    if getattr(t.sc, "selector", False):
        evaluate = t.sc.evaluate_request

        def ballot(*args, **kwargs):
            current = evaluate(*args, **kwargs)
            e = fe.btq.servicing
            if e is not None:
                old = (e.fetched.meta.get("tage") or {}).get("selection")
                if old is not None:
                    counts = fe.stats.counts
                    counts["rf_ballots"] += 1
                    counts["rf_changed_keys"] += old.keys != current.keys
                    counts["rf_changed_choices"] += old.context.exits != current.context.exits
                    counts["rf_changed_scores"] += old.decision.scores != current.decision.scores
                    def winner(b):
                        return b.context.exits[b.decision.choice if b.enabled and b.trusted else 0]
                    counts["rf_changed_vote"] += winner(old) != winner(current)
            return current
        t.sc.evaluate_request = ballot
