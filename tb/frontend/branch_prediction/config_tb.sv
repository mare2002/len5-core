// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module branch_predictor_config_tb;
  import len5_config_pkg::*;

  initial begin
    len5_user_cfg_t user_cfg;
    len5_cfg cfg;

    int invalid_direction;
    if ($value$plusargs("direction_only=%d", invalid_direction)) begin
      user_cfg = DEFAULT_LEN5_USER_CFG;
      user_cfg.BP.L0_EN = 1'b0;
      user_cfg.BP.L1_EN = 1'b0;
      user_cfg.BP.DIR_PRED = bp_dir_e'(invalid_direction);
      cfg = build_config(user_cfg);
      if (check_build(cfg)) $fatal(1, "Accepted direction-only configuration");
      $finish;
    end

    for (int selects = 0; selects < 8; selects++) begin
      for (int direction = 0; direction <= int'(BP_TAGE); direction++) begin
        if (direction != int'(BP_OFF) && selects[1:0] == 0) continue;
        for (int width = 1; width <= 8; width *= 2) begin
          user_cfg = DEFAULT_LEN5_USER_CFG;
          user_cfg.ISSUE_WIDTH = width;
          user_cfg.BU_ISSUE_WIDTH = width;
          user_cfg.BP.L0_EN = selects[0];
          user_cfg.BP.L1_EN = selects[1];
          user_cfg.BP.RAS_EN = selects[2];
          user_cfg.BP.DIR_PRED = bp_dir_e'(direction);
          user_cfg.BP.L0_ENTRIES = 1;
          user_cfg.BP.L1_SETS = 1;
          user_cfg.BP.L1_WAYS = 1;
          user_cfg.BP.EBTB_ENTRIES = selects[0] ? 1 : 0;
          user_cfg.BP.DIR_ROWS = 1;
          user_cfg.BP.BTQ_DEPTH = 1;
          user_cfg.BP.TAGE_N = 1;
          user_cfg.BP.TAGE_TABLES[0].rows = 1;

          cfg = build_config(user_cfg);
          if (!check_build(cfg) || cfg.BP.BTQ_ALLOC_WIDTH != width ||
              cfg.CFI_ID_BITS != 9)
            $fatal(1, "Branch predictor configuration did not round trip");
        end
      end
    end

    $display("PASS branch predictor configuration (20 selections × 4 issue widths)");
    $finish;
  end
endmodule
