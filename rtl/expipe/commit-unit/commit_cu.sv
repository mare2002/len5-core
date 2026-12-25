`include "len5_typedef.svh"
// Copyright 2021 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License.  You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: commit_cu.sv
// Author: Michele Caon
// Date: 25/11/2021

module commit_cu #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type count_t = `LEN5_BB_COUNT_T(Len5Cfg)
) (
  // Clock and reset
  input logic clk_i,
  input logic rst_ni,

  // Mode changes use the existing ordered CU and ROB.
  input  logic   serial_i,
  input  logic   blocks_empty_i,
  input  logic   restart_i,
  input  count_t restart_length_i,
  output logic   block_mode_o,
  output logic   replay_o,
  output count_t remaining_o,

  // Commit logic <--> CU
  input  expipe_pkg::comm_type_t    comm_type_i,     // from commit decoder
  input  logic                      mispredict_i,    // branch misprediction
  output expipe_pkg::commit_effect_t effect_o,
  output logic                      comm_reg_en_o,   // commit register enable
  output logic                      comm_reg_clr_o,  // commit register clear
  output logic                      csr_writeback_o, // serialized CSR read result
  output expipe_pkg::comm_csr_sel_t comm_csr_sel_o,  // select PC as CSR data

  // ROB <--> CU
  input  logic                   valid_i,
  output logic                   ready_o,
  input  len5_pkg::except_code_t except_code_i,

  // CU <--> CSRs
  output logic csr_valid_o,
  output logic csr_override_o,  // TODO: probably redundant with decoder
  output logic csr_trap_enter_o,
  output logic csr_mret_commit_o,
  output expipe_pkg::comm_csr_instr_t csr_comm_insn_o,  // committing instruction type
  output logic [csr_pkg::CSR_ADDR_LEN-1:0] csr_addr_o,

  // CU <--> others
  input  logic fe_ready_i,
  output logic fe_except_raised_o,
  output logic fe_pc_sel_mepc_o,
  output logic ex_mis_flush_o,      // flush execution pipeline after misprediction
  output logic except_flush_o,      // flush everything after exception
  output logic issue_resume_o       // resume after stall
);

  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;
  import csr_pkg::*;
  import instr_pkg::*;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------
  // CU state type
  typedef enum logic [4:0] {
    RESET,
    IDLE,                // wait for a valid instruction from the ROB
    COMMIT_INT_RF,       // commit to the integer RF
    COMMIT_FP,           // accumulate FP flags for integer and FP destinations
    COMMIT_LOAD,         // retire an integer or FP load
    COMMIT_STORE,        // commit store instructions
    COMMIT_JUMP,         // commit jump-and-link instructions
    COMMIT_JUMP_MIS,     // flush the pipeline after misprediction
    COMMIT_BRANCH,       // commit correctly predicted branch instructions
    COMMIT_BRANCH_MIS,   // handle branch misprediction
    COMMIT_CSR,          // commit to CSRs
    COMMIT_FENCE,        // commit fence instructions
    COMMIT_ECALL,        // commit ECALL instructions
    COMMIT_EBREAK,       // commit EBREAK instructions
    INT_WRITE_CODE,      // write the interrupt exception code to mcause
    COMMIT_MRET,         // commit MRET instructions
    MRET_LOAD_PC,        // redirect to the PC saved in mepc
    COMMIT_WFI,          // wait for interrupt
    COMMIT_EXCEPT,       // handle the generated exception
    EXCEPT_LOAD_PC,      // load exception handling program counter
    EXCEPT_WRITE_CODE,   // write exception code to mcause
    EXCEPT_SAVE_ADDR,    // save faulting memory address to mtval
    EXCEPT_SAVE_INSTR,   // save faulting instruction to mtval
    EXCEPT_CLEAR_MTVAL,  // save zero to mtval
    CLEAR_COMM_REG,      // clear the commit register
    EXCEPT_SAVE_FETCH_PC  // save faulting instruction address to mtval
  } cu_state_t;

  // CU current and next states
  cu_state_t curr_state, v_next_state, next_state;

  // ------------
  // CONTROL UNIT
  // ------------

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_modes
    logic serial_q, replay_q;
    count_t remaining_q;
    logic retired;

    assign retired      = effect_o inside {COMMIT_EFFECT_RETIRE, COMMIT_EFFECT_BRANCH_RESTART};
    assign block_mode_o = !serial_q && !replay_q;
    assign replay_o     = replay_q;
    assign remaining_o  = remaining_q;

    // A fault which does not recur ends replay after the original group
    // length. The ordered admission limit keeps the ROB empty on that edge.
    always_ff @(posedge clk_i or negedge rst_ni) begin : mode
      if (!rst_ni) begin
        serial_q    <= 1'b0;
        replay_q    <= 1'b0;
        remaining_q <= '0;
      end else if (restart_i) begin
        replay_q    <= 1'b1;
        remaining_q <= restart_length_i;
      end else if (fe_except_raised_o) begin
        replay_q <= 1'b0;
        serial_q <= 1'b0;
      end else if (replay_q) begin
        if (retired) begin
          remaining_q <= remaining_q - 1'b1;
          if (remaining_q == count_t'(1)) replay_q <= 1'b0;
        end
      end else if (serial_q) begin
        if (retired) serial_q <= 1'b0;
      end else if (blocks_empty_i && serial_i) begin
        serial_q <= 1'b1;
      end
    end
  end else begin : gen_ordered
    logic unused_mode;

    assign unused_mode  = ^{serial_i, blocks_empty_i, restart_i, restart_length_i};
    assign block_mode_o = 1'b0;
    assign replay_o     = 1'b0;
    assign remaining_o  = '0;
  end

  // Next state on a valid instruction
  // ---------------------------------
  // NOTE: to avoid recomputing the next state in each state, the next state
  //       on valid input is computed by a dedicated combinational network.
  //       Special cases are handled by the CU's state progression network.

  always_comb begin : cu_next_state
    case (comm_type_i)
      COMM_TYPE_NONE:   v_next_state = IDLE;
      // The ROB transfers only completed instructions.
      COMM_TYPE_INT_RF: v_next_state = COMMIT_INT_RF;
      COMM_TYPE_FP:     v_next_state = COMMIT_FP;
      COMM_TYPE_LOAD:   v_next_state = COMMIT_LOAD;
      COMM_TYPE_STORE:  v_next_state = COMMIT_STORE;
      COMM_TYPE_JUMP: begin
        if (mispredict_i) v_next_state = COMMIT_JUMP_MIS;
        else v_next_state = COMMIT_JUMP;
      end
      COMM_TYPE_BRANCH: begin
        if (mispredict_i) v_next_state = COMMIT_BRANCH_MIS;
        else v_next_state = COMMIT_BRANCH;
      end
      COMM_TYPE_CSR:    v_next_state = COMMIT_CSR;
      COMM_TYPE_FENCE:  v_next_state = COMMIT_FENCE;
      COMM_TYPE_ECALL:  v_next_state = COMMIT_ECALL;
      COMM_TYPE_EBREAK: v_next_state = COMMIT_EBREAK;
      COMM_TYPE_MRET:   v_next_state = COMMIT_MRET;
      COMM_TYPE_WFI:    v_next_state = COMMIT_WFI;
      COMM_TYPE_EXCEPT: v_next_state = COMMIT_EXCEPT;
      default:          v_next_state = RESET;
    endcase
  end

  // State progression
  // -----------------
  always_comb begin : cu_state_prog
    case (curr_state)
      // Reset state
      RESET:                next_state = IDLE;
      // Ordinary commits can accept the next completed instruction.
      IDLE, COMMIT_INT_RF, COMMIT_FP, COMMIT_LOAD, COMMIT_STORE, COMMIT_JUMP, COMMIT_BRANCH: begin
        if (valid_i) next_state = v_next_state;
        else next_state = IDLE;
      end
      COMMIT_JUMP_MIS, COMMIT_BRANCH_MIS: next_state = IDLE;
      // Atomically read and write CSRs
      COMMIT_CSR:           next_state = IDLE;
      /* TODO: properly handle the following instructions */
      COMMIT_FENCE:         next_state = IDLE;
      COMMIT_ECALL:         next_state = INT_WRITE_CODE;
      INT_WRITE_CODE:       next_state = EXCEPT_LOAD_PC;
      COMMIT_EBREAK:        next_state = IDLE;
      COMMIT_MRET: begin
        if (fe_ready_i) next_state = MRET_LOAD_PC;
        else next_state = COMMIT_MRET;
      end
      MRET_LOAD_PC:         next_state = CLEAR_COMM_REG;
      COMMIT_WFI:           next_state = IDLE;
      // Flush the in-flight instructions
      COMMIT_EXCEPT:        next_state = EXCEPT_WRITE_CODE;
      EXCEPT_WRITE_CODE: begin
        unique case (except_code_i)
          E_I_ACCESS_FAULT, E_INSTR_PAGE_FAULT: next_state = EXCEPT_SAVE_FETCH_PC;
          // Access faults: save offending address
          E_I_ADDR_MISALIGNED,
                    E_BREAKPOINT,
                    E_LD_ADDR_MISALIGNED,
                    E_LD_ACCESS_FAULT,
                    E_ST_ADDR_MISALIGNED,
                    E_ST_ACCESS_FAULT,
                    E_LD_PAGE_FAULT,
                    E_ST_PAGE_FAULT:
          next_state = EXCEPT_SAVE_ADDR;
          // Illegal instruction: save instruction
          E_ILLEGAL_INSTRUCTION: next_state = EXCEPT_SAVE_INSTR;
          // Others: clear mtval
          default: next_state = EXCEPT_CLEAR_MTVAL;
        endcase
      end
      // Save esception data to mtval and return load ESR PC
      EXCEPT_SAVE_ADDR:     next_state = EXCEPT_LOAD_PC;
      EXCEPT_SAVE_INSTR:    next_state = EXCEPT_LOAD_PC;
      EXCEPT_SAVE_FETCH_PC: next_state = EXCEPT_LOAD_PC;
      EXCEPT_CLEAR_MTVAL:   next_state = EXCEPT_LOAD_PC;
      // Load the exception handler PC
      EXCEPT_LOAD_PC: begin
        if (fe_ready_i) next_state = CLEAR_COMM_REG;
        else next_state = EXCEPT_LOAD_PC;
      end
      // Clear the commit register and return to IDLE
      CLEAR_COMM_REG:       next_state = IDLE;
      // Unexpected state
      default:              next_state = RESET;
    endcase
  end

  // Output evaluation
  // -----------------
  always_comb begin : cu_out_eval
    // Default values
    ready_o            = 1'b0;
    effect_o           = COMMIT_EFFECT_NONE;
    comm_reg_en_o      = 1'b0;
    comm_reg_clr_o     = 1'b0;
    csr_writeback_o    = 1'b0;
    comm_csr_sel_o     = COMM_CSR_SEL_RES;
    csr_override_o     = 1'b0;
    csr_trap_enter_o   = 1'b0;
    csr_mret_commit_o  = 1'b0;
    csr_addr_o         = CSR_MEPC;
    csr_valid_o        = 1'b0;
    csr_comm_insn_o    = COMM_CSR_INSTR_TYPE_NONE;
    fe_except_raised_o = 1'b0;
    fe_pc_sel_mepc_o   = 1'b0;
    ex_mis_flush_o     = 1'b0;
    except_flush_o     = 1'b0;
    issue_resume_o     = 1'b0;

    case (curr_state)
      RESET: ;  // default

      IDLE: begin
        ready_o       = 1'b1;
        comm_reg_en_o = 1'b1;
      end
      COMMIT_INT_RF: begin
        ready_o         = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_INT;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end

      COMMIT_FP: begin
        ready_o         = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_valid_o     = 1'b1;
        csr_addr_o      = CSR_FFLAGS;
        comm_csr_sel_o  = COMM_CSR_SEL_FP;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_FP;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end

      COMMIT_LOAD: begin
        ready_o         = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_LOAD;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end

      COMMIT_STORE: begin
        ready_o         = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_STORE;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end
      COMMIT_JUMP: begin
        ready_o         = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_JUMP;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end
      COMMIT_JUMP_MIS: begin
        comm_reg_clr_o  = 1'b1;
        ex_mis_flush_o  = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_JUMP;
        issue_resume_o  = 1'b1;
        effect_o        = COMMIT_EFFECT_BRANCH_RESTART;
      end
      COMMIT_BRANCH: begin
        ready_o         = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_BRANCH;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end
      COMMIT_BRANCH_MIS: begin
        ex_mis_flush_o  = 1'b1;
        comm_reg_clr_o  = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_BRANCH;
        issue_resume_o  = 1'b1;
        effect_o        = COMMIT_EFFECT_BRANCH_RESTART;
      end
      CLEAR_COMM_REG: begin
        comm_reg_clr_o = 1'b1;
      end
      COMMIT_CSR: begin
        csr_valid_o     = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_writeback_o = 1'b1;
        issue_resume_o  = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_OTHER;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end

      /* TODO: properly handle the following instructions */
      COMMIT_FENCE: begin
        issue_resume_o  = 1'b1;
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_OTHER;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end
      COMMIT_ECALL: begin
        csr_valid_o      = 1'b1;  // save PC to mepc
        csr_trap_enter_o = 1'b1;
        csr_override_o   = 1'b1;
        csr_addr_o       = CSR_MEPC;
        comm_csr_sel_o   = COMM_CSR_SEL_PC;
        csr_comm_insn_o  = COMM_CSR_INSTR_TYPE_OTHER;
        effect_o         = COMMIT_EFFECT_DISCARD;
      end
      INT_WRITE_CODE: begin
        csr_valid_o    = 1'b1;  // save exception code to mcause
        csr_override_o = 1'b1;
        csr_addr_o     = CSR_MCAUSE;
        comm_csr_sel_o = COMM_CSR_SEL_INT;
        comm_reg_en_o  = 1'b1;
      end
      COMMIT_EBREAK: begin
        comm_reg_en_o   = 1'b1;
        ex_mis_flush_o  = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_OTHER;
        effect_o        = COMMIT_EFFECT_DISCARD;
      end
      COMMIT_MRET: ;  // hold the committing instruction while waiting for the frontend
      MRET_LOAD_PC: begin
        // The PC generator always accepts commit redirects.
        fe_except_raised_o = 1'b1;
        fe_pc_sel_mepc_o   = 1'b1;
        ex_mis_flush_o     = 1'b1;
        except_flush_o     = 1'b1;
        csr_mret_commit_o  = 1'b1;
        issue_resume_o     = 1'b1;
        csr_comm_insn_o    = COMM_CSR_INSTR_TYPE_OTHER;
        effect_o           = COMMIT_EFFECT_RETIRE;
      end
      COMMIT_WFI: begin
        comm_reg_en_o   = 1'b1;
        csr_comm_insn_o = COMM_CSR_INSTR_TYPE_OTHER;
        effect_o        = COMMIT_EFFECT_RETIRE;
      end
      COMMIT_EXCEPT: begin
        csr_valid_o      = 1'b1;
        csr_trap_enter_o = 1'b1;
        csr_override_o   = 1'b1;
        csr_addr_o       = CSR_MEPC;
        comm_csr_sel_o   = COMM_CSR_SEL_PC;
        ex_mis_flush_o   = 1'b1;
        except_flush_o   = 1'b1;
        effect_o         = COMMIT_EFFECT_DISCARD;
      end
      // Trap CSR updates may reload the commit register without retiring it.
      EXCEPT_WRITE_CODE: begin
        csr_valid_o    = 1'b1;  // save exception code to mcause
        csr_override_o = 1'b1;
        csr_addr_o     = CSR_MCAUSE;
        comm_csr_sel_o = COMM_CSR_SEL_EXCEPT;
      end
      EXCEPT_SAVE_ADDR: begin
        comm_reg_en_o  = 1'b1;
        csr_override_o = 1'b1;
        csr_addr_o     = CSR_MTVAL;
        comm_csr_sel_o = COMM_CSR_SEL_FAULT_ADDR;
      end
      EXCEPT_SAVE_INSTR: begin
        comm_reg_en_o  = 1'b1;
        csr_override_o = 1'b1;
        csr_addr_o     = CSR_MTVAL;
        comm_csr_sel_o = COMM_CSR_SEL_INSN;
      end
      EXCEPT_SAVE_FETCH_PC: begin
        comm_reg_en_o  = 1'b1;
        csr_override_o = 1'b1;
        csr_addr_o     = CSR_MTVAL;
        comm_csr_sel_o = COMM_CSR_SEL_PC;
      end
      EXCEPT_CLEAR_MTVAL: begin
        comm_reg_en_o  = 1'b1;
        csr_override_o = 1'b1;
        csr_addr_o     = CSR_MTVAL;
        comm_csr_sel_o = COMM_CSR_SEL_ZERO;
      end
      EXCEPT_LOAD_PC: begin
        // Discard fetch/IQ bundles refilled while trap CSRs were being saved.
        ex_mis_flush_o     = 1'b1;
        except_flush_o    = 1'b1;
        fe_except_raised_o = 1'b1;
        issue_resume_o     = 1'b1;
      end

      default: ;
    endcase
  end

  // State update
  // ------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : cu_state_upd
    if (!rst_ni) curr_state <= RESET;
    else curr_state <= next_state;
  end

  // ------------
  // DEBUG OUTPUT
  // ------------
`ifndef SYNTHESIS
`ifndef VERILATOR
  always @(posedge clk_i) begin
    $display("valid_i: %b | type: %s | state: %s", valid_i, comm_type_i.name(), curr_state.name());
  end
`endif  /* VERILATOR */
`endif  /* SYNTHESIS */

endmodule
