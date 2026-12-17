// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
// Semantic composition: no Verilator headers, DUT handles, or observed outputs.
#include "fetch_stage_composition.hh"
#include <sstream>
namespace len5::frontend {
static Field known(uint64_t x, const char *id, const char *evidence = "I", std::string assumption = {}) {
    return {x, true, id, evidence, assumption, {}};
}
static Field dc() { return fetchmem::dont_care("inactive-or-canceled-frontend-field"); }
static uint64_t successor(uint64_t pc, unsigned width, const HierarchicalPredictor::BundleOpinions &opinions) {
    for (unsigned slot = unsigned(pc / 4 % width); slot < width; ++slot) {
        const auto &prediction = opinions[slot].prediction;
        if (prediction.hit && prediction.taken) return prediction.target;
    }
    return pc / (4 * width) * (4 * width) + 4 * width;
}
static early::Config ecfg(Config c) {
    early::Config e;
    e.lanes = c.lanes;
    e.depth = c.ras_depth;
    return e;
}
static early::Contract econtract(const std::string &order) {
    early::Contract e;
    e.exception = "unknown";
    e.order = order;
    return e;
}
static fetchmem::Config mcfg(Config c) {
    fetchmem::Config m;
    m.lanes = c.lanes;
    m.depth = c.depth;
    // The fixture selects the default GShare configuration. Its late lookup
    // register replaces the two-entry memory answer spill.
    m.answer_skid = false;
    m.drain_on_flush = c.drain_on_flush;
    m.drain_local_cuts = true;
    return m;
}
Composition::Composition(Config c, const std::string &order)
    : cfg_(c), pc_(pcgen::Config{c.boot, 64, 4, c.lanes}, {}), eju_(ecfg(c), econtract(order)),
      memory_(mcfg(c)), bpu_(c) {
    c.validate();
}
void Composition::input_change(const Inputs &i) {
    pcgen::Inputs pi;
    pi.rst_n = i.rst_n;
    pc_.input_change(pi);
    early::Inputs ei;
    ei.rst_n = i.rst_n;
    eju_.input_change(ei);
    fetchmem::Stimulus ms;
    ms.inputs.rst_n = i.rst_n;
    if (!i.rst_n) {
        if (!in_reset_) {
            stats.canceled +=
                output_.size() + memory_.state().outstanding.size() + memory_.state().completed.size() + memory_.state().answers.size();
            output_.clear();
            snapshots_.clear();
            ++epoch_;
        }
        initialized_ = true;
        released_ = false;
        delayed_successor_.reset();
        history_ = 0;
        history_position_ = 0;
        next_cfi_ = 0;
        bpu_.reset();
    }
    memory_.input_change(ms);
    in_reset_ = !i.rst_n;
}
CompositionPlan Composition::plan(const Inputs &i, uint64_t cycle) const {
    CompositionPlan p;
    p.q = unsigned(memory_.state().outstanding.size());
    p.answers = unsigned(memory_.state().answers.size());
    p.output = unsigned(output_.size());
    const bool live = i.rst_n && released_;
    const bool spill_ready = live && !i.flush && output_.size() < 2;
    auto &es = p.es;
    es.reason = i.reason;
    es.inputs.rst_n = i.rst_n;
    es.inputs.flush = i.flush;
    es.inputs.ready = spill_ready;
    es.inputs.call_confirm = i.feedback.call;
    es.inputs.ret_confirm = i.feedback.ret;
    es.inputs.link = i.feedback.link;
    es.confirmation_id = i.feedback.id;
    es.confirmation_bundle = i.confirmation_cfi;
    es.confirmation_action = i.confirmation_action;
    es.owned_checkpoint = i.recovery.valid;
    es.recovery_id = i.feedback.id;
    es.inputs.valid = i.rst_n && memory_.state().released && !memory_.state().answers.empty();
    if (es.inputs.valid) {
        const auto &ans = memory_.state().answers.front();
        es.bundle_id = ans.request.id;
        es.inputs.mask = ans.request.mask;
        es.inputs.fault_mask = ans.payload.errors;
        es.request_pc = ans.request.start;
        es.inputs.words = ans.payload.words;
        const auto &snapshot = snapshots_.at(ans.request.id);
        es.inputs.followed_valid = true;
        es.inputs.followed_pc = successor(es.request_pc, cfg_.lanes, snapshot.targets.early);
        unsigned alternate = cfg_.lanes;
        unsigned first = cfg_.lanes;
        const auto &followed = successor(es.request_pc, cfg_.lanes, snapshot.targets.l0) ==
            es.inputs.followed_pc ? snapshot.targets.l0 : snapshot.targets.early;
        for (unsigned k = 0; k < cfg_.lanes; ++k) {
            if (!(ans.request.mask & (1u << k))) continue;
            if (first == cfg_.lanes && followed[k].prediction.hit && followed[k].prediction.taken)
                first = k;
            const auto &primary = snapshot.targets.early[k];
            const auto &jump = primary.prediction.hit && primary.kind == Cfi::Jalr ?
                primary : snapshot.targets.l0[k];
            if (alternate == cfg_.lanes && jump.kind == Cfi::Jalr &&
                jump.prediction.hit && jump.prediction.taken)
                alternate = k;
        }
        for (unsigned k = 0; k < cfg_.lanes; ++k) {
            const auto kind = cfi_kind(ans.payload.words[k]);
            const auto &early = snapshot.targets.early[k];
            const auto &l0 = snapshot.targets.l0[k];
            auto opinion = early.kind == kind ? early : l0.kind == kind ? l0 : HierarchicalPredictor::Opinion{};
            if (kind == Cfi::Jalr && k != alternate) {
                if (k == first && followed[k].kind == Cfi::Jalr) opinion = followed[k];
                else opinion = {};
            }
            opinion.prediction.pc = early.prediction.pc;
            if (kind == Cfi::Branch && snapshot.direction.valid) {
                opinion.prediction.hit = true;
                opinion.prediction.taken = snapshot.direction.counters[k] >= 2;
            }
            const auto &prediction = opinion.prediction;
            es.inputs.predictions[k] = {prediction.pc, prediction.target, prediction.hit, prediction.taken};
        }
    }
    p.ee = eju_.outputs(es);
    const auto selection = p.ee.selection;
    p.next_cfi = next_cfi_;
    for (unsigned k = 0; k < cfg_.lanes; ++k)
        if (es.inputs.valid && (selection.retained & (1u << k)) &&
            !(es.inputs.fault_mask & (1u << k)) && cfi_kind(es.inputs.words[k]) != Cfi::None)
            ++p.next_cfi;
    es.ras_writer = p.next_cfi - 1;
    auto &pi = p.pi;
    pi.rst_n = i.rst_n;
    pi.commit = i.commit;
    pi.commit_pc = i.commit_pc;
    pi.branch_valid = i.feedback.redirect;
    pi.mispredict = i.feedback.resolution.mispredict;
    pi.taken = i.feedback.resolution.taken;
    pi.branch_pc = i.feedback.resolution.pc;
    pi.branch_target = i.feedback.resolution.target;
    // Request credit now belongs to the frontend queue, including returned-but-blocked bundles.
    const auto reserved = memory_.state().reserved.size() + memory_.state().outstanding.size() +
                          memory_.state().completed.size();
    const bool memory_flush = i.flush || (es.inputs.valid && p.ee.mem_flush.known && p.ee.mem_flush.value);
    pi.ready = i.rst_n && !memory_flush && reserved < cfg_.depth;
    const auto cursor = pc_.cursor();
    const auto pc = cursor.value;
    std::array<Prediction, MaxLanes> predictions{};
    p.lookup = bpu_.lookup(pc);
    for (unsigned k = 0; k < cfg_.lanes; ++k)
        predictions[k] = p.lookup.early[k].prediction;
    p.start = unsigned((pc % cfg_.bytes()) / 4);
    for (unsigned k = p.start; k < cfg_.lanes; ++k)
        if (p.lookup.l0[k].prediction.hit && p.lookup.l0[k].prediction.taken) {
            pi.prediction = true;
            pi.prediction_target = p.lookup.l0[k].prediction.target;
            break;
        }
    const auto early_successor = successor(pc, cfg_.lanes, p.lookup.early);
    if (early_successor != successor(pc, cfg_.lanes, p.lookup.l0))
        p.next_delayed_successor = early_successor;
    // An empty answer cannot supply an applicable correction, including startup.
    pi.early = es.inputs.valid && p.ee.early.known && p.ee.early.value;
    if (pi.early && selection.target.known) {
        pi.early_base = selection.target.value;
    } else if (pi.early) {
        p.uncertain = true;
    }
    if (es.inputs.valid && !p.ee.early.known)
        p.uncertain = true;
    if (!pi.early && !i.flush && delayed_successor_) {
        pi.early = true;
        pi.early_base = *delayed_successor_;
        pi.early_offset = 0;
    }
    p.pt = pc_.plan(pi);
    auto po = pc_.outputs(pi);
    es.feedback_unused = i.flush;
    es.inputs.feedback = po.early_target.value;
    if (pi.early && !i.commit && !pi.recovery() && selection.target.known)
        es.inputs.feedback = selection.target.value;
    p.ee = eju_.outputs(es);
    p.et = eju_.plan(es, cycle, i.recovery.valid ? &i.recovery.ras : nullptr);
    p.early = p.ee.mem_flush.known && p.ee.mem_flush.value;
    auto &ms = p.ms;
    ms.inputs.rst_n = i.rst_n;
    ms.inputs.flush = i.flush || p.early;
    ms.reason = i.flush ? i.reason : p.early ? "early" : "";
    ms.inputs.fetch_valid = po.valid.known && po.valid.value;
    ms.inputs.grant = i.grant;
    ms.inputs.response_valid = i.response_valid;
    ms.inputs.response = i.response;
    ms.inputs.consumer_ready = spill_ready;
    ms.inputs.predictions = predictions;
    ms.inputs.mask = fetchmem::raw_request_mask(pc, mcfg(cfg_));
    ms.request_id = next_id_;
    ms.start = pc;
    const auto me = memory_.outputs(ms);
    p.mt = memory_.plan(ms, cycle);
    p.a = p.et.accepted && !i.flush;
    p.d = live && !output_.empty() && i.ready && !i.flush;
    if (p.a) {
        const auto &ans = memory_.state().answers.front();
        Bundle b;
        b.id = ans.request.id;
        uint64_t cfi = next_cfi_;
        b.epoch = epoch_;
        unsigned shift = 0;
        while (shift < cfg_.lanes && !(p.ee.selection.retained & (1u << shift)))
            ++shift;
        for (unsigned k = shift; k < cfg_.lanes; ++k) {
            const unsigned dst = k - shift;
            if (!(p.ee.selection.retained & (1u << k)))
                continue;
            b.mask |= 1u << dst;
            auto &l = b.lanes[dst];
            l.word = ans.payload.words[k];
            l.error = (ans.payload.errors >> k) & 1;
            if (!l.error && cfi_kind(l.word) != Cfi::None) l.cfi_sequence = cfi++;
            l.cause = ans.payload.causes[k];
            l.raw = ans.request.predictions[k];
            l.prediction = {p.ee.predictions[k].pc.value, p.ee.predictions[k].target.value,
                            bool(p.ee.predictions[k].hit.value), bool(p.ee.predictions[k].taken.value)};
            l.source_lane = k;
            l.request_id = b.id;
            l.request_cycle = ans.request.accepted;
            l.accepted_cycle = cycle;
            l.rewritten =
                int(k) == selection.lane && selection.correction.known && selection.correction.value;
            l.ras_known = eju_.state().predictive.known;
            l.ras_nonempty = l.ras_known && eju_.state().predictive.top().known;
            if (l.ras_nonempty)
                l.ras_top = eju_.state().predictive.entries.back().address;
            l.raw_known = ans.request.metadata_known;
            const auto &snapshot = snapshots_.at(b.id);
            l.prediction_history = snapshot.direction.history;
            l.history_position = snapshot.history_position;
            l.prediction_index = snapshot.direction.row * cfg_.lanes + k;
            l.prediction_counter = snapshot.direction.counters[k];
            l.prediction_generation = snapshot.direction.generations[k];
            l.direction_valid = snapshot.direction.valid;
            l.l1_way = snapshot.targets.l1_way;
            l.l1_counter = snapshot.targets.early[k].counter;
            l.l1_valid = (snapshot.targets.l1_hits & (1u << k)) && snapshot.targets.early[k].kind == Cfi::Branch;
            if (!p.ee.predictions[k].pc.known || !p.ee.predictions[k].hit.known ||
                !p.ee.predictions[k].taken.known || (l.prediction.hit && !p.ee.predictions[k].target.known))
                p.uncertain = true;
        }
        p.transfer = b;
    }
    auto &e = p.expected;
    e.request = me.request_valid;
    e.address = me.request_address;
    e.write = me.write;
    e.response_ready = me.response_ready;
    // Cancellation is a dependency of memory readiness. Unknown early control
    // must not be converted to numerical false by the FM stimulus adapter.
    if (es.inputs.valid && !p.ee.mem_flush.known && !i.flush) {
        e.response_ready = fetchmem::unknown("FE21:memory-ready-depends-on-unknown-early-flush");
        if (e.request.known && e.request.value)
            e.request = fetchmem::unknown("FE21:request-credit-depends-on-unknown-early-flush");
    }
    e.valid = known(live && !output_.empty(), "FE12", "I", "registered-final-spill (I)");
    e.early_flush = es.inputs.valid ? p.ee.mem_flush : known(0, "FE10", "I", "no-applicable-answer (I)");
    e.branch_ready = po.branch_ready;
    e.mask = dc();
    if (!cursor.known)
        e.address = fetchmem::unknown("FE21:unknown-golden-PC");
    for (auto &l : e.lanes)
        l.word = l.pc = l.hit = l.taken = l.target = l.error = l.cause = dc();
    if (live && !output_.empty() && !i.flush) {
        const auto &b = output_.front();
        p.dispatched = b;
        e.mask = known(b.mask, "FE12", "I", "EJU-cutoff-and-mixer (I)");
        for (unsigned k = 0; k < cfg_.lanes; ++k)
            if (b.mask & (1u << k)) {
                const auto &l = b.lanes[k];
                auto &x = e.lanes[k];
                x.pc = known(l.prediction.pc, "FE06", "D", "independent-prediction-PC-context (I)");
                x.word = l.error ? dc() : known(l.word, "FM06", "D", "independent-lane-context (I)");
                x.hit = known(l.prediction.hit, l.rewritten ? "EJ07" : "FE04", "I",
                              l.rewritten ? "EJU-metadata-rewrite (I)" : "resolution-indexed-gshare-v1 (I)");
                x.taken = known(l.prediction.taken, l.rewritten ? "EJ07" : "FE05", "I",
                                "resolution-indexed-gshare-v1/EJU (I)");
                x.target = l.prediction.hit
                               ? known(l.prediction.target, "FE06", "I", "saved-BPU/EJU-target (I)")
                               : dc();
                x.error = known(l.error, "FM11", "D", "independent-lane-context (I)");
                x.cause = l.error ? known(l.cause, "FM11", "D", "independent-error-context (I)") : dc();
            }
    }
    p.row = (p.mt.k ? 8 : 0) | (p.mt.r ? 4 : 0) | (p.a ? 2 : 0) | (p.d ? 1 : 0);
    return p;
}
std::optional<PredictorUpdate> Composition::edge(const Inputs &i, const CompositionPlan &p) {
    if (!i.rst_n)
        return {};
    if (p.uncertain)
        throw std::runtime_error(
            "FE21/FEQ03: integrated transition uncertain; no numeric fallback or DUT synchronization");
    if (p.d) {
        output_.pop_front();
        ++stats.dispatched;
    }
    if (i.flush) {
        stats.canceled += output_.size();
        output_.clear();
        ++epoch_;
    } else if (p.a) {
        output_.push_back(p.transfer);
        ++stats.transferred;
        for (unsigned k = 0; k < cfg_.lanes; ++k)
            if ((p.transfer.mask & (1u << k)) && !p.transfer.lanes[k].error &&
                cfi_kind(p.transfer.lanes[k].word) == Cfi::Branch) {
                history_ = (history_ << 1) | p.transfer.lanes[k].prediction.taken;
                ++history_position_;
            }
    }
    if (i.recovery.valid) {
        history_ = i.recovery.history;
        history_position_ = i.recovery.history_position;
        next_cfi_ = i.recovery.cut + 1;
    } else if (p.a) {
        next_cfi_ = p.next_cfi;
    }
    stats.accepted += p.mt.k;
    stats.responded += p.mt.r;
    stats.early += p.early;
    stats.canceled += p.mt.canceled_ids.size();
    if (p.mt.reserve)
        ++next_id_;
    delayed_successor_ = p.mt.reserve ? p.next_delayed_successor : std::nullopt;
    if (p.mt.reserve) snapshots_[p.ms.request_id].targets = p.lookup;
    if (p.ms.inputs.flush) snapshots_.clear();
    if (p.a) snapshots_.erase(p.transfer.id);
    if (!p.mt.next.answers.empty()) {
        const auto &next = p.mt.next.answers.front().request;
        if (memory_.state().answers.empty() || memory_.state().answers.front().request.id != next.id) {
            snapshots_.at(next.id).direction = bpu_.direction(next.start, history_);
            snapshots_.at(next.id).history_position = history_position_;
        }
    }
    pc_.rising_edge(p.pt);
    eju_.rising_edge(p.et);
    memory_.rising_edge(p.mt);
    released_ = initialized_;
    const auto update = bpu_.train(i.training);
    bpu_.tick();
    return update;
}
std::string bundle_json(const Bundle &b, unsigned n) {
    std::ostringstream s;
    s << "{\"id\":" << b.id << ",\"epoch\":" << b.epoch << ",\"mask\":" << b.mask << ",\"lanes\":[";
    for (unsigned k = 0; k < n; ++k) {
        if (k)
            s << ',';
        const auto &l = b.lanes[k];
        s << "{\"pc\":" << json_quote(hex64(l.prediction.pc)) << ",\"word\":" << l.word
          << ",\"hit\":" << l.prediction.hit << ",\"taken\":" << l.prediction.taken
          << ",\"target\":" << json_quote(hex64(l.prediction.target)) << ",\"error\":" << l.error
          << ",\"cause\":" << l.cause << '}';
    }
    s << "]}";
    return s.str();
}
std::string inputs_json(const Inputs &i, unsigned n) {
    std::ostringstream s;
    s << "{\"reset\":" << !i.rst_n << ",\"flush\":" << i.flush << ",\"flush_bpu\":" << i.flush_bpu
      << ",\"bus_canceled\":" << i.bus_canceled
      << ",\"grant\":" << i.grant << ",\"response_valid\":" << i.response_valid << ",\"ready\":" << i.ready
      << ",\"feedback_id\":" << i.feedback.id << ",\"train\":" << i.feedback.train
      << ",\"redirect\":" << i.feedback.redirect << ",\"call\":" << i.feedback.call
      << ",\"ret\":" << i.feedback.ret << ",\"res_pc\":" << json_quote(hex64(i.feedback.resolution.pc))
      << ",\"res_target\":" << json_quote(hex64(i.feedback.resolution.target))
      << ",\"res_taken\":" << i.feedback.resolution.taken
      << ",\"res_mispredict\":" << i.feedback.resolution.mispredict
      << ",\"confirmed_train\":[" << i.training.id << ',' << unsigned(i.training.kind)
      << ',' << json_quote(hex64(i.training.pc)) << ',' << json_quote(hex64(i.training.target))
      << ',' << i.training.taken << ',' << i.training.dir_valid << ',' << i.training.dir_row
      << ',' << i.training.dir_counter << ',' << i.training.l1_valid << ',' << i.training.l1_way
      << ',' << i.training.l1_counter << ']'
      << ",\"link\":" << json_quote(hex64(i.feedback.link)) << ",\"commit\":" << i.commit
      << ",\"commit_pc\":" << json_quote(hex64(i.commit_pc)) << ",\"errors\":" << i.response.errors
      << ",\"words\":[";
    for (unsigned k = 0; k < n; ++k) {
        if (k)
            s << ',';
        s << i.response.words[k];
    }
    s << "],\"causes\":[";
    for (unsigned k = 0; k < n; ++k) {
        if (k)
            s << ',';
        s << i.response.causes[k];
    }
    s << "]}";
    return s.str();
}
std::string outputs_json(const Outputs &o, unsigned n) {
    std::ostringstream s;
    s << "{\"request\":" << o.request << ",\"address\":" << json_quote(hex64(o.address))
      << ",\"response_ready\":" << o.response_ready << ",\"write\":" << o.write << ",\"valid\":" << o.valid
      << ",\"early_flush\":" << o.early_flush << ",\"branch_ready\":" << o.branch_ready
      << ",\"bundle\":" << bundle_json(o.bundle, n) << '}';
    return s.str();
}
} // namespace len5::frontend
