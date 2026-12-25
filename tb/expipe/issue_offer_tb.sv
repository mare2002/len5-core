`include "len5_typedef.svh"
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module issue_offer_tb #(
  parameter int unsigned ISSUE_WIDTH = 4,
  parameter bit DECODE_SPILL = 0
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;
  localparam int unsigned FetchWidth = 8;
  localparam int unsigned SecondLane = ISSUE_WIDTH > 1 ? 1 : 0;

  function automatic len5_cfg configuration();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.LEN5_MULTIPLE_ISSUES  = FetchWidth;
    cfg.ISSUE_WIDTH           = ISSUE_WIDTH;
    cfg.ISSUE_DECODE_SPILL_EN = DECODE_SPILL;
    cfg.IQ_DEPTH              = 32;
    cfg.ROB_DEPTH             = 64;
    return build_config(cfg);
  endfunction
  localparam len5_cfg Cfg = configuration();
  typedef `LEN5_ROB_IDX_T(Cfg) tag_t;
  typedef `LEN5_OP_DATA_T(Cfg) operand_t;
  typedef struct packed {
    logic [31:0] instruction;
    logic [63:0] pc;
    comm_type_t comm_type;
    logic rd_fp, rd_upd;
  } expected_t;

  logic clk = 0, rst_n = 0, flush = 0, resume = 0;
  logic fetch_valid = 0, fetch_ready, fetch_flush;
  logic [FetchWidth-1:0] fetch_fault = '0;
  logic fp_enabled = 1;
  logic                   [FetchWidth-1:0]       fetch_mask = '0;
  logic                   [FetchWidth-1:0][31:0] instructions = '0;
  `LEN5_FETCH_PRED_T(Cfg) predictions = '0;
  logic [ISSUE_WIDTH-1:0] execute_ready = '0, requests, offers, rob_ready = '0, grants;
  logic [ISSUE_WIDTH-1:0] writes, int_updates, fp_updates;
  tag_t [ISSUE_WIDTH-1:0] tail_tags, execute_tags;
  arch_idx_t [ISSUE_WIDTH-1:0][2:0] src_arch;
  operand_t [ISSUE_WIDTH-1:0][2:0] src;
  operand_t [ISSUE_WIDTH-1:0] operands1, operands2;
  issue_eu_t  [  ISSUE_WIDTH-1:0]       assigned_units;
  logic       [  ISSUE_WIDTH-1:0][63:0] execute_pc;
  rob_entry_t [  ISSUE_WIDTH-1:0]       rob_data;
  instr_t     [  ISSUE_WIDTH-1:0]       issued_instr;
  tag_t                                 tail = '0;
  bit         [             31:0]       register_busy = '0;
  tag_t                                 register_tag       [           32];
  logic       [             63:0]       register_value     [           32];
  bit         [Cfg.ROB_DEPTH-1:0]       result_ready = '0;
  logic       [             63:0]       result_value       [Cfg.ROB_DEPTH];
  expected_t                            expected           [            $];
  expected_t                            incoming           [   FetchWidth];
  int accepted = 0, accepted_execution = 0, stalled_offers = 0, cycles = 0;
  logic [63:0] csr_operand;
  logic [63:0] next_pc = 64'hfedc_ba98_0001_0000;

  for (genvar k = 0; k < ISSUE_WIDTH; k++) begin : gen_mock_lookups
    assign tail_tags[k]      = tail + tag_t'(k);
    assign int_updates[k] = grants[k] && writes[k] && !rob_data[k].rd_fp;
    assign fp_updates[k]  = grants[k] && writes[k] && rob_data[k].rd_fp;

    for (genvar j = 0; j < 3; j++) begin : gen_sources
      logic [REG_IDX_LEN-1:0] idx;
      tag_t tag;
      logic busy;

      assign idx = src_arch[k][j][REG_IDX_LEN-1:0];
      assign tag = register_tag[idx];
      assign busy = register_busy[idx] && idx != 0;
      assign src[k][j].rob_idx = tag;
      assign src[k][j].ready = !busy || result_ready[tag];
      assign src[k][j].value = busy ? result_value[tag] : register_value[idx];
    end
  end

  issue_stage #(
    .Len5Cfg(Cfg)
  ) dut (
    .read_data_i       ('0),
    .pending_i         ('0),
    .csr_busy_i        ('0),
    .serial_o          (),
    .csr_read_o        (),
    .read_addr_o       (),
    .clk_i                    (clk),
    .rst_ni                   (rst_n),
    .flush_i                  (flush),
    .fetch_valid_i            (fetch_valid),
    .fetch_ready_o            (fetch_ready),
    .fetch_valid_instr_i      (fetch_mask),
    .fetch_instr_i            (instructions),
    .fetch_pred_i             (predictions),
    .fetch_cfi_base_i('0),
    .fetch_ras_checkpoint_i('0), .comm_ras_checkpoint_o(),
    .fetch_bp_meta_i('0), .fetch_history_ptr_i('0), .comm_history_ptr_o(), .comm_bp_meta_o(),
    .comm_cfi_id_o(),
    .fetch_except_raised_i    (fetch_fault),
    .fetch_except_code_i      ({FetchWidth{E_I_ACCESS_FAULT}}),
    .fetch_mis_flush_o        (fetch_flush),
    .src_arch_o               (src_arch),
    .src_i                    (src),
    .issue_write_o            (writes),
    .comm_operand_o           (csr_operand),
    .ex_ready_i               (execute_ready),
    .ex_mis_i                 (1'b0),
    .ex_req_o                 (requests),
    .ex_valid_o               (offers),
    .ex_assigned_eu_o         (assigned_units),
    .ex_eu_ctl_o              (),
    .ex_frm_o                 (),
    .ex_rs1_o                 (operands1),
    .ex_rs2_o                 (operands2),
    .ex_rs3_o                 (),
    .ex_imm_value_o           (),
    .ex_rob_idx_o             (execute_tags),
    .ex_curr_pc_o             (execute_pc),
    .ex_pred_taken_o          (),
    .comm_ready_i             (rob_ready),
    .comm_valid_o             (grants),
    .comm_resume_i            (resume),
    .comm_tail_idx_i          (tail_tags),
    .comm_data_o              (rob_data),
    .comm_instr_o             (issued_instr),
    .csr_priv_mode_i          (csr_pkg::PRIV_MODE_M),
    .csr_fp_enabled_i         (fp_enabled)
  );

  // Predict the retirement class from the test program, independently of the
  // assigned execution unit and the issue decoder's control fields.
  function automatic expected_t expected_entry(int k);
    import instr_pkg::*;
    expected_t entry;

    entry.instruction = instructions[k];
    entry.pc          = predictions.first_pc + 64'(4 * k);
    entry.rd_fp       = 0;

    if (fetch_fault[k]) begin
      entry.comm_type = COMM_TYPE_EXCEPT;
    end else begin
      casez (instructions[k])
        ADDI, LUI, FMV_X_W, FMV_X_D, FCLASS_S, FCLASS_D: entry.comm_type = COMM_TYPE_INT_RF;
        FEQ_S, FCVT_L_D: entry.comm_type = COMM_TYPE_FP;
        FMV_W_X, FADD_D: begin
          entry.comm_type = COMM_TYPE_FP;
          entry.rd_fp     = 1;
        end
        LD: entry.comm_type = COMM_TYPE_LOAD;
        FLD: begin
          entry.comm_type = fp_enabled ? COMM_TYPE_LOAD : COMM_TYPE_EXCEPT;
          entry.rd_fp     = fp_enabled;
        end
        SD, FSD: entry.comm_type = COMM_TYPE_STORE;
        BEQ: entry.comm_type = COMM_TYPE_BRANCH;
        JAL, JALR: entry.comm_type = COMM_TYPE_JUMP;
        CSRRW, CSRRSI: entry.comm_type = COMM_TYPE_CSR;
        MRET: entry.comm_type = COMM_TYPE_MRET;
        ECALL, EBREAK, 32'hffff_ffff: entry.comm_type = COMM_TYPE_EXCEPT;
        default: $fatal(1, "Missing test classification for %08x", instructions[k]);
      endcase
    end

    entry.rd_upd = entry.rd_fp || ((|entry.instruction[11:7]) && entry.comm_type inside
        {COMM_TYPE_INT_RF, COMM_TYPE_LOAD, COMM_TYPE_FP, COMM_TYPE_JUMP, COMM_TYPE_CSR});
    return entry;
  endfunction

  always_comb begin : predict_bundle
    for (int k = 0; k < FetchWidth; k++) begin
      incoming[k] = '0;

      if (fetch_valid && fetch_mask[k]) incoming[k] = expected_entry(k);
    end
  end

  task automatic tick;
    logic [ISSUE_WIDTH-1:0] saved_grants, saved_updates;
    rob_entry_t [ISSUE_WIDTH-1:0] saved_data;
    tag_t       [ISSUE_WIDTH-1:0] saved_tags;
    int                           count;
    #4;
    saved_grants  = grants;
    saved_updates = int_updates;
    saved_data    = rob_data;
    saved_tags    = tail_tags;
    count         = $countones(grants);
    if (!rst_n || flush) begin
      expected.delete();
      assert (offers == '0 && grants == '0 && int_updates == '0 && fp_updates == '0)
      else $fatal(1, "Reset/flush allowed an offer or architectural allocation");
    end else begin
      if (fetch_valid && fetch_ready)
        for (int k = 0; k < FetchWidth; k++)
        if (fetch_mask[k]) expected.push_back(incoming[k]);
      assert ((grants & ~rob_ready) == '0)
      else $fatal(1, "ROB allocation ignored readiness");
      assert ((offers & execute_ready) == (grants & requests))
      else $fatal(1, "EU acceptance and ROB allocation disagree");
      assert (dut.iq_accepted == grants)
      else $fatal(1, "IQ popped an unaccepted offer");
      assert (((int_updates | fp_updates) & ~grants) == '0)
      else $fatal(1, "Register status updated without acceptance");
      for (int k = 0; k < ISSUE_WIDTH; k++) begin
        if (offers[k]) begin
          assert (rob_ready[k] && (k == 0 || grants[k-1]))
          else $fatal(1, "Offer crossed ROB backpressure or an unaccepted older lane");
          assert (expected.size() > k && issued_instr[k].raw == expected[k].instruction && execute_pc[k] == expected[k].pc)
          else $fatal(1, "Offered instruction moved or changed under backpressure");
          if (!execute_ready[k]) stalled_offers++;
        end
        if (grants[k]) begin
          assert ((int_updates[k] || fp_updates[k]) == rob_data[k].rd_upd && execute_tags[k] == tail_tags[k])
          else $fatal(1, "Accepted register-status identity differs from ROB allocation");
          if (k != 0)
            assert (grants[k-1])
            else $fatal(1, "Grant is not a program-order prefix");
        end
      end
      for (int k = 0; k < ISSUE_WIDTH; k++)
      if (grants[k]) begin
        expected_t entry;
        assert (expected.size() != 0)
        else $fatal(1, "Duplicate or unrequested ROB allocation");
        entry = expected.pop_front();
        assert (entry.instruction == issued_instr[k].raw && entry.pc == rob_data[k].instr_pc)
        else $fatal(1, "Accepted instructions lost program order");
        assert (rob_data[k].rd_idx == entry.instruction[11:7] && rob_data[k].comm_type == entry.comm_type &&
                rob_data[k].rd_fp == entry.rd_fp && fp_updates[k] == entry.rd_fp &&
                rob_data[k].rd_upd == entry.rd_upd)
        else $fatal(1, "Incorrect compact retirement metadata for %08x", entry.instruction);
        assert (rob_data[k].result.exception_or_redirect == (entry.comm_type == COMM_TYPE_EXCEPT) &&
                (entry.comm_type == COMM_TYPE_EXCEPT || rob_data[k].result.payload.flags.raw == '0))
        else $fatal(1, "Incorrect result payload at allocation for %08x", entry.instruction);
        accepted++;
        if (offers[k] && execute_ready[k]) accepted_execution++;
      end
    end
    clk = 1;
    #1;
    if (!rst_n || flush) begin
      tail          = '0;
      register_busy = '0;
      result_ready  = '0;
      for (int r = 0; r < 32; r++) begin
        register_tag[r] = '0;
        if (!rst_n) register_value[r] = r == 0 ? 0 : 64'h1000 + 64'(r * 16);
      end
      foreach (result_value[i]) result_value[i] = '0;
    end else begin
      for (int k = 0; k < ISSUE_WIDTH; k++)
      if (saved_grants[k]) begin
        result_ready[saved_tags[k]] = saved_data[k].res_ready;
        result_value[saved_tags[k]] = '0;
        if (saved_updates[k] && saved_data[k].rd_idx != 0) begin
          register_busy[saved_data[k].rd_idx] = 1;
          register_tag[saved_data[k].rd_idx]  = saved_tags[k];
        end
      end
      tail = tail + tag_t'(count);
    end
    #5;
    clk = 0;
    cycles++;
  endtask

  function automatic logic [31:0] addi(int destination_reg, int source_reg, int immediate);
    return (32'(immediate) << 20) | (32'(source_reg) << 15) | (32'(destination_reg) << 7) | 32'h13;
  endfunction

  task automatic send_bundle(input int count, input logic [FetchWidth-1:0][31:0] words);
    bit sent;
    sent         = 0;
    instructions = words;
    fetch_mask   = FetchWidth'((1 << count) - 1);
    // Each synthetic bundle must fit within one aligned fetch window.
    if (int'(next_pc[4:2]) + count > FetchWidth) next_pc = (next_pc + 31) & ~64'd31;
    predictions = '{first_pc: next_pc, default: '0};
    fetch_valid = 1;
    for (int tries = 0; tries < 80 && !sent; tries++) begin
      #1;
      sent = fetch_ready;
      tick();
    end
    assert (sent)
    else $fatal(1, "Fetch bundle never accepted");
    fetch_valid = 0;
    next_pc += 64'(4 * count);
  endtask

  task automatic wait_queued(input int count);
    for (int tries = 0; tries < 80 && $countones(dut.iq_valid) < count; tries++) tick();
    assert ($countones(dut.iq_valid) >= count)
    else $fatal(1, "Decode/IQ never exposed expected instructions");
  endtask

  task automatic drain(input int goal);
    execute_ready = '1;
    rob_ready     = '1;
    for (int tries = 0; tries < 80 && accepted != goal; tries++) tick();
    assert (accepted == goal && expected.size() == 0)
    else $fatal(1, "Accepted count/IQ drain mismatch");
    repeat (5) tick();
    assert (offers == '0 && grants == '0)
    else $fatal(1, "Consumed instructions reappeared");
  endtask

  task automatic clear_pipeline;
    flush       = 1;
    fetch_valid = 0;
    resume      = 0;
    tick();
    flush         = 0;
    execute_ready = '0;
    rob_ready     = '0;
    tick();
  endtask

  initial begin
    logic [FetchWidth-1:0][31:0] words;
    int                          before_count;
    tag_t                        producer_tag;
    repeat (2) tick();
    rst_n = 1;
    tick();

    // Mixed ALU/load/store candidates include a same-bundle producer chain.
    words        = '0;
    words[0]     = addi(5, 1, 1);
    words[1]     = addi(6, 5, 2);
    words[2]     = 32'h00033383;  // LD x7,0(x6)
    words[3]     = 32'h00733423;  // SD x7,8(x6)
    words[4]     = addi(8, 7, 3);
    words[5]     = 32'h00833483;  // LD x9,8(x6)
    words[6]     = 32'h00833823;  // SD x8,16(x6)
    words[7]     = addi(10, 9, 4);
    before_count = accepted;
    send_bundle(FetchWidth, words);
    wait_queued(ISSUE_WIDTH);
    repeat (3) begin
      tick();
      assert (offers == '0 && grants == '0 && int_updates == '0)
      else $fatal(1, "ROB backpressure did not suppress offers");
    end
    // Old contents of the candidate ROB tags must not satisfy a bundle dependency.
    result_ready = '1;
    foreach (result_value[i]) result_value[i] = 64'hbad;
    rob_ready        = '1;
    execute_ready    = '1;
    execute_ready[0] = 0;
    #1;
    assert (offers == ISSUE_WIDTH'(1) && grants == '0)
    else $fatal(1, "Head offer depends on its own EU readiness");
    if (ISSUE_WIDTH > 1)
      assert (!dut.rs1_bundle[SecondLane])
      else $fatal(1, "Dependency used an unaccepted older ROB tag");
    repeat (5) tick();
    if (ISSUE_WIDTH > 1) begin
      execute_ready[0]          = 1;
      execute_ready[SecondLane] = 0;
      producer_tag              = tail_tags[0];
      #1;
      assert (offers == ISSUE_WIDTH'(3) && grants == ISSUE_WIDTH'(1))
      else $fatal(1, "Younger stalled offer did not follow older acceptance");
      assert (!operands1[SecondLane].ready && operands1[SecondLane].rob_idx == producer_tag)
      else $fatal(1, "Bundle consumer used stale data instead of accepted producer identity");
      tick();
      execute_ready = '0;
      #1;
      assert (offers[0] && !operands1[0].ready && operands1[0].rob_idx == producer_tag)
      else $fatal(1, "Stalled consumer lost the accepted older producer tag after IQ pop");
      repeat (2) tick();
    end
    drain(before_count + FetchWidth);

    // ROB readiness also gates the stalled lane after an older acceptance.
    clear_pipeline();
    words = '0;
    for (int k = 0; k < FetchWidth; k++) words[k] = addi(k + 8, 1, k);
    before_count = accepted;
    send_bundle(ISSUE_WIDTH, words);
    wait_queued(ISSUE_WIDTH);
    rob_ready     = '1;
    execute_ready = '1;
    if (ISSUE_WIDTH > 1) begin
      rob_ready[SecondLane] = 0;
      #1;
      assert (offers == ISSUE_WIDTH'(1) && grants == ISSUE_WIDTH'(1))
      else $fatal(1, "Offer crossed a blocked ROB lane");
      tick();
    end
    drain(before_count + ISSUE_WIDTH);

    // Every physical lane must offer independently of its own execution readiness.
    for (int blocked = 0; blocked < ISSUE_WIDTH; blocked++) begin
      clear_pipeline();
      before_count = accepted;
      send_bundle(ISSUE_WIDTH, words);
      wait_queued(ISSUE_WIDTH);
      rob_ready              = '1;
      execute_ready          = '1;
      execute_ready[blocked] = 0;
      #1;
      assert (offers == ISSUE_WIDTH'((1 << (blocked + 1)) - 1) &&
              grants == ISSUE_WIDTH'((1 << blocked) - 1))
      else $fatal(1, "Offer/acceptance prefix changed at blocked lane %0d", blocked);
      tick();
      execute_ready = '0;
      #1;
      assert (offers == ISSUE_WIDTH'(1) && grants == '0)
      else $fatal(1, "Blocked instruction was consumed when older lanes advanced");
      tick();
      drain(before_count + ISSUE_WIDTH);
    end

    // LUI now uses the ALU. Its dependent must wait for the assigned producer.
    clear_pipeline();
    words        = '0;
    words[0]     = 32'h123452b7;
    words[1]     = addi(6, 5, 7);
    before_count = accepted;
    send_bundle(2, words);
    wait_queued(ISSUE_WIDTH > 1 ? 2 : 1);
    rob_ready     = '1;
    execute_ready = '0;
    #1;
    assert (offers[0] && !grants[0] && !rob_data[0].res_ready &&
            assigned_units[0] == EU_INT_ALU && operands1[0].value == 0 &&
            operands2[0].ready && operands2[0].value == 64'h12345000);
    producer_tag = tail_tags[0];
    execute_ready[0] = 1;
    #1;
    if (ISSUE_WIDTH > 1)
      assert (offers[SecondLane] && !grants[SecondLane] && !operands1[SecondLane].ready &&
              operands1[SecondLane].rob_idx == producer_tag);
    tick();
    execute_ready = '0;
    #1;
    assert (offers[0] && !operands1[0].ready && operands1[0].rob_idx == producer_tag);
    result_ready[producer_tag] = 1;
    result_value[producer_tag] = 64'h12345000;
    repeat (3) tick();
    assert (operands1[0].ready && operands1[0].value == 64'h12345000);
    drain(before_count + 2);

    // Self-read, WAW, RAW and a discarded x0 write across partial bundles.
    clear_pipeline();
    words        = '0;
    words[0]     = addi(5, 5, 1);
    words[1]     = addi(5, 5, 2);
    words[2]     = addi(0, 5, 3);
    words[3]     = addi(6, 0, 4);
    before_count = accepted;
    send_bundle(4, words);
    wait_queued(ISSUE_WIDTH < 4 ? ISSUE_WIDTH : 4);
    rob_ready     = '1;
    execute_ready = '1;
    while (accepted < before_count + 4) begin
      #1;
      for (int lane = 0; lane < ISSUE_WIDTH; lane++) begin
        if (grants[lane]) begin
          case (accepted - before_count + lane)
            0: assert (operands1[lane].ready && operands1[lane].value == register_value[5]);
            1: assert (!operands1[lane].ready && operands1[lane].rob_idx == 0);
            2: assert (!operands1[lane].ready && operands1[lane].rob_idx == 1 && !writes[lane]);
            3: assert (operands1[lane].ready && operands1[lane].value == 0);
            default: $fatal(1, "Extra issue grant");
          endcase
        end
      end
      assert (|grants);
      tick();
    end
    drain(before_count + 4);

    // CSR uses serialized allocation, then keeps its successor stalled until commit resumes it.
    clear_pipeline();
    words        = '0;
    words[0]     = 32'h305093f3;  // CSRRW x7,mtvec,x1
    words[1]     = addi(8, 7, 1);
    before_count = accepted;
    send_bundle(2, words);
    wait_queued(ISSUE_WIDTH > 1 ? 2 : 1);
    repeat (6) tick();
    assert (offers == '0 && grants == '0)
    else $fatal(1, "CSR ignored ROB backpressure");
    rob_ready = '1;
    #1;
    assert (grants[0] && csr_operand == register_value[1])
    else $fatal(1, "CSR allocation lost the register operand");
    for (int tries = 0; tries < 20 && accepted == before_count; tries++) tick();
    assert (accepted == before_count + 1 && offers == '0)
    else $fatal(1, "Serialized CSR allocation failed");
    repeat (5) tick();
    assert (accepted == before_count + 1 && offers == '0)
    else $fatal(1, "CSR successor issued before commit resume");
    // Model the CSR's architectural read result becoming visible at commit.
    register_value[7] = 64'hcafe;
    register_busy[7]  = 0;
    resume            = 1;
    tick();
    resume = 0;
    for (int tries = 0; tries < 10 && !offers[0]; tries++) tick();
    assert (offers[0] && operands1[0].ready && operands1[0].value == 64'hcafe && grants == '0)
    else $fatal(1, "CSR successor did not resume with the committed operand");
    drain(before_count + 2);

    // The CSR immediate comes from the instruction even when the same-numbered
    // register has a pending producer.
    clear_pipeline();
    register_busy[1] = 1;
    words[0] = 32'h3050e3f3;  // CSRRSI x7,mtvec,1
    send_bundle(1, words);
    wait_queued(1);
    repeat (4) tick();
    rob_ready = '1;
    #1;
    assert (grants[0] && !offers[0] && writes[0] && issued_instr[0].r.rs1 == 1)
    else $fatal(1, "Immediate CSR waited for an unrelated register");
    tick();

    // Compare FP operations with and without FFLAGS effects, including those
    // writing integers. Exercise load, store and control-flow classes as well.
    for (int batch = 0; batch < 2; batch++) begin
      clear_pipeline();
      if (batch == 0) begin
        words[0] = 32'he000_00d3;  // FMV.X.W x1,f0
        words[1] = 32'he200_0153;  // FMV.X.D x2,f0
        words[2] = 32'he000_11d3;  // FCLASS.S x3,f0
        words[3] = 32'he200_1253;  // FCLASS.D x4,f0
        words[4] = 32'ha000_22d3;  // FEQ.S x5,f0,f0
        words[5] = 32'hc220_0353;  // FCVT.L.D x6,f0
        words[6] = 32'hf000_0053;  // FMV.W.X f0,x0
        words[7] = 32'h0200_00d3;  // FADD.D f1,f0,f0
      end else begin
        words[0] = 32'h0001_3007;  // FLD f0,0(x2)
        words[1] = 32'h0001_3027;  // FSD f0,0(x2)
        words[2] = 32'h0001_3003;  // LD x0,0(x2)
        words[3] = 32'h0000_0063;  // BEQ x0,x0,0
        words[4] = 32'h0040_00ef;  // JAL x1,4
        words[5] = 32'h0000_8067;  // JALR x0,x1,0
        words[6] = addi(7, 1, 1);
        words[7] = 32'h3020_0073;  // MRET
      end
      before_count = accepted;
      send_bundle(FetchWidth, words);
      drain(before_count + FetchWidth);
    end

    // Each fault takes the serialized grant with no execution or rename.
    for (int kind = 0; kind < 5; kind++) begin
      except_code_t cause;
      clear_pipeline();
      cause = E_ILLEGAL_INSTRUCTION;
      case (kind)
        0: begin
          cause    = E_I_ACCESS_FAULT;
          words[0] = addi(5, 1, 1);
        end  // injected fetch fault
        1: words[0] = 32'hffff_ffff;   // illegal instruction
        2: words[0] = 32'h0001_3007;   // FLD f0,0(x2) while FP is disabled
        3: begin
          cause    = E_ENV_CALL_MMODE;
          words[0] = 32'h0000_0073;  // ECALL
        end
        4: begin
          cause    = E_BREAKPOINT;
          words[0] = 32'h0010_0073;  // EBREAK
        end
        default: $fatal(1, "Unknown fault case");
      endcase
      fetch_fault[0] = kind == 0;
      fp_enabled     = kind != 2;
      words[1]       = addi(6, 1, 1);
      send_bundle(2, words);
      fetch_fault = '0;
      wait_queued(ISSUE_WIDTH > 1 ? 2 : 1);
      repeat (4) tick();
      rob_ready     = '1;
      execute_ready = '1;
      #1;
      assert (grants == ISSUE_WIDTH'(1) && offers == '0 && !writes[0] &&
              rob_data[0].res_ready && rob_data[0].result.exception_or_redirect &&
              rob_data[0].result.payload.except_code == cause)
      else $fatal(1, "Faulting instruction dispatched or lost its cause, case %0d", kind);
      tick();
      repeat (2) tick();
      assert (grants == '0 && offers == '0)
      else $fatal(1, "Younger instruction escaped after an exception");
    end
    fp_enabled = 1;

    // A pending offer is canceled by flush and never pops or updates status.
    clear_pipeline();
    words        = '0;
    words[0]     = addi(9, 1, 9);
    before_count = accepted;
    send_bundle(1, words);
    wait_queued(1);
    rob_ready     = '1;
    execute_ready = '0;
    #1;
    assert (offers[0] && !grants[0]);
    clear_pipeline();
    rob_ready     = '1;
    execute_ready = '1;
    repeat (8) tick();
    assert (accepted == before_count && expected.size() == 0 && offers == '0 && grants == '0)
    else $fatal(1, "Flushed offer was later accepted");
    assert (stalled_offers >= 8 && accepted_execution > 0)
    else
      $fatal(
          1, "Missing offer coverage: stalled=%0d accepted=%0d", stalled_offers, accepted_execution
      );
    $display(
        "PASS issue offer ISSUE_WIDTH=%0d DECODE_SPILL=%0d accepted=%0d stalled_offers=%0d cycles=%0d",
        ISSUE_WIDTH, DECODE_SPILL, accepted, stalled_offers, cycles);
    $finish;
  end
endmodule
