// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

module bp_history_fold_case #(
  parameter int HistoryBits = 64,
  parameter int FoldBits = 8,
  parameter int FetchWidth = 8
) (
  input logic clk_i,
  input logic rst_ni,
  output bit done_o
);
  typedef logic [HistoryBits-1:0] history_t;
  typedef logic [FoldBits-1:0] fold_t;
  typedef logic [$clog2(FetchWidth+1)-1:0] count_t;

  history_t history, repair, expected_history;
  logic advance, recover, taken;
  count_t count;
  fold_t folded;

  logic [FetchWidth-1:0] departing;
  for (genvar i = 0; i < FetchWidth; i++) begin : gen_oldest
    if (i < HistoryBits) assign departing[i] = history[HistoryBits-1-i];
    else assign departing[i] = 1'b0;
  end

  bp_history_fold #(
    .HistoryBits(HistoryBits), .FoldBits(FoldBits), .FetchWidth(FetchWidth)
  ) dut (
    .clk_i, .rst_ni, .departing_i(departing), .advance_i(advance), .count_i(count),
    .taken_i(taken), .recover_i(recover), .restored_history_i(repair), .fold_o(folded)
  );

  function automatic fold_t direct_fold(history_t bits);
    fold_t result;
    result = '0;
    for (int low_bit = 0; low_bit < HistoryBits; low_bit += FoldBits)
      result ^= fold_t'(history_t'(bits >> low_bit));
    return result;
  endfunction

  initial begin
    history = '0;
    wait (rst_ni);
    for (int i = 0; i < 1000; i++) begin
      @(negedge clk_i);
      count = count_t'($urandom_range(FetchWidth, 0));
      advance = $urandom_range(3, 0) != 0;
      recover = $urandom_range(15, 0) == 0;
      taken = count != 0 && $urandom_range(1, 0) != 0;
      repair = history_t'({$urandom, $urandom});
      expected_history = history;
      if (recover) expected_history = repair;
      else if (advance) begin
        for (int n = 0; n < int'(count); n++)
          expected_history = {expected_history[HistoryBits-2:0], 1'b0};
        expected_history[0] |= taken;
      end
      #1;
      assert (folded == direct_fold(expected_history))
        else $fatal(1, "fold mismatch H=%0d W=%0d iteration=%0d", HistoryBits, FoldBits, i);
      @(posedge clk_i);
      #1;
      history = expected_history;
    end
    done_o = 1;
  end
endmodule

module bp_history_fold_tb;
  bit clk, rst_n;
  wire [3:0] done;
  always #5 clk = ~clk;
  bp_history_fold_case #(.HistoryBits(64), .FoldBits(7)) u_large (clk, rst_n, done[0]);
  bp_history_fold_case #(.HistoryBits(8), .FoldBits(3)) u_wrap (clk, rst_n, done[1]);
  bp_history_fold_case #(.HistoryBits(3), .FoldBits(2)) u_short (clk, rst_n, done[2]);
  bp_history_fold_case #(.HistoryBits(4), .FoldBits(8)) u_slice (clk, rst_n, done[3]);
  initial begin
    repeat (2) @(negedge clk);
    rst_n = 1;
    wait (&done);
    $display("PASS incremental history against direct folding with stalls and repair");
    $finish;
  end
endmodule
