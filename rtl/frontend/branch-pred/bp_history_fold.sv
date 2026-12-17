// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Fold the speculative branch history for the next lookup. Recovery
// rebuilds the fold from the history ring on the redirect cycle.
module bp_history_fold #(
  parameter int unsigned HistoryBits = 64,
  parameter int unsigned FoldBits = 8,
  parameter int unsigned FetchWidth = 8,
  localparam type history_t = logic [HistoryBits-1:0],
  localparam type fold_t = logic [FoldBits-1:0],
  localparam type count_t = logic [$clog2(FetchWidth+1)-1:0]
) (
  input  logic                      clk_i,
  input  logic                      rst_ni,
  input  logic     [FetchWidth-1:0] departing_i,
  input  logic                      advance_i,
  input  count_t                    count_i,
  input  logic                      taken_i,
  input  logic                      recover_i,
  input  history_t                  restored_history_i,
  output fold_t                     fold_o
);

  // ---------------
  // HISTORY FOLDING
  // ---------------
  // Short histories fit in the index without folding.
  if (HistoryBits <= FoldBits) begin : gen_slice
    history_t slice_q, advanced_slice, next_slice;
    logic unused_departing;

    assign unused_departing = ^departing_i;
    assign advanced_slice   = (slice_q << count_i) | history_t'(taken_i);
    assign next_slice       = recover_i ? restored_history_i : advance_i ? advanced_slice : slice_q;
    assign fold_o           = fold_t'(next_slice);

    always_ff @(posedge clk_i or negedge rst_ni) begin : slice_reg
      if (!rst_ni) slice_q <= '0;
      else if (recover_i) slice_q <= restored_history_i;
      else if (advance_i) slice_q <= advanced_slice;
    end
  end else begin : gen_fold
    fold_t fold_q, repaired, advanced;
    fold_t [FetchWidth:0] candidate;

    // History advance
    // ---------------
    // Compute one rotation per possible branch count in parallel.
    // Only the last branch can contribute a one to the new history.
    assign candidate[0] = fold_q;

    for (genvar k = 1; k <= FetchWidth; k++) begin : gen_shift
      localparam int unsigned Rotate  = k % FoldBits;
      localparam int unsigned Leaving = k > HistoryBits ? HistoryBits : k;
      localparam int unsigned Oldest  = HistoryBits - 1 + k;

      fold_t outgoing;

      // Cancel the departing bits after rotation. The oldest bit is
      // departing_i[0]. Several bits may map to the same parity bit.
      always_comb begin : fold_departing
        outgoing = '0;

        for (int i = 0; i < Leaving; i++) begin
          outgoing[(Oldest-i)%FoldBits] ^= departing_i[i];
        end
      end

      if (Rotate == 0) begin : gen_no_rotate
        assign candidate[k] = fold_q ^ outgoing;
      end else begin : gen_rotate
        assign candidate[k] = {fold_q[FoldBits-Rotate-1:0], fold_q[FoldBits-1-:Rotate]} ^ outgoing;
      end
    end

    // History recovery
    // ----------------
    // History bits one fold width apart contribute to the same parity bit.
    for (genvar i = 0; i < FoldBits; i++) begin : gen_repair
      localparam int unsigned Taps = 1 + (HistoryBits - 1 - i) / FoldBits;

      logic [Taps-1:0] taps;

      for (genvar j = 0; j < Taps; j++) begin : gen_tap
        assign taps[j] = restored_history_i[i+j*FoldBits];
      end

      assign repaired[i] = ^taps;
    end

    // Fold selection and update
    // -------------------------
    assign advanced = candidate[count_i] ^ fold_t'(taken_i);
    assign fold_o   = recover_i ? repaired : advance_i ? advanced : fold_q;

    always_ff @(posedge clk_i or negedge rst_ni) begin : fold_reg
      if (!rst_ni) fold_q <= '0;
      else if (recover_i) fold_q <= repaired;
      else if (advance_i) fold_q <= advanced;
    end
  end
endmodule
