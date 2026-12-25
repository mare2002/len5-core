// Copyright 2019 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License.  You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: cdb_arbiter.sv
// Author: Michele Caon
// Date: 11/11/2019

module cdb_arbiter #(
  parameter int unsigned Inputs = 8,
  parameter int unsigned TagWidth = 5,
  localparam int unsigned RankWidth = Inputs > 1 ? $clog2(Inputs) : 1
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  input  logic [Inputs-1:0]               valid_i,
  input  logic [Inputs-1:0][TagWidth-1:0] tag_i,
  output logic [Inputs-1:0]               ready_o,

  input  logic                 rob_ready_i,
  output logic                 rob_valid_o,
  output logic [RankWidth-1:0] served_o
);

  logic                 valid, held_q, retain;
  logic [RankWidth-1:0] rank, held_rank_q;
  logic [TagWidth-1:0]  held_tag_q;

  // -----------------
  // CHANNEL SELECTION
  // -----------------
  prio_enc #(
    .N  (Inputs),
    .INV(1'b1)
  ) u_priority (
    .lines_i(valid_i),
    .enc_o  (rank),
    .valid_o(valid)
  );

  // A selective kill may immediately replace a canceled request on
  // the same wire. Only the original transaction retains its grant.
  assign retain      = held_q && valid_i[held_rank_q] && tag_i[held_rank_q] == held_tag_q;
  assign served_o    = retain ? held_rank_q : rank;
  assign rob_valid_o = valid && !flush_i && rst_ni;

  for (genvar r = 0; r < Inputs; r++) begin : gen_accept
    assign ready_o[r] = rob_valid_o && rob_ready_i && served_o == RankWidth'(r);
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : hold_grant
    if (!rst_ni) held_q <= 1'b0;
    else held_q <= rob_valid_o && !rob_ready_i;
  end

  always_ff @(posedge clk_i) begin : hold_identity
    if (rob_valid_o && !rob_ready_i) begin
      held_rank_q <= served_o;
      held_tag_q  <= tag_i[served_o];
    end
  end

`ifndef SYNTHESIS
  assert property (@(posedge clk_i)
      $onehot0(ready_o) && (|ready_o) == (rob_ready_i && rob_valid_o) && !(|(ready_o & ~valid_i)));
`endif
endmodule
