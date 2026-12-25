// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

// Four ALUs share local outputs 1,3. Four FP lanes share 0,2. Exercise
// nonconsecutive local IDs and a permutation of the destination channels.
module arith_cdb_tb;
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg configuration();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;

    cfg.ISSUE_WIDTH     = 4;
    cfg.NUM_CDB         = 4;
    cfg.ALU_NUM_UNITS   = 4;
    cfg.FPU_NUM_UNITS   = 4;
    cfg.ALU_ISSUE_WIDTH = 4;
    cfg.FPU_ISSUE_WIDTH = 4;
    cfg.ALU_RR_ARBITER  = 0;
    cfg.FPU_RR_ARBITER  = 1;
    cfg.FPU_USE_FIFO    = 1;
    cfg.BB_COMMIT_EN    = 1;
    cfg.CDB_ROWS        = '0;
    cfg.CDB_ROWS[0][1:0] = {cdb_pair(PORT_ALU, 3), PORT_LOAD};
    cfg.CDB_ROWS[1][1:0] = {PORT_FPU, PORT_STORE};
    cfg.CDB_ROWS[2][1:0] = {cdb_pair(PORT_ALU, 1), PORT_BR};
    cfg.CDB_ROWS[3][2:0] = {PORT_DIV, cdb_pair(PORT_FPU, 2), PORT_MUL};
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = configuration();
  localparam int unsigned Sources = 4 * CDB_SOURCE_COUNT;
  typedef `LEN5_CDB_DATA_T(Cfg) cdb_t;
  typedef `LEN5_OP_DATA_T(Cfg) op_t;
  typedef `LEN5_ROB_IDX_T(Cfg) tag_t;

  bit clk, rst_n, merge, wake;
  logic [7:0] kill;
  logic [3:0] issue_alu, issue_fp, alu_ready, fp_ready;
  logic [3:0] alu_req, fp_req, alu_take, fp_take;
  op_t [3:0] rs1, rs2, rs3;
  tag_t [3:0] alu_tag, fp_tag;

  logic [3:0] fp_valid;
  logic [3:0][2:0] fp_slot;
  logic [3:0][XLEN-1:0] a, b, c, fp_result;
  csr_pkg::fcsr_fflags_t [3:0] flags;
  cdb_t [3:0] alu_data, fp_data, bus;
  cdb_t [Sources-1:0] payload;
  logic [Sources-1:0] request, grant;
  logic [3:0] valid, ready, accept;
  bit [11:4] seen;
  int unsigned expected_channel[4:11];
  logic [XLEN-1:0] expected_value[4:11];
  csr_pkg::fcsr_fflags_t expected_flags[4:11];

  always #5 clk = ~clk;

  alu_unit #(
    .Len5Cfg(Cfg)
  ) u_alu (
    .clk_i               (clk),
    .rst_ni              (rst_n),
    .flush_i             (1'b0),
    .block_mode_i        (1'b1),
    .issue_block_i       ('0),
    .kill_i              (kill),
    .merge_i             (merge),
    .absorbed_i          (3'd0),
    .survivor_i          (3'd2),
    .issue_valid_i       (issue_alu),
    .issue_ready_o       (alu_ready),
    .issue_eu_ctl_i      ({4{ALU_ADD}}),
    .issue_rs1_i         (rs1),
    .issue_rs2_i         (rs2),
    .issue_dest_rob_idx_i(alu_tag),
    .cdb_ready_i         (alu_take),
    .cdb_valid_o         (alu_req),
    .cdb_data_o          (alu_data),
    .cdb_valid_i         (accept),
    .cdb_data_i          (bus)
  );

  // Zero-latency FP response model with distinguishable flags per unit.
  arith_rs_fpu #(
    .Len5Cfg(Cfg)
  ) u_fp (
    .clk_i               (clk),
    .rst_ni              (rst_n),
    .flush_i             (1'b0),
    .block_mode_i        (1'b1),
    .issue_block_i       ({4{3'd1}}),
    .kill_i              (kill),
    .merge_i             (merge),
    .absorbed_i          (3'd0),
    .survivor_i          (3'd2),
    .issue_valid_i       (issue_fp),
    .issue_ready_o       (fp_ready),
    .issue_eu_ctl_i      ('0),
    .issue_frm_i         ('0),
    .issue_rs1_i         (rs1),
    .issue_rs2_i         (rs2),
    .issue_rs3_i         (rs3),
    .issue_dest_rob_idx_i(fp_tag),
    .cdb_ready_i         (fp_take),
    .cdb_valid_o         (fp_req),
    .cdb_data_o          (fp_data),
    .cdb_valid_i         (accept),
    .cdb_data_i          (bus),
    .eu_ready_i          ('1),
    .eu_valid_i          (fp_valid),
    .eu_valid_o          (fp_valid),
    .eu_ready_o          (),
    .eu_rs_idx_i         (fp_slot),
    .eu_result_i         (fp_result),
    .eu_except_raised_i  ('0),
    .eu_except_code_i    ('0),
    .eu_fflags_i         (flags),
    .eu_ctl_o            (),
    .eu_frm_o            (),
    .eu_rs1_o            (a),
    .eu_rs2_o            (b),
    .eu_rs3_o            (c),
    .eu_rs_idx_o         (fp_slot)
  );

  for (genvar u = 0; u < 4; u++) begin : gen_unit
    assign fp_result[u] = a[u] + b[u] + c[u];
    assign flags[u]     = csr_pkg::fcsr_fflags_t'(1 << u);
    assign alu_take[u]  = grant[u*CDB_SOURCE_COUNT+int'(CDB_INT_ALU)];
    assign fp_take[u]   = grant[u*CDB_SOURCE_COUNT+int'(CDB_FPU)];
  end

  always_comb begin : sources
    request = '0;
    payload = '0;

    for (int p = 0; p < 4; p++) begin
      request[p*CDB_SOURCE_COUNT+int'(CDB_INT_ALU)] = alu_req[p];
      request[p*CDB_SOURCE_COUNT+int'(CDB_FPU)]     = fp_req[p];
      payload[p*CDB_SOURCE_COUNT+int'(CDB_INT_ALU)] = alu_data[p];
      payload[p*CDB_SOURCE_COUNT+int'(CDB_FPU)]     = fp_data[p];
    end

    for (int k = 0; k < 4; k++) begin
      int s;

      case (k)
        0: s = int'(CDB_LOAD_BUFFER);
        1: s = int'(CDB_STORE_BUFFER);
        2: s = int'(CDB_BRANCH_UNIT);
        default: s = int'(CDB_INT_MULT);
      endcase

      request[s]           = wake;
      payload[s].rob_idx   = tag_t'(k);
      payload[s].res_value = 64'd1 << k;
    end
  end

  assign accept = valid & ready;

  cdb #(
    .Len5Cfg(Cfg)
  ) u_cdb (
    .clk_i      (clk),
    .rst_ni     (rst_n),
    .flush_i    (1'b0),
    .rs_valid_i (request),
    .rs_ready_o (grant),
    .rs_data_i  (payload),
    .rob_ready_i(ready),
    .valid_o    (valid),
    .data_o     (bus)
  );

  // Bind each expected tag at the physical result port before arbitration.
  always @(posedge clk) begin : scoreboard
    int tag;

    if (rst_n) begin
      assert (!(|(alu_req & 4'b0101)) && !(|(fp_req & 4'b1010)));
      assert ({alu_data[0], alu_data[2], fp_data[1], fp_data[3]} == '0);
      assert (alu_take == {accept[0], 1'b0, accept[2], 1'b0} && fp_take == {1'b0, accept[3], 1'b0, accept[1]} || wake);

      for (int u = 0; u < 4; u++) begin
        if (u_alu.alu_rs_valid[u]) begin
          tag = int'(u_alu.u_arith_rs.data[u_alu.alu_rs_idx[u]].dest_rob_idx);
          expected_channel[tag] = u % 2 == 0 ? 2 : 0;
          expected_flags[tag] = '0;
        end

        if (fp_valid[u]) begin
          tag = int'(u_fp.data[fp_slot[u]].dest_rob_idx);
          expected_channel[tag] = u % 2 == 0 ? 1 : 3;
          expected_flags[tag] = csr_pkg::fcsr_fflags_t'(1 << u);
        end
      end

      for (int k = 0; k < 4; k++) begin
        if (!wake && valid[k]) begin
          tag = int'(bus[k].rob_idx);
          assert (tag inside {[4:11]} && !seen[tag] && k == expected_channel[tag]);
          assert (bus[k].res_value == expected_value[tag] && bus[k].flags.fflags == expected_flags[tag]);
          if (ready[k]) seen[tag] = 1;
        end
      end
    end
  end

  task automatic tick;
    @(negedge clk);
  endtask

  initial begin
    kill      = '0;
    ready     = '1;
    issue_alu = '0;
    issue_fp  = '0;
    rs1       = '0;
    rs2       = '0;
    rs3       = '0;

    for (int i = 0; i < 4; i++) begin
      alu_tag[i] = tag_t'(4+i);
      fp_tag[i]  = tag_t'(8+i);
      rs1[i].rob_idx = tag_t'(i);
      rs2[i].rob_idx = tag_t'((i+1)%4);
      rs3[i].rob_idx = tag_t'((i+2)%4);
      expected_value[4+i] = (64'd1 << i) + (64'd1 << ((i+1)%4));
      expected_value[8+i] = expected_value[4+i] + (64'd1 << ((i+2)%4));
    end

    repeat (2) tick();
    rst_n = 1;
    issue_alu = '1;
    tick();
    issue_alu = '0;
    issue_fp = '1;
    tick();
    issue_fp = '0;
    wake = 1;
    tick();
    wake = 0;
    ready = '0;
    assert (&u_alu.alu_rs_valid && &fp_valid);
    tick();
    assert (&valid);

    // Hold one ALU result while its peer group drains. A merge followed
    // by killing the old ID must leave every stalled result intact.
    merge = 1;
    ready = 4'b1011;
    tick();
    merge = 0;
    kill[0] = 1;
    assert (&valid && $countones(seen) == 3);
    tick();
    kill = '0;
    assert (valid == 4'b0100 && $countones(seen) == 6);
    repeat (3) tick();
    ready = '1;
    tick();
    assert (valid == 4'b0100);
    tick();
    assert (valid == '0 && &seen);
    $display("PASS sparse ALU and FP outputs, independent stalls, simultaneous operand wakeup and merge");
    $finish;
  end
endmodule
