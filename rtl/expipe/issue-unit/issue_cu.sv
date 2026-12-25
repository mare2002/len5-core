// Copyright 2022 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: issue_cu.sv
// Author: Michele Caon, Flavia Guella
// Date: 17/08/2022
module issue_cu (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // CU <--> others
  output logic mis_flush_o,  // flush issue and fetch stage

  // Issue stage <--> CU
  input  expipe_pkg::issue_type_t issue_type_i,        // current queue head classification
  input  logic                    issue_valid_i,       // current head validity
  input  logic                    issue_accepted_i,
  input  logic                    issue_rs1_ready_i,   // for CSR instructions
  output logic                    issue_enable_o,      // ordinary dispatch
  output logic                    issue_stall_pop_o,
  output logic                    issue_special_o,     // serialized head dispatch

  // Execution stage <--> CU
  input logic ex_mis_i,

  // Commit stage <--> CU
  input logic comm_resume_i
);
  import expipe_pkg::*;

  // ---------
  // CU STATES
  // ---------
  typedef enum logic [2:0] {
    S_RESET,         // reset state
    S_RUN,           // ordinary dispatch or wait for a registered head
    S_CSR_WAIT_OP,   // wait operand for CSR instructions
    S_ISSUE_SPECIAL, // serialized CSR or exception awaiting acceptance
    S_FLUSH,         // flush the issue stage (e.g., after mispred.)
    S_STALL,         // wait for the resume signal from commit
    S_STALL_TOKEN,   // non-allocating FENCE/WFI token awaiting its own resume
    S_WFI            // wait for interrupt (TODO)
  } cu_state_t;
  cu_state_t curr_state, v_next_state, next_state;

  // ------------
  // CONTROL UNIT
  // ------------
  // The queue masks all lanes on flush. A new misprediction stops issue one cycle earlier.
  assign issue_enable_o    = curr_state == S_RUN && !ex_mis_i;
  assign issue_special_o   = curr_state == S_ISSUE_SPECIAL && !ex_mis_i;
  assign issue_stall_pop_o = curr_state == S_STALL_TOKEN && comm_resume_i && !ex_mis_i;
  assign mis_flush_o       = curr_state == S_FLUSH;

  // Head classification
  // -------------------
  always_comb begin : cu_v_next_state
    unique case (issue_type_i)
      ISSUE_TYPE_CSR:    v_next_state = S_CSR_WAIT_OP;
      ISSUE_TYPE_STALL:  v_next_state = S_STALL_TOKEN;
      ISSUE_TYPE_WFI:    v_next_state = S_WFI;
      ISSUE_TYPE_EXCEPT: v_next_state = S_ISSUE_SPECIAL;
      default:           v_next_state = S_RUN;
    endcase
  end

  // State progression
  // -----------------
  always_comb begin : cu_state_prog
    case (curr_state)
      S_RESET:       next_state = S_RUN;
      S_RUN: begin
        if (issue_valid_i) next_state = v_next_state;
        else next_state = S_RUN;
      end
      S_CSR_WAIT_OP: begin
        if (!issue_rs1_ready_i) next_state = S_CSR_WAIT_OP;
        else next_state = S_ISSUE_SPECIAL;
      end
      S_ISSUE_SPECIAL: begin
        if (!issue_accepted_i) next_state = S_ISSUE_SPECIAL;
        else next_state = S_STALL;
      end
      S_FLUSH:       next_state = S_STALL;
      S_STALL: begin
        if (comm_resume_i && issue_valid_i) next_state = v_next_state;
        else if (comm_resume_i) next_state = S_RUN;
        else next_state = S_STALL;
      end
      S_STALL_TOKEN: next_state = comm_resume_i ? S_RUN : S_STALL_TOKEN;
      S_WFI:         next_state = S_WFI;  // TODO: implement interrupts

      default: next_state = S_RESET;
    endcase
  end

  // State update
  // ------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : cu_state_upd
    if (!rst_ni) curr_state <= S_RESET;
    else if (flush_i) curr_state <= S_RUN;
    else if (ex_mis_i) curr_state <= S_FLUSH;
    else curr_state <= next_state;
  end

  // ----------
  // DEBUG CODE
  // ----------
`ifndef SYNTHESIS
`ifndef VERILATOR
  always @(posedge clk_i) begin
    $display("valid_i: %b | accepted: %b | type: %s | state: %s", issue_valid_i, issue_accepted_i,
             issue_type_i.name(), curr_state.name());
  end
`endif  /* VERILATOR */
`endif  /* SYNTHESIS */
endmodule
