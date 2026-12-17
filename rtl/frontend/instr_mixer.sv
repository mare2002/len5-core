module instr_mixer #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG
) (
  input  logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] valid_i,
  input  len5_pkg::instr_t        [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instructions_i,
  input  logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] taken_i,
  input  logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_raised_i,
  input  fetch_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_code_i,
  output logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] valid_o,
  output len5_pkg::instr_t        [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instructions_o,
  output logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] taken_o,
  output logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_raised_o,
  output fetch_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_code_o
);

  import len5_config_pkg::*;
  import len5_pkg::*;
  import fetch_pkg::*;

  // ----------------------
  // INSTRUCTION COMPACTION
  // ----------------------
  generate
    //in case of single issue there is no need to do anything
    if (Len5Cfg.LEN5_MULTIPLE_ISSUES == 1) begin : gen_one_instr
      assign valid_o         = valid_i;
      assign instructions_o  = instructions_i;
      assign taken_o          = taken_i;
      assign except_raised_o = except_raised_i;
      assign except_code_o   = except_code_i;
    end else begin : gen_mult_instr
      //in case of multiple issues create a multiplexer network which shifts the outputs
      instr_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] intermediate_instr;
      logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] intermediate_valid;
      logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] intermediate_prediction;
      logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] intermediate_exc_raised;
      except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] intermediate_exc_code;

      assign intermediate_instr[0]      = instructions_i;
      assign intermediate_prediction[0] = taken_i;
      assign intermediate_exc_raised[0] = except_raised_i;
      assign intermediate_exc_code[0]   = except_code_i;
      assign intermediate_valid[0]      = valid_i;

      // Shift network
      // -------------
      always_comb begin : gen_muxes
        for (int i = 1; i < Len5Cfg.LEN5_MULTIPLE_ISSUES; i++) begin
          for (int j = 0; j < Len5Cfg.LEN5_MULTIPLE_ISSUES; j++) begin
            if (j != Len5Cfg.LEN5_MULTIPLE_ISSUES - 1) begin
              intermediate_instr[i][j] = (intermediate_valid[i-1][0]) ? intermediate_instr[i-1][j] : intermediate_instr[i-1][j+1];
              intermediate_prediction[i][j] = (intermediate_valid[i-1][0]) ? intermediate_prediction[i-1][j] : intermediate_prediction[i-1][j+1];
              intermediate_exc_raised[i][j] = (intermediate_valid[i-1][0]) ? intermediate_exc_raised[i-1][j] : intermediate_exc_raised[i-1][j+1];
              intermediate_exc_code[i][j] = (intermediate_valid[i-1][0]) ? intermediate_exc_code[i-1][j] : intermediate_exc_code[i-1][j+1];
              intermediate_valid[i][j] = (intermediate_valid[i-1][0]) ? intermediate_valid[i-1][j] : intermediate_valid[i-1][j+1];
            end else begin
              intermediate_instr[i][j] = (intermediate_valid[i-1][0]) ? intermediate_instr[i-1][j] : '0;
              intermediate_prediction[i][j] = (intermediate_valid[i-1][0]) ? intermediate_prediction[i-1][j] : '0;
              intermediate_exc_raised[i][j] = (intermediate_valid[i-1][0]) ? intermediate_exc_raised[i-1][j] : '0;
              intermediate_exc_code[i][j] = (intermediate_valid[i-1][0]) ? intermediate_exc_code[i-1][j] : E_UNKNOWN;
              intermediate_valid[i][j] = (intermediate_valid[i-1][0]) ? intermediate_valid[i-1][j] : '0;
            end
          end
        end
      end

      // Compacted instructions
      // ----------------------
      assign instructions_o  = intermediate_instr[Len5Cfg.LEN5_MULTIPLE_ISSUES-1];
      assign taken_o          = intermediate_prediction[Len5Cfg.LEN5_MULTIPLE_ISSUES-1];
      assign except_raised_o = intermediate_exc_raised[Len5Cfg.LEN5_MULTIPLE_ISSUES-1];
      assign except_code_o   = intermediate_exc_code[Len5Cfg.LEN5_MULTIPLE_ISSUES-1];
      assign valid_o         = intermediate_valid[Len5Cfg.LEN5_MULTIPLE_ISSUES-1];
    end
  endgenerate
endmodule
