// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module fetch_request_queue_tb;
  typedef logic [7:0] data_t;
  logic clk = 1'b0;
  logic rst_n = 1'b0;
  always #5 clk = ~clk;

  logic flush, discard, launch_valid, launch_ready;
  logic request_valid, request_ready, result_valid, result_ready;
  logic pred_valid, head_reply, bundle_valid, bundle_ready;
  logic hold_prediction;
  data_t launch_data, request_data, result_data, pred_data, bundle_request, bundle_result, bundle_pred;

  fetch_request_queue #(
    .REQUEST_T(data_t), .RESULT_T(data_t), .PREDICTION_T(data_t), .Depth(4)
  ) dut (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(flush), .discard_younger_i(discard),
    .launch_valid_i(launch_valid), .launch_ready_o(launch_ready),
    .launch_request_i(launch_data),
    .request_valid_o(request_valid), .request_ready_i(request_ready), .request_o(request_data),
    .result_valid_i(result_valid), .result_ready_o(result_ready), .result_i(result_data),
    .prediction_valid_i(pred_valid),
    .prediction_i(pred_data), .head_reply_o(head_reply), .hold_prediction_i(hold_prediction),
    .bundle_valid_o(bundle_valid), .bundle_ready_i(bundle_ready),
    .bundle_request_o(bundle_request), .bundle_result_o(bundle_result),
    .bundle_prediction_o(bundle_pred)
  );

  // Model the synchronous L1 response independently of the queue pointers.
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) pred_valid <= 1'b0;
    else pred_valid <= launch_valid && launch_ready;
  end
  always_ff @(posedge clk) begin
    if (launch_valid && launch_ready) pred_data <= launch_data ^ 8'h80;
  end

  task automatic tick();
    @(posedge clk);
    @(negedge clk);
  endtask

  task automatic offer(data_t data);
    launch_valid = 1'b1;
    launch_data = data;
    #1;
    assert (launch_ready);
    tick();
    launch_valid = 1'b0;
  endtask

  initial begin
    tick();
    rst_n = 1'b1;

    // A response can beat prediction. Publication waits for both.
    request_ready = 1'b1;
    result_valid = 1'b1;
    result_data = 8'h10;
    offer(8'h01);
    result_valid = 1'b0;

    #1;
    assert (head_reply && bundle_valid && bundle_request == 8'h01 &&
        bundle_result == 8'h10 && bundle_pred == 8'h81);
    tick();
    assert (bundle_valid && bundle_request == 8'h01 &&
            bundle_result == 8'h10 && bundle_pred == 8'h81);

    request_ready = 1'b0;
    offer(8'h02);
    offer(8'h03);
    assert (request_valid && request_data == 8'h02);
    // Accept the correcting bundle and kill its successors without withdrawing
    // the second request's held offer. The unsent third slot owes no response.
    discard = 1'b1;
    bundle_ready = 1'b1;
    #1;
    assert (!head_reply && bundle_valid);
    tick();
    assert (!bundle_valid && request_valid && request_data == 8'h02);
    discard = 1'b0;

    request_ready = 1'b1;
    result_valid = 1'b1;
    result_data = 8'hff;
    tick();
    result_valid = 1'b0;
    repeat (3) tick();
    assert (!request_valid && !bundle_valid && launch_ready);

    // Consecutive replies behind a stalled head must update different slots.
    bundle_ready = 1'b0;
    result_valid = 1'b1;
    result_data = 8'h90;
    offer(8'h40);
    result_data = 8'h91;
    offer(8'h41);
    result_valid = 1'b0;
    #1;
    assert (!head_reply && bundle_valid && bundle_request == 8'h40 && bundle_pred == 8'hc0);
    tick();
    bundle_ready = 1'b1;
    tick();
    assert (bundle_valid && bundle_request == 8'h41 && bundle_result == 8'h91 && bundle_pred == 8'hc1);
    tick();

    // A blocked correction suppresses storage of a younger reply.
    bundle_ready = 1'b0;
    result_valid = 1'b1;
    offer(8'ha0);
    result_valid = 1'b0;
    hold_prediction = 1'b1;
    tick();
    hold_prediction = 1'b0;
    #1;
    assert (!bundle_valid);
    discard = 1'b1;
    tick();
    discard = 1'b0;
    bundle_ready = 1'b1;

    // Repeated ring reuse pairs the request, response and prediction.
    for (int i = 0; i < 9; i++) begin
      result_valid = 1'b1;
      result_data = 8'(i + 32);
      offer(8'(i + 16));
      result_valid = 1'b0;
      #1;
      assert (bundle_valid && bundle_request == 8'(i + 16) &&
              bundle_result == 8'(i + 32) && bundle_pred == (8'(i + 16) ^ 8'h80));
      tick();
      #1;
      assert (!bundle_valid);
    end
    // An architectural redirect in drain mode preserves the old bus debt.
    offer(8'he0);
    flush = 1'b1;
    #1;
    assert (result_ready && !head_reply && !launch_ready);
    tick();
    flush = 1'b0;
    offer(8'he1);
    result_valid = 1'b1;
    result_data = 8'hff;
    tick();
    // The previous beat reclaimed its dead owner. This beat can publish immediately.
    result_data = 8'h81;
    #1;
    assert (bundle_valid && bundle_request == 8'he1 &&
            bundle_result == 8'h81 && bundle_pred == 8'h61);
    tick();
    result_valid = 1'b0;
    #1;
    assert (!bundle_valid);

    $display("PASS fetch request queue association, held request, selective drain, and wrap");
    $finish;
  end
endmodule
