`include "len5_typedef.svh"
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module cdb_sources_case #(
  parameter int unsigned Scenario = 0
) (
  output logic done_o = 1'b0
);
  import len5_config_pkg::*;
  import expipe_pkg::*;

  // Independently specified rows, low byte first. The reference expands
  // these bytes into flat producer indices before it sees any requests.
  function automatic cdb_rows_t topology();
    cdb_rows_t rows;

    rows    = '0;
    rows[0] = 64'h060504;
    rows[1] = 64'h0c02;
    rows[2] = 64'h011403;
    rows[3] = 64'h1c07;

    case (Scenario)
      0, 1: rows = 512'h07060504030201;
      2: rows = 512'h07010c02_00000000_03060504;
      3: rows[0] = 64'h060504;
      4: rows[0] = 64'h050406;
      5: begin
        rows[0] = 64'h0504;
        rows[3] = 64'h1c0607;
      end
      6: begin
        rows[1] = 64'h02;
        rows[2] = 64'h010c03;
        rows[3] = 64'h07;
      end
      7: begin
        rows[0] = 64'h0605;
        rows[1] = 64'h0402;
        rows[2] = 64'h0103;
        rows[3] = 64'h0c07;
      end
      8: begin
        rows[0] = 64'h06050c;
        rows[1] = 64'h02;
        rows[2] = 64'h010403;
        rows[3] = 64'h07;
      end
      9: begin
        // A=ALU and B=MUL. The two local ports have opposite priority.
        rows[0] = 64'h0504;
        rows[1] = 64'h0c0d;
        rows[2] = 64'h0706030201;
        rows[3] = '0;
      end
      10: begin
        // One local hole and two ALU ports competing for the same row.
        rows[0] = 64'h06053c14;
        rows[1] = 64'h02;
        rows[2] = 64'h0103;
        rows[3] = 64'h07;
      end
      11: begin
        rows[4] = 64'h24;
        rows[5] = 64'h2c;
        rows[6] = 64'h34;
        rows[7] = 64'h3c;
      end
      default: rows = '0;
    endcase

    return rows;
  endfunction

  localparam cdb_rows_t Rows = topology();

  function automatic len5_cfg configuration();
    len5_user_cfg_t user_cfg;

    user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.MAX_EU_N = Scenario == 0 ? 6 : 8;
    user_cfg.ISSUE_WIDTH = Scenario == 11 ? 8 : 4;
    user_cfg.ALU_NUM_UNITS = Scenario == 11 ? 8 : 4;
    user_cfg.MULT_NUM_UNITS = Scenario == 9 ? 2 : 1;
    user_cfg.ROB_DEPTH = 64;

    case (Scenario)
      0, 1: user_cfg.NUM_CDB = 1;
      2: user_cfg.NUM_CDB = 2;
      11: user_cfg.NUM_CDB = 8;
      default: user_cfg.NUM_CDB = 4;
    endcase

    if (Scenario >= 4 && Scenario <= 10) user_cfg.CDB_ROWS = Rows;

    return build_config(user_cfg);
  endfunction

  localparam len5_cfg Cfg = configuration();
  localparam int unsigned Channels = Cfg.NUM_CDB;
  localparam int unsigned Inputs = Cfg.CDB_PORTS * CDB_SOURCE_COUNT;
  typedef `LEN5_CDB_DATA_T(Cfg) result_t;
  typedef `LEN5_ROB_IDX_T(Cfg) tag_t;

  logic clk = 0, rst_n = 0, flush = 0;
  logic [Inputs-1:0] request, accept, present;
  result_t [Inputs-1:0] payload;
  logic [Channels-1:0] valid, ready;
  result_t [Channels-1:0] result;

  cdb #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i      (clk),
    .rst_ni     (rst_n),
    .flush_i    (flush),
    .rs_valid_i (request),
    .rs_ready_o (accept),
    .rs_data_i  (payload),
    .rob_ready_i(ready),
    .valid_o    (valid),
    .data_o     (result)
  );

  for (genvar k = 0; k < Channels; k++) begin : gen_channel
    for (genvar r = 0; r < CDB_RANKS; r++) begin : gen_rank
      if (Rows[k][r] == 0) begin : gen_padding
        always @(posedge clk) begin
          assert (!dut.gen_channel[k].request[r] && !dut.gen_channel[k].accept[r]);
          assert (dut.gen_channel[k].payload[r] == '0);
        end
      end
    end
  end

  initial begin : scoreboard
    cdb_masks_t outputs, destinations;
    int source[Channels][CDB_RANKS];
    int held[Channels], selected[Channels];
    result_t previous[Channels];
    int accepted[Inputs], cancelled[Inputs], offered[Inputs];
    int n, trials, sequence_no, stalls, replacements, independent, four_wide, denied;
    logic [Inputs-1:0] expected, pending;
    logic [31:0] random_state;
    int in_row[Inputs];

    assert (CDB_SOURCE_COUNT == 7 && int'(CDB_STORE_BUFFER) == 0 && int'(CDB_LOAD_BUFFER) == 1 &&
            int'(CDB_BRANCH_UNIT) == 2 && int'(CDB_INT_ALU) == 3 && int'(CDB_INT_MULT) == 4 &&
            int'(CDB_INT_DIV) == 5 && int'(CDB_FPU) == 6);
    assert (Cfg.CDB_ROWS == Rows) else $fatal(1, "Topology %0d did not elaborate correctly", Scenario);

    outputs = '0;
    destinations = '0;
    present = '0;
    n = 0;
    held = '{default: -1};
    accepted = '{default: 0};
    cancelled = '{default: 0};
    offered = '{default: 0};

    for (int k = 0; k < Channels; k++) begin
      for (int r = 0; r < CDB_RANKS; r++) begin
        int code, station, port_idx;
        code = int'(Rows[k][r]);
        station = (code % 8) - 1;
        port_idx = code / 8;
        source[k][r] = station + 7 * port_idx;

        if (code != 0) begin
          outputs[station][port_idx] = 1;
          destinations[station][k] = 1;
          present[source[k][r]] = 1;
          in_row[n] = source[k][r];
          n++;
        end
      end
    end

    assert (outputs == Cfg.CDB_OUTPUTS && destinations == Cfg.CDB_MASK);
    trials = 1 << n;
    random_state = 32'h6c656e35 + Scenario;
    stalls = 0;
    independent = 0;
    replacements = 0;
    four_wide = 0;
    sequence_no = 0;
    denied = 0;
    pending = '0;
    payload = '0;

    // Enumerate all active request combinations. During the second pass,
    // sources hold all losing transactions through randomized stalls.
    for (int cycle = -1; cycle < trials + 1032; cycle++) begin
      rst_n = cycle != -1 && cycle != trials + 256;
      flush = cycle == trials + 640;
      ready = '1;
      request = ~present;

      if (cycle < trials) begin
        for (int p = 0; p < n; p++) request[in_row[p]] = cycle[p];
      end else begin
        request |= pending;
        random_state = {random_state[30:0], random_state[31] ^ random_state[21] ^ random_state[1] ^ random_state[0]};

        if (cycle < trials + 1024) begin
          ready = Channels'(random_state);
          for (int p = 0; p < n; p++) request[in_row[p]] |= random_state[p+8];

          // Hold rank one, offer rank zero, then kill and immediately
          // replace the held request while rank zero is still requesting.
          case (cycle - trials)
            0, 3: begin
              request = '0;
              request[source[0][1]] = 1;
              ready[0] = 0;
            end
            1, 4: begin
              request = '0;
              request[source[0][1]] = 1;
              request[source[0][0]] = 1;
              ready[0] = 0;
            end
            2, 5: begin
              request = pending;
              ready = '1;
              if (cycle == trials + 5) begin
                pending[source[0][1]] = 0;
                cancelled[source[0][1]]++;
              end
            end
            default: begin end
          endcase

          // A renewed rank zero can deny rank one indefinitely. Adjacent
          // idle channels cannot rescue the lower-priority transaction.
          if (cycle >= trials + 6 && cycle < trials + 39) begin
            request = '0;
            request[source[0][1]] = 1;
            request[source[0][0]] = cycle != trials + 38;
            ready = '1;
          end
        end
      end

      for (int p = 0; p < Inputs; p++) begin
        if (pending[p] && !request[p]) cancelled[p]++;
        if (request[p] && !pending[p]) begin
          sequence_no++;
          payload[p].rob_idx = tag_t'(p + sequence_no);
          payload[p].res_value = (cycle < trials && $countones(request & present) == 1) ?
                                 '0 : {32'(p), sequence_no};
          payload[p].except_raised = sequence_no[0];
          payload[p].except_code = sequence_no[0] ? len5_pkg::E_ST_ACCESS_FAULT : len5_pkg::E_UNKNOWN;
          payload[p].flags.raw = sequence_no[4:0];
          if (present[p]) offered[p]++;
        end
      end

      #1;
      expected = '0;

      for (int k = 0; k < Channels; k++) begin
        selected[k] = -1;

        if (rst_n && !flush) begin
          for (int r = CDB_RANKS - 1; r >= 0; r--) begin
            if (source[k][r] >= 0 && request[source[k][r]]) selected[k] = source[k][r];
          end

          if (held[k] >= 0) begin
            if (request[held[k]] && payload[held[k]] == previous[k]) selected[k] = held[k];
            else replacements++;
          end
        end

        assert (valid[k] == (selected[k] >= 0))
        else $fatal(1, "Wrong valid in scenario %0d cycle %0d row %0d", Scenario, cycle, k);

        held[k] = -1;

        if (selected[k] >= 0) begin
          assert (result[k] === payload[selected[k]])
          else $fatal(1, "Wrong data in scenario %0d cycle %0d row %0d rank source %0d", Scenario, cycle, k, selected[k]);

          if (ready[k]) begin
            assert (!expected[selected[k]]);
            expected[selected[k]] = 1;
          end else begin
            held[k] = selected[k];
            previous[k] = payload[selected[k]];
            stalls++;
          end
        end else assert (result[k] == '0);
      end

      assert (accept == expected) else $fatal(1, "Wrong return grant in scenario %0d cycle %0d", Scenario, cycle);
      if (cycle >= trials + 6 && cycle < trials + 39) begin
        assert (valid == Channels'(1));
        if (!accept[source[0][1]]) denied++;
        else assert (cycle == trials + 38);
      end

      if (|(valid & ~ready) && |accept) independent++;
      if ($countones(accept) >= 4) four_wide++;

      clk = 1;
      #1;
      pending = request & present & ~expected;

      for (int p = 0; p < Inputs; p++) begin
        if (expected[p]) accepted[p]++;
        if ((cycle < trials || !rst_n || flush) && pending[p]) cancelled[p]++;
      end

      if (cycle < trials || !rst_n || flush) pending = '0;
      clk = 0;
    end

    assert (pending == '0 && stalls > 0 && replacements > 0 && denied == 32);
    if (Channels > 1) assert (independent > 0);
    if (Channels >= 4 && Scenario != 9) assert (four_wide > 0);

    for (int p = 0; p < Inputs; p++) begin
      assert (offered[p] == accepted[p] + cancelled[p]);
      assert ((accepted[p] != 0) == present[p]);
    end

    $display("PASS CDB scenario=%0d channels=%0d combinations=%0d stalls=%0d independent=%0d denied=%0d",
             Scenario, Channels, trials, stalls, independent, denied);
    done_o = 1;
  end
endmodule

module cdb_sources_tb;
  logic [11:0] done;

  for (genvar i = 0; i < 12; i++) begin : gen_case
    cdb_sources_case #(
      .Scenario(i)
    ) dut (
      .done_o(done[i])
    );
  end

  initial begin
    wait (&done);
    $finish;
  end

  initial begin
    #50000;
    $fatal(1, "CDB source test timed out");
  end
endmodule
