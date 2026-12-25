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
// File: commit_decoder.sv
// Author: Michele Caon
// Date: 20/11/2019

module commit_decoder (
  input  expipe_pkg::comm_type_t          comm_type_i,
  input  expipe_pkg::commit_result_t      result_i,
  input  logic [len5_pkg::FUNCT3_LEN-1:0] csr_funct3_i,

  output expipe_pkg::comm_type_t comm_type_o,
  output logic                   mispredict_o,
  output csr_pkg::csr_op_t       csr_op_o
);
  import expipe_pkg::*;
  import csr_pkg::*;
  import instr_pkg::*;

  // --------------------
  // COMMIT DECODER LOGIC
  // --------------------

  // A redirect preserves the original branch or jump class. A trap takes
  // priority over the operation decoded at issue, including a faulting load.
  assign mispredict_o = result_i.exception_or_redirect && result_i.payload.except_code == len5_pkg::E_MISPREDICTION;
  assign comm_type_o  = result_i.exception_or_redirect && !mispredict_o ? COMM_TYPE_EXCEPT : comm_type_i;

  // Only serialized CSR accesses need instruction bits at retirement.
  always_comb begin : csr_operation
    csr_op_o = CSR_OP_NONE;

    if (comm_type_o == COMM_TYPE_FP) csr_op_o = CSR_OP_CSRRS;
    else if (comm_type_o == COMM_TYPE_CSR) begin
      unique case (csr_funct3_i)
        CSRRW[14:12]:  csr_op_o = CSR_OP_CSRRW;
        CSRRWI[14:12]: csr_op_o = CSR_OP_CSRRWI;
        CSRRS[14:12]:  csr_op_o = CSR_OP_CSRRS;
        CSRRSI[14:12]: csr_op_o = CSR_OP_CSRRSI;
        CSRRC[14:12]:  csr_op_o = CSR_OP_CSRRC;
        CSRRCI[14:12]: csr_op_o = CSR_OP_CSRRCI;
        default:       csr_op_o = CSR_OP_NONE;
      endcase
    end
  end
endmodule
