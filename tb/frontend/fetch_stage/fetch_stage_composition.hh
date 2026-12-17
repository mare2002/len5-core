// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
#pragma once
#include "fetch_stage_components.hh"
namespace len5::frontend {
struct Inputs {
    bool rst_n = true, flush = false, flush_bpu = false, grant = false, response_valid = false, ready = true;
    fetchmem::Payload response;
    Feedback feedback;
    Training training;
    Recovery recovery;
    bool bus_canceled = false;
    uint64_t safe_cfi = UINT64_MAX, confirmation_cfi = UINT64_MAX;
    early::Operation confirmation_action = early::Operation::None;
    bool commit = false;
    uint64_t commit_pc = 0;
    std::string reason;
};
struct Outputs {
    bool request = false, response_ready = false, write = false, valid = false, early_flush = false,
         branch_ready = false;
    uint64_t address = 0;
    Bundle bundle;
};
struct Expected {
    Field request, address, response_ready, write, valid, early_flush, branch_ready, mask;
    std::array<fetchmem::ExpectedLane, MaxLanes> lanes;
};
struct CompositionPlan {
    Expected expected;
    pcgen::Inputs pi;
    pcgen::Transition pt;
    early::Stimulus es;
    early::Expected ee;
    early::Transition et;
    fetchmem::Stimulus ms;
    fetchmem::Transition mt;
    HierarchicalPredictor::Lookup lookup;
    std::optional<uint64_t> next_delayed_successor;
    uint64_t next_cfi = 0;
    Bundle transfer, dispatched;
    bool a = false, d = false, early = false, uncertain = false;
    unsigned row = 0, q = 0, answers = 0, output = 0, start = 0;
};
struct FlowStats {
    uint64_t accepted = 0, responded = 0, transferred = 0, dispatched = 0, canceled = 0, early = 0;
};
class Composition {
    Config cfg_;
    pcgen::ReferenceModel pc_;
    early::ReferenceModel eju_;
    fetchmem::ReferenceModel memory_;
    HierarchicalPredictor bpu_;
    std::deque<Bundle> output_;
    struct Snapshot {
        HierarchicalPredictor::Lookup targets;
        HierarchicalPredictor::Direction direction;
        uint64_t history_position = 0;
    };
    std::map<uint64_t, Snapshot> snapshots_;
    std::optional<uint64_t> delayed_successor_;
    uint64_t history_ = 0, history_position_ = 0;
    uint64_t next_cfi_ = 0;
    bool initialized_ = false, released_ = false, in_reset_ = false;
    uint64_t next_id_ = 1, epoch_ = 0;

  public:
    FlowStats stats;
    Composition(Config, const std::string &ras_order = "updated");
    void input_change(const Inputs &);
    CompositionPlan plan(const Inputs &, uint64_t) const;
    std::optional<PredictorUpdate> edge(const Inputs &, const CompositionPlan &);
    uint64_t next_id() const { return next_id_; }
    uint64_t epoch() const { return epoch_; }
    size_t pending() const {
        const auto &memory = memory_.state();
        // Receipt conservation starts at bus acceptance. Discarded entries
        // remain on the bus only to drain responses and were counted at cut.
        size_t live = memory.completed.size() + memory.answers.size() + output_.size();
        for (const auto &owner : memory.outstanding)
            live += !owner.discarded;
        return live;
    }
    const HierarchicalPredictor &predictor() const { return bpu_; }
    uint64_t history() const { return history_; }
    const early::State &ras() const { return eju_.state(); }
    pcgen::Field cursor() const { return pc_.cursor(); }
    const fetchmem::State &memory_state() const { return memory_.state(); }
};
std::string inputs_json(const Inputs &, unsigned);
std::string outputs_json(const Outputs &, unsigned);
std::string bundle_json(const Bundle &, unsigned);
} // namespace len5::frontend
