`include "len5_typedef.svh"
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module fetch_prediction_unit_tb;
  import len5_pkg::*;
  import len5_config_pkg::*;
  import fetch_pkg::*;
  import tb_fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.LEN5_MULTIPLE_ISSUES = 4;
    user_cfg.BP.RAS_EN = 1'b0;
    return build_config(user_cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  logic clk = 1'b0;
  logic rst_n = 1'b0;
  always #5 clk = ~clk;

  fetch_fault_ras_witness u_fault_ras (
    .clk_i(clk)
  );

  instr_t [3:0] instr;
  logic [3:0] active, delivered, fault;
  logic bundle_valid, downstream_ready, correction, accepted_correction;
  prediction_t [3:0] early, l0, final_pred;
  cfi_kind_t [3:0] early_kind, l0_kind;
  logic [3:0] dir_valid, dir_taken;
  logic [2:0] history_count;
  logic history_taken;
  logic [63:0] correction_pc;

  short_prediction_t [3:0] compact_early, compact_l0;
  logic [3:0] delivered_taken;
  aligned_pc_t indirect_target;
  for (genvar lane = 0; lane < 4; lane++) begin : gen_predictions
    assign compact_early[lane] = '{hit: early[lane].hit, taken: early[lane].taken,
        kind: early_kind[lane], offset: short_offset_t'((early[lane].target - early[lane].pc) >> 2)};
    assign compact_l0[lane] = '{hit: l0[lane].hit, taken: l0[lane].taken,
        kind: l0_kind[lane], offset: short_offset_t'((l0[lane].target - l0[lane].pc) >> 2)};
    assign final_pred[lane] = '{pc: early[lane].pc, hit: delivered_taken[lane], taken: delivered_taken[lane],
        target: !delivered_taken[lane] ? '0 : instr[lane].raw == 32'h00010067 ?
            {indirect_target, 2'b0} : correction_pc};
  end

  typedef `LEN5_FETCH_TARGETS_T(Cfg) targets_t;
  typedef `LEN5_FETCH_STEERING_T(Cfg, targets_t) steering_t;
  steering_t steering;
  logic [1:0] first_slot;
  logic first_taken;
  logic [63:0] followed_address;
  logic [3:0] extended;
  aligned_pc_t extended_address;
  always_comb begin
    first_taken = 0;
    first_slot = 0;
    followed_address = early[3].pc + 4;
    for (int i = 0; i < 4; i++) begin
      if (active[i] && early[i].hit && early[i].taken) begin
        first_taken = 1;
        first_slot = 2'(i);
        followed_address = early[i].target;
        break;
      end
    end
  end
  fetch_target_encoder #(.Len5Cfg(Cfg)) u_encoder (
    .active_i(active), .primary_i(compact_early), .l0_i(compact_l0), .extended_i(extended),
    .extended_target_i(extended_address), .first_taken_i(first_taken), .first_slot_i(first_slot),
    .first_pred_i(compact_early[first_slot]), .first_extended_i(first_taken && extended[first_slot]),
    .followed_i(followed_address[63:2]), .steering_o(steering)
  );

  fetch_prediction_unit #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(1'b0),
    .instr_i(instr), .instr_valid_i(bundle_valid), .issue_ready_i(downstream_ready),
    .valid_instr_i(active), .except_raised_i(fault),
    .bundle_pc_i(early[0].pc), .steering_i(steering),
    .action_id_i('0), .safe_frontier_i('1), .restore_ras_i(1'b0), .restore_cut_i('1),
    .restore_ras_checkpoint_i('0), .ras_checkpoint_o(),
    .dir_valid_i(dir_valid), .dir_taken_i(dir_taken),
    .history_count_o(history_count), .history_taken_o(history_taken),
    .valid_instr_o(delivered), .taken_o(delivered_taken), .indirect_target_o(indirect_target),
    .redirect_valid_o(correction), .discard_younger_o(accepted_correction),
    .redirect_pc_o(correction_pc)
  );

  // The reference evaluates encoded instruction semantics in order. It keeps
  // the path fetched by the primary predictor separate from delivered lanes.
  task automatic check_bundle(input int sample);
    logic [63:0] followed, successor, lane_pc;
    logic [3:0] expected_mask, expected_taken;
    logic expected_history_taken;
    int expected_history_count, alternate_slot, followed_slot;
    alternate_slot = -1;
    followed_slot = -1;

    followed = early[3].pc + 64'd4;
    successor = followed;
    expected_mask = '0;
    expected_taken = '0;
    expected_history_count = 0;
    expected_history_taken = 1'b0;
    for (int i = 0; i < 4; i++) begin
      if (active[i] && early[i].hit && early[i].taken) begin
        followed_slot = i;
        followed = early[i].target;
        break;
      end
    end
    for (int i = 0; i < 4; i++) begin
      if (active[i] && (early[i].hit && early_kind[i] == CF_JALR ? early[i].taken :
          l0[i].hit && l0[i].taken && l0_kind[i] == CF_JALR)) begin
        alternate_slot = i;
        break;
      end
    end
    // A fault, branch exit or any jump ends delivery, including a JALR miss.
    for (int i = 0; i < 4; i++) begin
      logic l1_matches, l0_matches, taken;
      logic [63:0] target;
      if (!active[i]) continue;
      lane_pc = early[i].pc;
      expected_mask[i] = 1'b1;
      if (fault[i]) begin
        successor = lane_pc + 64'd4;
        break;
      end
      case (instr[i].raw)
        32'h00000663: begin // beq x0,x0,+12
          expected_history_count++;
          l1_matches = early[i].hit && early_kind[i] == CF_BRANCH;
          l0_matches = l0[i].hit && l0_kind[i] == CF_BRANCH;
          taken = dir_valid[i] ? dir_taken[i] :
                l1_matches ? early[i].taken : l0_matches && l0[i].taken;
          if (!taken) continue;
          expected_taken[i] = 1'b1;
          expected_history_taken = 1'b1;
          successor = lane_pc + 64'd12;
          break;
        end
        32'h0080006f, 32'h0020006f: begin // aligned JAL +8 and misaligned JAL +2
          expected_taken[i] = instr[i].raw == 32'h0080006f;
          successor = lane_pc + (expected_taken[i] ? 64'd8 : 64'd4);
          break;
        end
        32'h00010067: begin // jalr x0,0(x2), no RAS hint
          l1_matches = early[i].hit && early_kind[i] == CF_JALR;
          l0_matches = l0[i].hit && l0_kind[i] == CF_JALR;
          target = l1_matches ? early[i].target : l0[i].target;
          taken = l1_matches ? early[i].taken : l0_matches && l0[i].taken;
          expected_taken[i] = taken && target[1:0] == '0 &&
              (i == alternate_slot || (i == followed_slot && early_kind[i] == CF_JALR));
          successor = expected_taken[i] ? target : lane_pc + 64'd4;
          break;
        end
        default: ;
      endcase
    end
    assert (delivered == expected_mask && history_count == 3'(expected_history_count) &&
            history_taken == expected_history_taken)
      else $fatal(1, "Delivery or branch history mismatch in sample %0d", sample);
    assert (correction == (successor != followed) &&
            accepted_correction == (downstream_ready && successor != followed) &&
            correction_pc == successor)
      else $fatal(1, "Corrected successor mismatch in sample %0d", sample);
    for (int i = 0; i < 4; i++) begin
      prediction_t expected;
      expected = '{pc: early[i].pc, hit: expected_taken[i],
                   target: expected_taken[i] ? successor : 64'd0, taken: expected_taken[i]};
      assert (final_pred[i] == expected)
        else $fatal(1, "Prediction payload mismatch in sample %0d lane %0d", sample, i);
    end
  endtask

  // RISC-V hint table, indexed by rd and rs1 in {x0, x1, x5} order.
  initial begin : check_ras_hints
    localparam logic [2:0][4:0] regs = {5'd5, 5'd1, 5'd0};
    localparam ras_action_t [2:0][2:0] expected = '{
      '{RAS_PUSH, RAS_POP_PUSH, RAS_PUSH},
      '{RAS_POP_PUSH, RAS_PUSH, RAS_PUSH},
      '{RAS_POP, RAS_POP, RAS_NONE}
    };
    instr_t jump;
    for (int rd = 0; rd < 3; rd++) begin
      for (int rs1 = 0; rs1 < 3; rs1++) begin
        jump.raw = {12'h004, regs[rs1], 3'b000, regs[rd], 7'h67};
        assert (cfi_kind(jump) == CF_JALR && ras_action(jump, CF_JALR) == expected[rd][rs1]);
      end
      jump.raw = {20'b0, regs[rd], 7'h6f};
      assert (cfi_kind(jump) == CF_JAL && ras_action(jump, CF_JAL) == (rd == 0 ? RAS_NONE : RAS_PUSH));
    end
  end

  initial begin
    // Start at slot 1. A false BTB hit there must expose the JAL in slot 2.
    for (int i = 0; i < 4; i++) begin
      instr[i].raw = 32'h00000013;
      early[i] = '{pc: 64'h1000 + 64'(i * 4), default: '0};
    end
    active = 4'b1110;
    early_kind = '{CF_NONE, CF_JAL, CF_BRANCH, CF_NONE};
    instr[2].raw = 32'h008000ef;  // jal x1, +8
    early[1].hit = 1'b1;
    early[1].taken = 1'b1;
    early[1].target = 64'h1080;
    repeat (2) @(negedge clk);
    rst_n = 1'b1;
    bundle_valid = 1'b1;
    #1;
    assert (correction && !accepted_correction && delivered == 4'b0110);
    assert (!final_pred[1].taken && final_pred[2].taken && final_pred[2].target == 64'h1010);
    downstream_ready = 1'b1;
    #1;
    assert (accepted_correction && correction_pc == 64'h1010);

    // Correct successor already followed, even though the delivery mask changes.
    early[1].taken = 1'b0;
    #1;
    assert (!correction && delivered == 4'b0110);

    // A fetch fault in the preceding lane remains visible and blocks the JAL.
    fault[1] = 1'b1;
    #1;
    assert (correction && delivered == 4'b0010 && !final_pred[1].taken);
    assert (correction_pc == 64'h1008);

    // The nonfaulting conditional with a wrong BTB target uses the decoded target.
    fault = '0;
    instr[1].raw = 32'h00000663;  // beq x0, x0, +12
    early[1].taken = 1'b1;
    early[1].target = 64'h1020;
    #1;
    assert (correction && delivered == 4'b0010 && final_pred[1].taken);
    assert (final_pred[1].target == 64'h1010);
    $display("PASS fetch predecode raw suffix, corrected target, and fault boundary");

    // Repeat every bundle with and without acceptance. Fixed PRNG seed makes
    // a lane, target and fault combination reproducible across simulators.
    begin
      logic [31:0] random_bits;
      random_bits = 32'h27d4eb2f;
      for (int sample = 0; sample < 8192; sample++) begin
        @(negedge clk);
        active = 4'hf << sample[1:0];
        for (int i = 0; i < 4; i++) begin
          random_bits ^= random_bits << 13;
          random_bits ^= random_bits >> 17;
          random_bits ^= random_bits << 5;
          case (random_bits[2:0])
            3'd0, 3'd1: instr[i].raw = 32'h00000663;
            3'd2: instr[i].raw = 32'h0080006f;
            3'd3: instr[i].raw = 32'h0020006f;
            3'd4: instr[i].raw = 32'h00010067;
            default: instr[i].raw = 32'h00000013;
          endcase
          early_kind[i] = cfi_kind_t'(random_bits[4:3]);
          l0_kind[i] = cfi_kind_t'(random_bits[6:5]);
          early[i].hit = random_bits[7];
          early[i].taken = random_bits[8];
          early[i].target = 64'h1000 + (64'(random_bits[14:9]) << 2);
          l0[i] = '{pc: early[i].pc, hit: random_bits[15], taken: random_bits[16],
                    target: 64'h1000 + (64'(random_bits[22:17]) << 2)};
          dir_valid[i] = random_bits[23];
          dir_taken[i] = random_bits[24];
          fault[i] = &random_bits[28:25];
        end
        downstream_ready = 1'b0;
        #1;
        check_bundle(sample);
        downstream_ready = 1'b1;
        #1;
        check_bundle(sample);
      end
    end
    $display("PASS fetch predecode semantic oracle on 8192 bundles, stalled and accepted");
    $finish;
  end
endmodule

// An instruction-fetch exception carries the returned encoding but must
// suppress its control-flow semantics and leave the live RAS entry intact.
module fetch_fault_ras_witness (
  input logic clk_i
);
  import len5_pkg::*;
  import len5_config_pkg::*;
  import fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.LEN5_MULTIPLE_ISSUES = 1;
    user_cfg.BP.RAS_EN = 1'b1;
    return build_config(user_cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  logic rst_n, valid, fault;
  instr_t [0:0] instruction;
  prediction_t [0:0] fetched, prediction;
  logic delivered, history_count;

  logic final_taken;
  logic [63:0] successor;
  aligned_pc_t final_indirect;
  assign prediction[0] = '{pc: fetched[0].pc, hit: final_taken, taken: final_taken,
      target: final_taken ? (instruction[0].raw == 32'h00008067 ? {final_indirect, 2'b0} : successor) : '0};

  typedef `LEN5_FETCH_TARGETS_T(Cfg) targets_t;
  typedef `LEN5_FETCH_STEERING_T(Cfg, targets_t) steering_t;
  steering_t steering;
  always_comb begin
    steering = '0;
    steering.targets.format = FIRST_FULL_NO_ALT;
    steering.targets.wide_data = aligned_pc_t'((fetched[0].pc + 4) >> 2);
  end
  fetch_prediction_unit #(.Len5Cfg(Cfg)) dut (
    .clk_i, .rst_ni(rst_n), .flush_i(1'b0), .instr_valid_i(valid), .instr_i(instruction),
    .issue_ready_i(1'b1), .valid_instr_i(1'b1), .except_raised_i(fault),
    .bundle_pc_i(fetched[0].pc), .steering_i(steering),
    .dir_valid_i('0), .dir_taken_i('0), .action_id_i('0), .safe_frontier_i('1),
    .restore_ras_i(1'b0), .restore_cut_i('1), .restore_ras_checkpoint_i('0),
    .ras_checkpoint_o(), .valid_instr_o(delivered), .taken_o(final_taken), .indirect_target_o(final_indirect),
    .history_count_o(history_count), .history_taken_o(), .redirect_valid_o(),
    .discard_younger_o(), .redirect_pc_o(successor)
  );

  task automatic offer(logic [63:0] pc, logic [31:0] word, logic except_raised);
    @(negedge clk_i);
    fetched[0] = '{pc: pc, default: '0};
    instruction[0].raw = word;
    fault = except_raised;
    valid = 1'b1;
    #1;
  endtask

  initial begin
    rst_n = 1'b0;
    valid = 1'b0;
    repeat (2) @(negedge clk_i);
    rst_n = 1'b1;
    offer(64'h1000, 32'h008000ef, 1'b0); // jal x1, +8
    assert (prediction[0].taken && prediction[0].target == 64'h1008);
    offer(64'h2000, 32'h008000ef, 1'b1);
    assert (delivered && !prediction[0].taken && !history_count);
    offer(64'h2004, 32'h00008067, 1'b1); // ret
    assert (delivered && !prediction[0].taken && !history_count);
    offer(64'h2008, 32'h00008067, 1'b0);
    assert (prediction[0].taken && prediction[0].target == 64'h1004)
    else $fatal(1, "A faulting call or return changed the live RAS target");
    offer(64'h200c, 32'h00008067, 1'b0);
    assert (!prediction[0].taken) else $fatal(1, "Exactly one return address must remain after faults");
    valid = 1'b0;
    $display("PASS raw faulting JAL and RET preserve speculative RAS and history");
  end
endmodule
