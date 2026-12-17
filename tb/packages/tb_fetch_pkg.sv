// Copyright 2022 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.

package tb_fetch_pkg;

  import len5_pkg::XLEN;
  import fetch_pkg::*;

  // Target conversion
  // -----------------
  // Testbench conversion from a full execution address pair.
  function automatic compact_training_t compact_training(target_training_t resolved);
    localparam int unsigned ByteBits = len5_pkg::ILEN_BIT_SUFF;
    localparam int unsigned DispBits = len5_config_pkg::BP_TARGET_OFFSET_BITS;

    logic [XLEN-1:0] delta;
    logic            aligned;

    delta   = resolved.target - resolved.pc;
    aligned = !(|resolved.target[ByteBits-1:0]);

    return '{
      valid: resolved.valid,
      kind: resolved.kind,
      pc: resolved.pc,
      taken: resolved.taken,
      aligned: aligned,
      short_fit: aligned && XLEN'(signed'(delta[DispBits-1:0])) == delta,
      offset: delta[DispBits-1:ByteBits],
      absolute_target: resolved.target[XLEN-1:ByteBits]
    };
  endfunction

  function automatic logic [XLEN-1:0] short_target(logic [XLEN-1:0] pc, short_offset_t offset);
    return pc + XLEN'(signed'({offset, {len5_pkg::ILEN_BIT_SUFF{1'b0}}}));
  endfunction

  // Control flow decoding
  // ---------------------
  function automatic cfi_kind_t cfi_kind(len5_pkg::instr_t instr);
    casez (instr.raw)
      instr_pkg::BEQ, instr_pkg::BNE, instr_pkg::BLT, instr_pkg::BGE,
      instr_pkg::BLTU, instr_pkg::BGEU: return CF_BRANCH;
      instr_pkg::JAL:  return CF_JAL;
      instr_pkg::JALR: return CF_JALR;
      default:         return CF_NONE;
    endcase
  endfunction

  function automatic ras_action_t ras_action(len5_pkg::instr_t instr, cfi_kind_t kind);
    localparam logic [len5_pkg::REG_IDX_LEN-1:0] Link = 5'd1;
    localparam logic [len5_pkg::REG_IDX_LEN-1:0] AlternateLink = 5'd5;

    logic push, pop;

    push = (kind inside {CF_JAL, CF_JALR}) && instr.i.rd inside {Link, AlternateLink};
    pop = kind == CF_JALR && instr.i.rs1 inside {Link, AlternateLink} &&
        (!push || instr.i.rd != instr.i.rs1);

    return ras_action_t'({pop, push});
  endfunction

  function automatic logic [XLEN-1:0] cfi_displacement(len5_pkg::instr_t instr, cfi_kind_t kind);
    case (kind)
      CF_BRANCH: return XLEN'(signed'({
        instr.b.imm12, instr.b.imm11, instr.b.imm10, instr.b.imm4, 1'b0
      }));
      CF_JAL: return XLEN'(signed'({
        instr.j.imm20, instr.j.imm19, instr.j.imm11, instr.j.imm10, 1'b0
      }));
      CF_JALR: return XLEN'(signed'(instr.i.imm11));
      default: return '0;
    endcase
  endfunction

endpackage
