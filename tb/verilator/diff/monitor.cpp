#include "monitor.hh"
#include "diff_layout.hh"
#include "vector_bits.hh"
#include <algorithm>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string_view>
#include <utility>
#include <verilated_vpi.h>
namespace len5::diff {
namespace {
const std::string top = "TOP.tb_bare.", backend = top + "i_len5_datapath.u_backend.",
                  issue = backend + "u_issue_stage.", comm = backend + "u_commit_stage.",
                  lsu = backend + "u_exec_stage.u_load_store_unit.", lb = lsu + "u_load_buffer.",
                  sb = lsu + "u_store_buffer.";
const std::map<uint32_t, std::string> csr_signals = {
    {0x003, "fcsr"}, {0x300, "mstatus"}, {0x305, "mtvec"}, {0x340, "mscratch"},
    {0x341, "mepc"}, {0x342, "mcause"},  {0x343, "mtval"}};
// A group owns stable path/field bindings. Resolve XML metadata and VPI handles
// on first use, then read fresh values on every observation (never cache values
// across edges). Keys are views into the heap-owned Binding strings.
class Signals {
    struct Binding {
        std::string signal, field, path;
        const Layout &layout;
        BitField bits;
        std::vector<vpiHandle> handles;
        Binding(const std::string &prefix, std::string_view s, std::string_view f)
            : signal(s), field(f), path(prefix + signal), layout(find_layout(path)) {
            const auto it = layout.fields.find(field);
            if (it == layout.fields.end())
                throw std::runtime_error("no elaborated field: " + path + "." + field);
            bits = it->second;
            if (bits.width > 64)
                throw std::runtime_error("field wider than 64 bits: " + path + "." + field);
            handles.resize(layout.unpacked ? layout.high - layout.low + 1 : 1, nullptr);
        }
        static const Layout &find_layout(const std::string &path) {
            const auto it = layouts.find(path);
            if (it == layouts.end())
                throw std::runtime_error("no elaborated signal layout: " + path);
            return it->second;
        }
        ~Binding() {
            for (auto h : handles)
                if (h)
                    vpi_release_handle(h);
        }
        uint64_t read(int index) {
            auto f = bits;
            if (index != -1 || layout.unpacked) {
                if (index < layout.low || index > layout.high)
                    throw std::runtime_error("array index outside elaborated bounds: " + path);
                if (!layout.unpacked)
                    f.offset += (index - layout.low) * layout.stride;
            }
            auto &h = handles[layout.unpacked ? index - layout.low : 0];
            if (!h) {
                auto resolved = vpi_handle_by_name(const_cast<char *>(path.c_str()), nullptr);
                if (!resolved)
                    throw std::runtime_error("missing exposed Verilator signal: " + path);
                if (layout.unpacked) {
                    auto elem = vpi_handle_by_index(resolved, index);
                    vpi_release_handle(resolved);
                    resolved = elem;
                    if (!resolved)
                        throw std::runtime_error("missing exposed array element: " + path);
                }
                if (unsigned(vpi_get(vpiSize, resolved)) != layout.width) {
                    vpi_release_handle(resolved);
                    throw std::runtime_error("VPI/XML width mismatch: " + path);
                }
                h = resolved;
            }
            s_vpi_value value{};
            value.format = vpiVectorVal;
            vpi_get_value(h, &value);
            uint64_t result = 0;
            if (!vector_bits(value.value.vector, f.offset, f.width, result))
                throw std::runtime_error("unknown exposed bit: " + path);
            return result;
        }
    };
    using Key = std::pair<std::string_view, std::string_view>;
    std::map<Key, std::unique_ptr<Binding>> bindings_;

  public:
    const std::string prefix;
    explicit Signals(std::string p) : prefix(std::move(p)) {}
    uint64_t get(std::string_view signal, std::string_view field = "", int index = -1) {
        auto it = bindings_.find({signal, field});
        if (it == bindings_.end()) {
            auto binding = std::make_unique<Binding>(prefix, signal, field);
            const Key key{binding->signal, binding->field};
            it = bindings_.emplace(key, std::move(binding)).first;
        }
        return it->second->read(index);
    }
};
unsigned access_size(uint64_t type) {
    if (type == enum_values.at("L_BYTE") || type == enum_values.at("L_BYTE_U") || type == enum_values.at("S_BYTE"))
        return 1;
    if (type == enum_values.at("L_HALFWORD") || type == enum_values.at("L_HALFWORD_U") || type == enum_values.at("S_HALFWORD"))
        return 2;
    if (type == enum_values.at("L_WORD") || type == enum_values.at("L_WORD_U") || type == enum_values.at("S_WORD"))
        return 4;
    if (type == enum_values.at("L_DOUBLEWORD") || type == enum_values.at("S_DOUBLEWORD"))
        return 8;
    throw std::runtime_error("invalid LSU access type");
}
} // namespace
struct Monitor::Impl {
    Signals top_signals{top}, issue_signals{issue}, comm_signals{comm}, rob_signals{comm + "u_rob."},
        lb_signals{lb}, sb_signals{sb}, branch_signals{backend + "u_exec_stage.u_branch_unit."},
        csr_signals_{backend + "u_csrs."}, backend_signals{backend},
        map_signals{backend + "u_rename_map."}, prf_signals{backend + "u_physical_reg_file."};
    SpikeReference spike;
    Checker checker;
    std::vector<std::unique_ptr<Signals>> stations;
    struct Operands { uint64_t rs1, rs2, rs3; };
    std::map<uint64_t, Operands> execution_operands;
    std::map<uint64_t, uint64_t> load_bases;
    std::string fault;
    bool injected = false;
    const bool blocks = constants.at("tb_bare.Len5Cfg.BB_COMMIT_EN");
    std::set<uint64_t> posted;
    std::string isa() {
        std::string value = "RV64I";
        if (constants.at("tb_bare.Len5Cfg.LEN5_M_EN"))
            value += 'M';
        if (constants.at("tb_bare.Len5Cfg.LEN5_F_EN"))
            value += 'F';
        if (constants.at("tb_bare.Len5Cfg.LEN5_D_EN"))
            value += 'D';
        return value;
    }
    std::map<uint32_t, uint64_t> csr_state() {
        std::map<uint32_t, uint64_t> values;
        for (const auto &[addr, sig] : csr_signals) {
            if (addr == 3 && !constants.at("tb_bare.Len5Cfg.LEN5_F_EN") &&
                !constants.at("tb_bare.Len5Cfg.LEN5_D_EN"))
                continue;
            values[addr] = csr_signals_.get(sig);
        }
        return values;
    }
    Impl(const std::string &image, const std::string &output, Config cfg, const std::string &f)
        : spike(image, constants.at("tb_bare.Len5Cfg.BOOT_PC"), isa(), csr_state(),
                MemoryMap{constants.at("tb_bare.TbCfg.SERIAL_ADDR"), constants.at("tb_bare.TbCfg.EXIT_ADDR"),
                          constants.at("tb_bare.TbCfg.IMEM_BASE_ADDR"),
                          constants.at("tb_bare.TbCfg.MEMORY_BACKEND") != 0 ? constants.at("tb_bare.TbCfg.IMEM_SIZE_BYTES") : 0,
                          constants.at("tb_bare.TbCfg.DMEM_BASE_ADDR"),
                          constants.at("tb_bare.TbCfg.MEMORY_BACKEND") != 0 ? constants.at("tb_bare.TbCfg.DMEM_SIZE_BYTES") : 0,
                          constants.at("tb_bare.Len5Cfg.MMAP_MASK")} ),
          checker(spike, output, cfg), fault(f) {
        if (constants.at("tb_bare.Len5Cfg.LEN5_C_EN") ||
            constants.at("tb_bare.Len5Cfg.LEN5_A_EN") ||
            constants.at("tb_bare.Len5Cfg.ONLY_DOUBLEWORD_MEM_ACCESSES"))
            throw std::runtime_error(
                "unsupported compressed/atomic/aligned-doubleword-memory configuration");
        if (!f.empty() && f != "operand" && f != "cdb" && f != "register" && f != "store")
            throw std::runtime_error("unknown --diff-fault");
        if (blocks && f == "operand")
            throw std::runtime_error("operand injection requires conventional retirement");
        for (const auto &[path, l] : layouts)
            if (path.size() > 5 && path.substr(path.size() - 5) == ".data" &&
                l.fields.count("dest_rob_idx") &&
                layouts.count(path.substr(0, path.size() - 4) + "cdb_valid_o"))
                stations.push_back(std::make_unique<Signals>(path.substr(0, path.size() - 4)));
        // Count physical stations: the unified LSU still contains both LQ and SQ.
        const auto count = 4 + constants.at("tb_bare.Len5Cfg.LEN5_M_EN") +
                           constants.at("tb_bare.Len5Cfg.LEN5_DIV_EN") +
                           bool(constants.at("tb_bare.Len5Cfg.LEN5_F_EN") ||
                                constants.at("tb_bare.Len5Cfg.LEN5_D_EN"));
        if (stations.size() != count)
            throw std::runtime_error("execution-unit observation/configuration mismatch");
    }
    bool inject(const std::string &f) {
        if (!injected && fault == f) {
            injected = true;
            return true;
        }
        return false;
    }
    uint32_t store_index(uint64_t tag) {
        const auto index = sb_signals.get("head_idx");
        return tag == index ? index : no_index;
    }
    void block_store(Stamp t) {
        const auto index = top_signals.get("dp2mem_store_tag");
        if (index != sb_signals.get("mem_idx") || !posted.insert(index).second)
            throw std::runtime_error("duplicate or incorrect external store tag");
        bool prepared = sb_signals.get("data", "block_mode", index);
        if (inject("store"))
            prepared = !prepared;
        checker.drain_store(prepared, top_signals.get("dp2mem_store_addr"),
                            top_signals.get("dp2mem_store_be"), top_signals.get("dp2mem_store_wdata"), t);
    }
    void publication(Stamp t) {
        const auto count = backend_signals.get("bb_trace_count");
        for (unsigned i = 0; i < count && !checker.stopped(); ++i) {
            auto field = [&](const char *name) { return backend_signals.get("bb_trace", name, i); };
            const bool write = field("write");
            auto value = field("value");
            if (write && (inject("register") || inject("cdb")))
                value ^= 1;
            checker.publish(field("tag"), field("pc"), field("instruction"), field("rd"), write,
                            value, field("fault"), t, field("fp"), true);
        }
    }
    void rise(Stamp t) {
        // Commit outputs refer to the OLD commit register at this edge. Process before reuse/flush.
        if (comm_signals.get("retire_valid_o")) {
            auto pc = comm_signals.get("comm_reg_data", "data.instr_pc");
            auto insn = comm_signals.get("retire_instr", "raw");
            const auto rd = comm_signals.get("rd_idx_o");
            const bool write = comm_signals.get("rd_valid_o");
            auto value = backend_signals.get("comm_rf_rd_value");
            if (write && inject("register"))
                value ^= 1;
            const auto tag = comm_signals.get("rd_rob_idx_o");
            const bool exception = comm_signals.get("retire_except"), fp = comm_signals.get("rd_fp_o");
            if (blocks)
                checker.publish(tag, pc, insn, rd, write, value, exception, t, fp, false);
            else
                checker.commit(tag, pc, insn, rd, write, value, exception, t, fp);
        }
        if (blocks) {
            // External write and response can be simultaneous, including bypass.
            if (constants.at("tb_bare.TbCfg.MEMORY_BACKEND") != 0 &&
                top_signals.get("dp2mem_store_valid") && top_signals.get("mem2dp_store_ready") &&
                top_signals.get("dp2mem_store_we"))
                block_store(t);
            if (top_signals.get("mem2dp_store_valid") && top_signals.get("dp2mem_store_ready")) {
                if (!posted.erase(top_signals.get("mem2dp_store_tag")) ||
                    top_signals.get("mem2dp_store_except_raised"))
                    throw std::runtime_error("unexpected store completion or store fault");
            }
            if (comm_signals.get("cu_except_flush"))
                checker.stop("RTL trap/exception recovery is not yet synchronized with Spike", t, true);
            checker.tick(t);
            return;
        }
        const bool back_flush = comm_signals.get("cu_mis_flush"),
                   front_flush = issue_signals.get("iq_flush");
        // The emulator also captures requests on a flush edge. Save identity
        // before invalidating the LQ so the later response drains a tombstone.
        if (top_signals.get("dp2mem_load_valid") && top_signals.get("mem2dp_load_ready"))
            checker.load_request(top_signals.get("dp2mem_load_tag"),
                                 top_signals.get("dp2mem_load_addr"),
                                 top_signals.get("dp2mem_load_be"), t);
        if (back_flush) {
            unsigned waiting_divides = 0;
            for (const auto &station : stations)
                if (station->prefix.find("u_div_rs.") != std::string::npos)
                    for (unsigned i = 0; i < constants.at("tb_bare.Len5Cfg.DIV_RS_DEPTH"); ++i)
                        waiting_divides += station->get("curr_state", "", i) == enum_values.at("ARITH_S_EX_WAIT");
            checker.flush_backend(t, waiting_divides);
            load_bases.clear();
            execution_operands.clear();
        }
        if (front_flush)
            checker.flush_frontend(t);
        if (comm_signals.get("cu_except_flush")) {
            checker.stop("RTL trap/exception recovery is not yet synchronized with Spike", t, true);
            return;
        }
        if (top_signals.get("mem2dp_load_valid") && top_signals.get("dp2mem_load_ready"))
            checker.load_response(top_signals.get("mem2dp_load_tag"),
                                  top_signals.get("mem2dp_load_rdata"),
                                  top_signals.get("mem2dp_load_except_raised"), t);
        // Observe every accepted dispatch in program order before ROB tag reuse.
        if (!front_flush && !back_flush) {
            const auto accepted = rob_signals.get("alloc_count");
            for (unsigned lane = 0; lane < accepted; ++lane) {
                const auto rob = issue_signals.get("ex_rob_idx_o", "", lane);
                const auto insn = issue_signals.get("comm_instr_o", "raw", lane);
                checker.dispatch(rob, issue_signals.get("comm_data_o", "instr_pc", lane), insn,
                                 issue_signals.get("issue_data", "instr.r.rs1", lane),
                                 issue_signals.get("issue_data", "instr.r.rs2", lane),
                                 issue_signals.get("comm_data_o", "rd_idx", lane),
                                 issue_signals.get("comm_data_o", "rd_upd", lane), t,
                                 issue_signals.get("issue_data", "instr.r4.rs3", lane));
                const auto decoded = decode(insn);
                if (decoded.csr) {
                    const auto operand = decoded.csr_read ? issue_signals.get("ex_rs1_o", "value", lane)
                                                          : issue_signals.get("comm_operand_o");
                    checker.source_at_dispatch(rob, operand, t);
                }
            }
        }
        if (!back_flush) {
            for (auto *p : {&lb_signals, &sb_signals}) {
                const auto accepted = p->get("issue_valid_i") & p->get("issue_ready_o");
                const auto lanes = constants.at("tb_bare.Len5Cfg.LSU_ISSUE_WIDTH");
                for (unsigned lane = 0; lane < lanes; ++lane)
                    if (accepted & (uint64_t{1} << lane))
                        checker.allocate(p->get("issue_dest_rob_idx_i", "", lane),
                                         p->get(p == &sb_signals ? "insert_idx" : "new_idx", "", lane),
                                         p == &sb_signals, t);
            }
            if (branch_signals.get("rs_bu_valid") && branch_signals.get("bu_rs_ready")) {
                auto next = branch_signals.get("res_taken") ? branch_signals.get("res_target")
                                                            : branch_signals.get("link_addr");
                const auto rob = branch_signals.get("rs_bu_rob_idx");
                // The branch station replaces rs2 with the link before CDB acceptance.
                execution_operands[rob] = {
                    branch_signals.get("rs_bu_rs1"), branch_signals.get("rs_bu_rs2"), 0
                };
                checker.resolve_branch(rob, next,
                                       branch_signals.get("res_mispredicted"), t);
            }
            // The load buffer reuses rs1 storage after the address request is accepted.
            if (lb_signals.get("addr_accepted"))
                load_bases[lb_signals.get("adder_req_o", "tag")] = lb_signals.get("adder_req_o", "base");
            // Arithmetic stations reuse their first operand field for the result.
            // Save the values presented to each execution unit before that write.
            for (const auto &station : stations) {
                auto *p = station.get();
                const bool arithmetic = layouts.count(p->prefix + "ex_accepted") != 0 &&
                    layouts.count(p->prefix + "eu_rs1_o") != 0;
                if (arithmetic) {
                    const auto accepted = p->get("ex_accepted");
                    const auto units = layouts.at(p->prefix + "ex_accepted").width;
                    for (unsigned unit = 0; unit < units; ++unit) {
                        if (!(accepted & (uint64_t{1} << unit)))
                            continue;
                        const auto slot = p->get("ex_idx", "", unit);
                        const auto rob = p->get("data", "dest_rob_idx", slot);
                        execution_operands[rob] = {
                            p->get("eu_rs1_o", "", unit), p->get("eu_rs2_o", "", unit),
                            layouts.count(p->prefix + "eu_rs3_o") ?
                                p->get("eu_rs3_o", "", unit) : 0
                        };
                    }
                }
                // Each physical station output is independent. A valid bit
                // on one path cannot consume the ready bit of another.
                const auto transfers = p->get("cdb_valid_o") & p->get("cdb_ready_i");
                for (unsigned port = 0; (transfers >> port) != 0; ++port) {
                    if (!(transfers & (uint64_t{1} << port)))
                        continue;
                    const bool load = p->prefix == lb;
                    const bool branch = p->prefix == branch_signals.prefix + "u_branch_rs.";
                    auto idx = p->get(load ? "result_idx" :
                                      layouts.count(p->prefix + "cdb_idx") ? "cdb_idx" : "head_idx",
                                      "", arithmetic ? int(port) : -1);
                    const auto &fields = layouts.at(p->prefix + "data").fields;
                    const auto rob = p->get("cdb_data_o", "rob_idx", port);
                    Operands operands{};
                    if (arithmetic || branch) {
                        operands = execution_operands.at(rob);
                        execution_operands.erase(rob);
                    } else {
                        operands.rs1 = load ? load_bases.at(idx) :
                            p->get("data", fields.count("rs1.value") ? "rs1.value" : "rs1_value", idx);
                        operands.rs2 = fields.count("rs2.value") ? p->get("data", "rs2.value", idx) :
                            fields.count("rs2_value") ? p->get("data", "rs2_value", idx) : 0;
                    }
                    auto value = p->get("cdb_data_o", "res_value", port);
                    // Observation faults deliberately affect checker inputs only; RTL is untouched.
                    if (!injected && !fault.empty() && p->prefix.find("u_arith_rs.") != std::string::npos) {
                        // LUI uses the ALU but has no source to corrupt.
                        auto decoded = decode(comm_signals.get("trace_instr_q", "raw", rob));
                        if (decoded.use_rs1 && inject("operand"))
                            operands.rs1 ^= 1;
                        if (decoded.write && inject("cdb"))
                            value ^= 1;
                    }
                    if (load) {
                        auto size = access_size(p->get("data", "load_type", idx));
                        auto raw = p->get("data", "rs1_value", idx) >> (8 * p->get("data", "byte_offset", idx));
                        checker.memory(idx, false, p->get("data", "imm_addr_value", idx), size,
                                       (1u << size) - 1, raw, true, t);
                        load_bases.erase(idx);
                    }
                    checker.execute(rob, operands.rs1, operands.rs2, value,
                                    p->get("cdb_data_o", "except_raised", port),
                                    p->get("cdb_data_o", "except_code", port) ==
                                        enum_values.at("E_MISPREDICTION"),
                                    t, operands.rs3);
                }
            }
            for (auto *p : {&lb_signals, &sb_signals}) {
                if (p->get("adder_valid_i") && p->get("adder_ready_o")) {
                    auto idx = p->get("adder_ans_i", "tag");
                    auto size = access_size(
                        p->get("data", p == &sb_signals ? "store_type" : "load_type", idx));
                    // At address response, these are the two states with store data already ready.
                    const auto state = p == &sb_signals ? p->get("curr_state", "", idx) : 0;
                    const bool data_ready = p == &sb_signals &&
                        (state == enum_values.at("STORE_S_ADDR_REQ") || state == enum_values.at("STORE_S_ADDR_WAIT"));
                    checker.memory(idx, p == &sb_signals, p->get("adder_ans_i", "result"), size,
                                   (1u << size) - 1,
                                   p == &sb_signals ? p->get("data", "rs2_value", idx) : 0,
                                   data_ready, t,
                                   p->get("adder_ans_i", "except_raised"));
                }
            }
            // Pipelined dependencies can forward several loads alongside a memory request.
            // Observe each capture before any store can write on the falling edge.
            for (unsigned load_index = 0; load_index < constants.at("tb_bare.Len5Cfg.LDBUFF_DEPTH"); ++load_index) {
                if (lb_signals.get("lb_op", "", load_index) != enum_values.at("LOAD_OP_SAVE_FORWARD"))
                    continue;
                auto raw = lb_signals.get("forward_value", "", load_index);
                auto offset = lb_signals.get("forward_offset", "", load_index);
                checker.load_capture(load_index, raw >> (8 * offset), false, t);
            }
            if (constants.at("tb_bare.TbCfg.MEMORY_BACKEND") != 0 && sb_signals.get("mem_accepted")) {
                const auto index = sb_signals.get("head_idx");
                checker.authorize(index, sb_signals.get("data", "dest_rob_idx", index), t);
            }
        }
        // Observe acceptance into the input spill; the buffered bundle retains its identity.
        if (!front_flush && issue_signals.get("fetch_valid_i") &&
            issue_signals.get("fetch_ready_o")) {
            auto valid = issue_signals.get("fetch_valid_instr_i");
            const auto lanes = constants.at("tb_bare.Len5Cfg.LEN5_MULTIPLE_ISSUES");
            for (unsigned lane = 0; lane < lanes; ++lane)
                if (valid & (uint64_t{1} << lane))
                    checker.fetch(issue_signals.get("fetch_pred_i", "first_pc") + 4ULL * lane,
                                  issue_signals.get("fetch_instr_i", "", lane), t);
        }
        if (constants.at("tb_bare.TbCfg.MEMORY_BACKEND") != 0 &&
            top_signals.get("dp2mem_store_valid") && top_signals.get("mem2dp_store_ready") &&
            top_signals.get("dp2mem_store_we")) {
            auto index = store_index(top_signals.get("dp2mem_store_tag"));
            if (inject("store")) index = no_index;
            checker.external_store(index, top_signals.get("dp2mem_store_addr"),
                                   top_signals.get("dp2mem_store_be"),
                                   top_signals.get("dp2mem_store_wdata"), t);
        }
        // A zero-latency response follows its accepted external write observation.
        if (!back_flush && sb_signals.get("mem_done"))
            checker.store_response(store_index(sb_signals.get("mem_tag_i")),
                                   sb_signals.get("mem_except_raised_i"), t);
        // Follow the selected instruction into commit. Its ROB slot remains
        // reserved until architectural retirement or a squash.
        if (!back_flush && rob_signals.get("fifo_pop"))
            checker.transfer_to_commit(rob_signals.get("commit_idx"), t);
        checker.tick(t);
    }
};
Monitor::Monitor(const std::string &f, const std::string &o, Config c, const std::string &fault)
    : impl_(std::make_unique<Impl>(f, o, c, fault)) {}
Monitor::~Monitor() = default;
void Monitor::before_rising(Stamp t) {
    try {
        impl_->rise(t);
    } catch (const std::exception &e) {
        impl_->checker.stop(e.what(), t, true);
    }
}
void Monitor::after_rising(Stamp t) {
    try {
        if (impl_->blocks)
            impl_->publication(t);
        if (!impl_->checker.checkpoint_due())
            return;
        // Read the actual post-edge names and data, including a same-edge CSR write.
        auto read_arch = [&](unsigned arch) {
            if (!impl_->map_signals.get("confirmed_q", "valid", arch))
                return uint64_t{0};
            const auto phys = impl_->map_signals.get("confirmed_q", "phys", arch);
            return impl_->prf_signals.get("rf_data", "", phys);
        };
        std::array<uint64_t, 32> regs{};
        for (unsigned r = 0; r < 32; ++r)
            regs[r] = read_arch(r);
        std::array<uint64_t, 32> fp_regs{};
        const bool has_fp =
            constants.at("tb_bare.Len5Cfg.LEN5_F_EN") || constants.at("tb_bare.Len5Cfg.LEN5_D_EN");
        if (has_fp)
            for (unsigned r = 0; r < 32; ++r)
                fp_regs[r] = read_arch(32 + r);
        impl_->checker.checkpoint(regs, t, impl_->csr_state(), has_fp ? &fp_regs : nullptr);
    } catch (const std::exception &e) {
        impl_->checker.stop(e.what(), t, true);
    }
}
void Monitor::before_falling(Stamp t) {
    try {
        // memory_bare_emu writes on negedge(valid && we), independent of ready.
        if (constants.at("tb_bare.TbCfg.MEMORY_BACKEND") == 0 &&
            impl_->top_signals.get("dp2mem_store_valid") &&
            impl_->top_signals.get("dp2mem_store_we")) {
            if (impl_->blocks) {
                impl_->block_store(t);
                return;
            }
            const auto head = impl_->sb_signals.get("head_idx");
            if (impl_->sb_signals.get("mem_accepted"))
                impl_->checker.authorize(head, impl_->sb_signals.get("data", "dest_rob_idx", head), t);
            auto index = impl_->store_index(impl_->top_signals.get("dp2mem_store_tag"));
            if (impl_->inject("store"))
                index = no_index;
            impl_->checker.external_store(index, impl_->top_signals.get("dp2mem_store_addr"),
                                          impl_->top_signals.get("dp2mem_store_be"),
                                          impl_->top_signals.get("dp2mem_store_wdata"), t);
        }
    } catch (const std::exception &e) {
        impl_->checker.stop(e.what(), t, true);
    }
}
bool Monitor::stopped() const { return impl_->checker.stopped(); }
int Monitor::finish(bool normal, Stamp t, const std::string &original) {
    if (normal && !impl_->posted.empty() && !impl_->checker.stopped())
        impl_->checker.stop("simulation ended with unacknowledged writes still outstanding", t);
    impl_->checker.finish(normal, t);
    if (!original.empty())
        annotate(original, impl_->checker);
    std::cerr << "Differential verification: status " << impl_->checker.status() << "; "
              << impl_->checker.committed_count() << " commits; report "
              << impl_->checker.directory() << "/report.json\n";
    return impl_->checker.status();
}
} // namespace len5::diff
