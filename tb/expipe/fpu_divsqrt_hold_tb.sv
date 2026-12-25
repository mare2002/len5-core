// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: SHL-2.0

// Scalar division must keep the rounded result and flags stable when a
// competing FP result wins arbitration on the internal done cycle.
module fpu_divsqrt_hold_tb;
  import len5_config_pkg::*;
  import expipe_pkg::*;

  localparam len5_cfg Cfg = DEFAULT_LEN5_CFG;
  typedef logic [$clog2(Cfg.FPU_RS_DEPTH)-1:0] slot_t;

  logic clk, rst_n, flush, valid, ready, take, done, fault;
  slot_t request, response;
  logic [63:0] numerator, denominator, result;
  len5_pkg::except_code_t fault_code;
  csr_pkg::fcsr_fflags_t flags;

  fpu_wrapper #(
    .Len5Cfg(Cfg)
  ) u_fpu_wrapper (
    .clk_i          (clk),
    .rst_ni         (rst_n),
    .flush_i        (flush),
    .valid_i        (valid),
    .ready_o        (ready),
    .ready_i        (take),
    .valid_o        (done),
    .ctl_i          (FPU_DIV_D),
    .rm_i           (fpnew_pkg::RNE),
    .rs_idx_i       (request),
    .rs1_value_i    (numerator),
    .rs2_value_i    (denominator),
    .rs3_value_i    ('0),
    .rs_idx_o       (response),
    .result_o       (result),
    .except_raised_o(fault),
    .except_code_o  (fault_code),
    .fflags_o       (flags)
  );

  initial begin
    clk = 0;
    forever #5 clk = !clk;
  end

  task automatic divide(input slot_t slot, input logic [63:0] a, b, expected,
                        input logic [4:0] expected_flags, input int stalls, input bit cancel);
    numerator = a;
    denominator = b;
    request = slot;
    valid = 1;
    take = stalls == 0;
    do @(posedge clk); while (!ready);
    @(negedge clk);
    valid = 0;
    request = '0;
    numerator = '0;
    denominator = '0;
    while (!done) @(negedge clk);

    for (int cycle = 0; cycle <= stalls; cycle++) begin
      assert (done && response == slot && !fault && fault_code == len5_pkg::E_UNKNOWN &&
              result == expected && flags == expected_flags)
        else $fatal(1, "FDIV.D tag=%0d stall=%0d received %h flags=%b expected %h flags=%b",
                    slot, cycle, result, flags, expected, expected_flags);
      if (cycle < stalls) @(negedge clk);
    end
    flush = cancel;
    take = !cancel;
    @(negedge clk);
    flush = 0;
    take = 0;
    #1;
    assert (!done);
  endtask

  initial begin
    rst_n = 0;
    flush = 0;
    valid = 0;
    take = 0;
    request = '0;
    numerator = '0;
    denominator = '0;
    repeat (3) @(negedge clk);
    rst_n = 1;
    @(negedge clk);

    // st at PC 0x10338. The exact 6913/8095 quotient lies 4146/8095
    // of one ulp above the lower double, just beyond the midpoint.
    divide(1, 64'h40bb010000000000, 64'h40bf9f0000000000, 64'h3feb53d621144573, 5'b00001, 0, 0);
    divide(2, 64'h40bb010000000000, 64'h40bf9f0000000000, 64'h3feb53d621144573, 5'b00001, 1, 0);

    // 1/59 rounds down. The division remainder alone supplies NX.
    divide(3, 64'h3ff0000000000000, 64'h404d800000000000, 64'h3f915b1e5f75270d, 5'b00001, 4, 0);
    divide(4, 64'h40bb010000000000, 64'h40bf9f0000000000, 64'h3feb53d621144573, 5'b00001, 2, 1);
    divide(4, 64'h3ff0000000000000, 64'h4000000000000000, 64'h3fe0000000000000, 5'b00000, 2, 0);
    $display("PASS FDIV.D held round-up, held NX, flush and tag reuse");
    $finish;
  end

  initial begin
    #10000;
    $fatal(1, "FDIV.D handshake timeout");
  end
endmodule
