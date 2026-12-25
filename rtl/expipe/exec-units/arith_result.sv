// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// A result stays in its reservation station entry until its local output
// transfers. A selective kill withdraws just the affected requests.
module arith_result #(
  parameter int unsigned DEPTH = 8,
  parameter int unsigned PORTS = 1,
  parameter logic [7:0] OUTPUTS = 8'd1,
  parameter int unsigned RESULT_POLICY = len5_config_pkg::EU_STATIC,
  parameter bit RR_ARBITER = 1'b1,
  localparam int unsigned Groups = $countones(OUTPUTS),
  localparam int unsigned GroupBits = Groups > 1 ? $clog2(Groups) : 1,
  localparam int unsigned RsBits = $clog2(DEPTH)
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  input  logic [DEPTH-1:0]                valid_i,
  input  logic [DEPTH-1:0][GroupBits-1:0] group_i,
  output logic [DEPTH-1:0]                remove_o,

  input  logic [PORTS-1:0]             cdb_ready_i,
  output logic [PORTS-1:0]             cdb_valid_o,
  output logic [PORTS-1:0][RsBits-1:0] cdb_idx_o
);
  import len5_config_pkg::*;

  // Number only connected local outputs, independently of CDB row and rank.
  logic [Groups-1:0]             ready, valid;
  logic [Groups-1:0][RsBits-1:0] index;

  for (genvar p = 0; p < PORTS; p++) begin : gen_output
    if (OUTPUTS[p]) begin : gen_connected
      localparam int unsigned Group = $countones(OUTPUTS[p:0]) - 1;

      // Cancel transfers on flush without gating the entry selection.
      assign ready[Group]   = cdb_ready_i[p] && !flush_i;
      assign cdb_valid_o[p] = valid[Group] && !flush_i;
      assign cdb_idx_o[p]   = index[Group];
    end else begin : gen_unused
      logic unused_ready;

      assign unused_ready   = cdb_ready_i[p];
      assign cdb_valid_o[p] = 1'b0;
      assign cdb_idx_o[p]   = '0;
    end
  end

  if (RESULT_POLICY != EU_STATIC) begin : gen_unused_group
    logic unused_group;

    assign unused_group = ^group_i;
  end

  // -----------------------
  // SHARED RESULT SELECTION
  // -----------------------
  if (RESULT_POLICY == RS_SHARED && Groups > 1) begin : gen_shared
    logic [Groups-1:0]                held_q, held;
    logic [Groups-1:0][RsBits-1:0]    held_idx_q;
    logic [Groups-1:0][GroupBits-1:0] rank;
    logic [DEPTH-1:0]                 request;
    logic [Groups-1:0]                selected_valid;
    logic [Groups-1:0][RsBits-1:0]    selected_idx;

    // An offered entry is reserved even if its CDB denies the transfer.
    // Cancellation releases the output immediately for a new selection.
    always_comb begin : requests
      request = valid_i;

      for (int g = 0; g < Groups; g++) begin
        if (held[g]) request[held_idx_q[g]] = 1'b0;
      end
    end

    for (genvar g = 0; g < Groups; g++) begin : gen_grant
      assign held[g] = held_q[g] && valid_i[held_idx_q[g]];

      // Assign fresh selections in order of the unlocked local outputs.
      // The current CDB grants have no influence on this assignment.
      if (g == 0) begin : gen_first
        assign rank[g] = '0;
      end else begin : gen_rank
        assign rank[g] = GroupBits'($countones(~held[g-1:0]));
      end

      assign valid[g] = held[g] || selected_valid[rank[g]];
      assign index[g] = held[g] ? held_idx_q[g] : selected_idx[rank[g]];

      always_ff @(posedge clk_i or negedge rst_ni) begin : grant_lock
        if (!rst_ni || flush_i) held_q[g] <= 1'b0;
        else held_q[g] <= valid[g] && !ready[g];
      end

      always_ff @(posedge clk_i) begin : grant_index
        if (!held[g] && valid[g] && !ready[g]) held_idx_q[g] <= index[g];
      end
    end

    if (RR_ARBITER) begin : gen_rr
      localparam int unsigned Slots = 1 << RsBits;

      logic [DEPTH-1:0]            remaining_q;
      logic [DEPTH-1:0]            pending, arriving;
      logic [Groups-1:0][RsBits:0] selection;

      // Include held transfers in the round even though they are excluded
      // from fresh grants. Otherwise alternating stalls can starve waiters.
      always_ff @(posedge clk_i or negedge rst_ni) begin : round
        if (!rst_ni) remaining_q <= '0;
        else if (flush_i) remaining_q <= '0;
        else if (|(remove_o & ~remaining_q)) remaining_q <= valid_i & ~remove_o;
        else remaining_q <= remaining_q & valid_i & ~remove_o;
      end

      // Serve the saved round first. Padding each half to a power of two
      // leaves the RS index in the low bits for both classes of request.
      assign pending  = request & remaining_q;
      assign arriving = request & ~remaining_q;

      prio_enc_multi #(
        .N          (2 * Slots),
        .NUM_RESULTS(Groups),
        .INV        (1'b1)
      ) u_cdb_sel (
        .lines_i({Slots'(arriving), Slots'(pending)}),
        .enc_o  (selection),
        .valid_o(selected_valid)
      );

      for (genvar g = 0; g < Groups; g++) begin : gen_index
        assign selected_idx[g] = selection[g][RsBits-1:0];
      end
    end else begin : gen_priority
      prio_enc_multi #(
        .N          (DEPTH),
        .NUM_RESULTS(Groups)
      ) u_cdb_sel (
        .lines_i(request),
        .enc_o  (selected_idx),
        .valid_o(selected_valid)
      );
    end

    always_comb begin : release_entries
      remove_o = '0;

      for (int g = 0; g < Groups; g++) begin
        if (valid[g] && ready[g]) remove_o[index[g]] = 1'b1;
      end
    end
  end else begin : gen_static
    // --------------------
    // STATIC RESULT GROUPS
    // --------------------
    logic [Groups-1:0][DEPTH-1:0] accepted;

    for (genvar g = 0; g < Groups; g++) begin : gen_group
      logic [DEPTH-1:0] request;

      for (genvar i = 0; i < DEPTH; i++) begin : gen_request
        if (RESULT_POLICY == RS_STATIC) begin : gen_entry
          assign request[i] = valid_i[i] && i % Groups == g;
        end else begin : gen_unit
          assign request[i] = valid_i[i] && (Groups == 1 || group_i[i] == GroupBits'(g));
        end
      end

      rr_arbiter #(
        .N             (DEPTH),
        .HOLD_GRANT    (1'b1),
        .FIXED_PRIORITY(!RR_ARBITER)
      ) u_cdb_sel (
        .clk_i   (clk_i),
        .rst_ni  (rst_ni),
        .flush_i (flush_i),
        .valid_i (request),
        .ready_o (accepted[g]),
        .valid_o (valid[g]),
        .ready_i (ready[g]),
        .served_o(index[g])
      );
    end

    always_comb begin : release_entries
      remove_o = '0;

      for (int g = 0; g < Groups; g++) begin
        remove_o |= accepted[g];
      end
    end
  end

`ifndef SYNTHESIS
  for (genvar g = 0; g < Groups; g++) begin : gen_assertions
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        valid[g] && !ready[g] |=> !valid_i[$past(index[g])] || (valid[g] && $stable(index[g])));

    for (genvar j = 0; j < g; j++) begin : gen_distinct
      assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
          valid[g] && valid[j] |-> index[g] != index[j]);
    end
  end

  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      $countones(remove_o) == $countones(cdb_valid_o & cdb_ready_i));
`endif
endmodule
