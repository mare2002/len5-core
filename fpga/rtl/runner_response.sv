// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Stage 0 is the synchronous RAM output. Stall its enable and all metadata
// together. A second stage, when selected, also registers the RAM data.
module runner_response #(
  parameter int unsigned Latency = 1,
  parameter int unsigned Width = 64,
  parameter type MetaT = logic
) (
  input  logic             clk_i,
  input  logic             rst_ni,
  input  logic             clear_i,
  input  logic             accept_i,
  input  MetaT             meta_i,
  input  logic [Width-1:0] ram_i,
  output logic             advance_o,
  output logic             valid_o,
  input  logic             ready_i,
  output MetaT             meta_o,
  output logic [Width-1:0] data_o
);
  logic [Latency-1:0] valid_q;
  MetaT meta_q[Latency];

  assign advance_o = !valid_q[Latency-1] || ready_i;
  assign valid_o   = valid_q[Latency-1] && !clear_i;
  assign meta_o    = meta_q[Latency-1];

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) valid_q <= '0;
    else if (clear_i) valid_q <= '0;
    else if (advance_o) begin
      valid_q[0] <= accept_i;
      for (int i = 1; i < Latency; i++) valid_q[i] <= valid_q[i-1];
    end
  end

  always_ff @(posedge clk_i) begin
    if (accept_i) meta_q[0] <= meta_i;
    for (int i = 1; i < Latency; i++) begin
      if (advance_o && valid_q[i-1]) meta_q[i] <= meta_q[i-1];
    end
  end

  if (Latency == 1) begin : gen_direct
    assign data_o = ram_i;
  end else begin : gen_registered
    always_ff @(posedge clk_i) begin
      if (advance_o) data_o <= ram_i;
    end
  end
endmodule
