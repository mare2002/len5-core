// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

module fetch_request_queue #(
  parameter type REQUEST_T = logic,
  parameter type RESULT_T = logic,
  parameter type PREDICTION_T = logic,
  parameter int unsigned Depth = 8,
  parameter bit BypassSend = 1'b1,
  parameter bit DrainOnFlush = 1'b1,
  parameter bit WaitForPrediction = 1'b1
) (
  // Clock, reset and flush
  input logic clk_i,
  /* verilator lint_off SYNCASYNCNET */
  input logic rst_ni,
  /* verilator lint_on SYNCASYNCNET */
  input logic flush_i,
  input logic discard_younger_i,

  // Fetch allocation
  input  logic     launch_valid_i,
  output logic     launch_ready_o,
  input  REQUEST_T launch_request_i,

  // Instruction memory
  output logic     request_valid_o,
  input  logic     request_ready_i,
  output REQUEST_T request_o,
  input  logic     result_valid_i,
  output logic     result_ready_o,
  input  RESULT_T  result_i,

  // Delayed prediction
  input  logic        prediction_valid_i,
  input  PREDICTION_T prediction_i,
  output logic        head_reply_o,
  input  logic        hold_prediction_i,

  // Bundle delivery
  output logic        bundle_valid_o,
  input  logic        bundle_ready_i,
  output REQUEST_T    bundle_request_o,
  output RESULT_T     bundle_result_o,
  output PREDICTION_T bundle_prediction_o
);

  localparam int unsigned SlotWidth = Depth > 1 ? $clog2(Depth) : 1;

  typedef logic [SlotWidth-1:0] slot_t;
  typedef logic [$clog2(2 * Depth)-1:0] ptr_t;

  // Each pointer includes the wrap bit. Only the slot addresses index the arrays.
  ptr_t head_q;  // Oldest slot awaiting delivery or reclaim
  ptr_t fill_q;  // Next slot awaiting a memory response or skip
  ptr_t send_q;  // Next slot to offer to memory
  ptr_t tail_q;  // Next slot to allocate
  slot_t head_slot, fill_slot, send_slot, tail_slot;

  REQUEST_T requests_q[Depth];
  RESULT_T  results_q[Depth];
  logic [Depth-1:0] live_q;             // Slot may deliver a bundle
  logic [Depth-1:0] skipped_request_q;  // Slot owes no memory response
  logic request_stalled_q;

  logic discard, cancel_all, allocate;
  logic request_pending, request_accepted, skip_request;
  logic response_pending, result_accepted, skip_result, advance_fill;
  logic head_filled, bypass_result, head_has_result, head_has_prediction;
  logic reclaim_head, release_head;

  // -------------
  // QUEUE CONTROL
  // -------------

  // Queue slots and cancellation
  // ----------------------------
  assign head_slot = Depth == 1 ? '0 : slot_t'(head_q);
  assign fill_slot = Depth == 1 ? '0 : slot_t'(fill_q);
  assign send_slot = Depth == 1 ? '0 : slot_t'(send_q);
  assign tail_slot = Depth == 1 ? '0 : slot_t'(tail_q);

  // A local correction discards younger entries but keeps outstanding bus transfers.
  assign discard    = flush_i || discard_younger_i;
  assign cancel_all = flush_i && !DrainOnFlush;

  // Fetch allocation
  // ----------------
  assign launch_ready_o = rst_ni && !discard && (tail_q - head_q != ptr_t'(Depth));
  assign allocate       = launch_valid_i && launch_ready_o;

  // Memory request
  // --------------
  // An empty send path can offer the incoming request directly. Once stalled,
  // a local discard must preserve the offered address until the memory accepts it.
  assign request_pending  = send_q != tail_q;
  assign request_o        = request_pending ? requests_q[send_slot] : launch_request_i;
  assign request_valid_o  = rst_ni && !cancel_all &&
                            (request_pending ? live_q[send_slot] || request_stalled_q :
                                               BypassSend && allocate);
  assign request_accepted = request_valid_o && request_ready_i;
  assign skip_request     = request_pending && !live_q[send_slot] && !request_stalled_q;

  // Memory response
  // ---------------
  // Responses have no ID. Walk the requests in send order, skipping entries that
  // never reached the bus. The first response may arrive on the request handshake.
  assign response_pending = fill_q != send_q;
  assign skip_result      = response_pending && skipped_request_q[fill_slot];

  assign result_ready_o = rst_ni && !cancel_all &&
                          (response_pending ? !skip_result : request_valid_o);

  assign result_accepted = result_valid_i && result_ready_o && (response_pending || request_accepted);
  assign advance_fill    = result_accepted || skip_result;

  // Bundle delivery
  // ---------------
  // A returning head can use the bus data on this cycle. If delivery stalls,
  // the same result is available in results_q on the next cycle.
  assign head_filled      = head_q != fill_q;
  assign bypass_result    = !head_filled && response_pending && !skipped_request_q[fill_slot] && result_valid_i;
  assign head_has_result  = head_filled || bypass_result;
  assign bundle_request_o = requests_q[head_slot];
  assign bundle_result_o  = bypass_result ? result_i : results_q[head_slot];
  assign bundle_valid_o   = rst_ni && !flush_i && live_q[head_slot] && head_has_result && head_has_prediction;

  // A discarded head can be reclaimed as soon as its response is accounted for.
  assign reclaim_head = !live_q[head_slot] && (head_filled || (head_q != tail_q && advance_fill));
  assign release_head = reclaim_head || (bundle_valid_o && bundle_ready_i);

  // Delayed prediction
  // ------------------
  if (WaitForPrediction) begin : gen_prediction
    PREDICTION_T predictions_q[Depth];
    logic [Depth-1:0] prediction_done_q;
    slot_t reply_slot;
    logic reply_for_head;

    // L1 replies one cycle after allocation, when tail points past the owner.
    assign reply_slot = Depth == 1 ? '0 : tail_slot - 1'b1;

    // The correcting head may consume its own reply while it discards younger entries.
    assign reply_for_head      = prediction_valid_i && reply_slot == head_slot;
    assign head_reply_o        = reply_for_head && head_has_result;
    assign head_has_prediction = prediction_done_q[head_slot] || reply_for_head;
    assign bundle_prediction_o = reply_for_head ? prediction_i : predictions_q[head_slot];

    always_ff @(posedge clk_i) begin : prediction_update
      if (allocate) prediction_done_q[tail_slot] <= 1'b0;

      // An older stalled redirect can still discard the owner of this reply.
      if (prediction_valid_i && !discard && !hold_prediction_i) begin
        prediction_done_q[reply_slot] <= 1'b1;
        predictions_q[reply_slot]     <= prediction_i;
      end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk_i) disable iff (!rst_ni)
        $past(rst_ni) |-> prediction_valid_i == $past(allocate));
    assert property (@(posedge clk_i) disable iff (!rst_ni)
        prediction_valid_i |-> live_q[reply_slot] && !prediction_done_q[reply_slot] && reply_slot == $past(tail_slot));
`endif
  end else begin : gen_no_prediction
    // Prediction inputs are unused when fetch has no delayed lookup.
    logic unused_prediction;

    assign unused_prediction   = ^{hold_prediction_i, prediction_valid_i, prediction_i};
    assign head_reply_o        = 1'b0;
    assign head_has_prediction = 1'b1;
    assign bundle_prediction_o = '0;
  end

  // ------------
  // QUEUE UPDATE
  // ------------

  // Queue entries
  // -------------
  always_ff @(posedge clk_i) begin : entry_update
    if (allocate) begin
      requests_q[tail_slot]        <= launch_request_i;
      skipped_request_q[tail_slot] <= 1'b0;
    end

    if (skip_request) skipped_request_q[send_slot] <= 1'b1;
    if (result_accepted) results_q[fill_slot] <= result_i;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : live_update
    if (!rst_ni) live_q <= '0;
    else if (discard) live_q <= '0;
    else begin
      if (release_head) live_q[head_slot] <= 1'b0;
      if (allocate) live_q[tail_slot] <= 1'b1;
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : request_hold
    if (!rst_ni) request_stalled_q <= 1'b0;
    else request_stalled_q <= request_valid_o && !request_ready_i;
  end

  // Queue pointers
  // --------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : pointer_update
    if (!rst_ni) begin
      head_q <= '0;
      fill_q <= '0;
      send_q <= '0;
      tail_q <= '0;
    end else if (cancel_all) begin
      head_q <= '0;
      fill_q <= '0;
      send_q <= '0;
      tail_q <= '0;
    end else begin
      // On a cut, reclaim all returned slots, including a result accepted on this edge.
      if (discard) head_q <= fill_q + ptr_t'(advance_fill);
      else if (release_head) head_q <= head_q + 1'b1;
      if (advance_fill) fill_q <= fill_q + 1'b1;
      if (request_accepted || skip_request) send_q <= send_q + 1'b1;
      if (allocate) tail_q <= tail_q + 1'b1;
    end
  end

`ifndef SYNTHESIS
  assert property (@(posedge clk_i) disable iff (!rst_ni) (tail_q - head_q <= ptr_t'(Depth)));
  assert property (@(posedge clk_i) disable iff (!rst_ni) (fill_q - head_q <= send_q - head_q));
  assert property (@(posedge clk_i) disable iff (!rst_ni) (send_q - head_q <= tail_q - head_q));
`endif
endmodule
