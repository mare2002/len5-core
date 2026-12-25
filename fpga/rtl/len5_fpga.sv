// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

module len5_fpga #(
  parameter int unsigned IMEM_SIZE_BYTES = 65536,
  parameter int unsigned DMEM_SIZE_BYTES = 262144,
  parameter int unsigned IMEM_LATENCY    = 1,
  parameter int unsigned DMEM_LATENCY    = 1,
  parameter int unsigned FREQ_MHZ        = 50,
  parameter len5_config_pkg::len5_user_cfg_t UserCfg = len5_fpga_config_pkg::FPGA_USER_CFG
) (
  input logic clk_i,
  input logic rst_ni,

  input  logic [21:0] s_axi_awaddr,
  input  logic [ 2:0] s_axi_awprot,
  input  logic        s_axi_awvalid,
  output logic        s_axi_awready,
  input  logic [31:0] s_axi_wdata,
  input  logic [ 3:0] s_axi_wstrb,
  input  logic        s_axi_wvalid,
  output logic        s_axi_wready,
  output logic [ 1:0] s_axi_bresp,
  output logic        s_axi_bvalid,
  input  logic        s_axi_bready,
  input  logic [21:0] s_axi_araddr,
  input  logic [ 2:0] s_axi_arprot,
  input  logic        s_axi_arvalid,
  output logic        s_axi_arready,
  output logic [31:0] s_axi_rdata,
  output logic [ 1:0] s_axi_rresp,
  output logic        s_axi_rvalid,
  input  logic        s_axi_rready
);
  import len5_config_pkg::*;

  // The runner guarantees aligned DMEM and serial stores. Exit requires ordered replay.
  function automatic len5_cfg core_config(len5_user_cfg_t user);
    user.BOOT_PC        = 64'(runner_pkg::BOOT_PC);
    user.BB_DMEM_BASE   = 64'(runner_pkg::DMEM_BASE_ADDR);
    user.BB_DMEM_SIZE   = DMEM_SIZE_BYTES;
    user.BB_LEGACY_MEM  = 1'b0;
    user.BB_SERIAL_ADDR = 64'(runner_pkg::SERIAL_ADDR);
    user.BB_EXIT_ADDR   = 64'(runner_pkg::EXIT_ADDR);

    return build_config(user);
  endfunction

  localparam len5_cfg Len5Cfg = core_config(UserCfg);
  localparam int unsigned N = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  localparam int unsigned TagLen = Len5Cfg.BUFF_IDX_LEN;

  logic core_rst_n;
  logic mem_flush;
  logic instr_req;
  logic instr_gnt;
  logic instr_rvalid;
  logic instr_rready;
  logic instr_we;
  logic [63:0] instr_addr;
  logic [N-1:0][31:0] instr_rdata;
  logic [N-1:0] instr_except_raised;
  len5_pkg::except_code_t [N-1:0] instr_except_code;
  logic data_load_flush;
  logic data_load_req;
  logic data_load_gnt;
  logic data_load_rvalid;
  logic data_load_rready;
  logic data_load_we;
  logic [63:0] data_load_addr;
  logic [TagLen-1:0] data_load_request_tag;
  logic [7:0] data_load_be;
  logic [63:0] data_load_rdata;
  logic [TagLen-1:0] data_load_response_tag;
  logic data_load_except_raised;
  len5_pkg::except_code_t data_load_except_code;
  logic data_store_req;
  logic data_store_gnt;
  logic data_store_rvalid;
  logic data_store_rready;
  logic data_store_we;
  logic [63:0] data_store_addr;
  logic [TagLen-1:0] data_store_request_tag;
  logic [7:0] data_store_be;
  logic [63:0] data_store_wdata;
  logic [TagLen-1:0] data_store_response_tag;
  logic data_store_except_raised;
  len5_pkg::except_code_t data_store_except_code;

  runner_memory #(
    .IMEM_SIZE_BYTES(IMEM_SIZE_BYTES),
    .DMEM_SIZE_BYTES(DMEM_SIZE_BYTES),
    .IMEM_LATENCY   (IMEM_LATENCY),
    .DMEM_LATENCY   (DMEM_LATENCY),
    .FREQ_MHZ       (FREQ_MHZ),
    .N              (N),
    .TagLen         (TagLen),
    .LoadDrain      (Len5Cfg.LOAD_BUFFER_DRAIN_ON_FLUSH)
  ) u_memory (
    .clk_i,
    .rst_ni,
    .s_axi_awaddr,
    .s_axi_awprot,
    .s_axi_awvalid,
    .s_axi_awready,
    .s_axi_wdata,
    .s_axi_wstrb,
    .s_axi_wvalid,
    .s_axi_wready,
    .s_axi_bresp,
    .s_axi_bvalid,
    .s_axi_bready,
    .s_axi_araddr,
    .s_axi_arprot,
    .s_axi_arvalid,
    .s_axi_arready,
    .s_axi_rdata,
    .s_axi_rresp,
    .s_axi_rvalid,
    .s_axi_rready,
    .core_rst_no                (core_rst_n),
    .mem_flush_i                (mem_flush),
    .instr_req_i                (instr_req),
    .instr_gnt_o                (instr_gnt),
    .instr_rvalid_o             (instr_rvalid),
    .instr_rready_i             (instr_rready),
    .instr_we_i                 (instr_we),
    .instr_addr_i               (instr_addr),
    .instr_rdata_o              (instr_rdata),
    .instr_except_raised_o      (instr_except_raised),
    .instr_except_code_o        (instr_except_code),
    .data_load_flush_i          (data_load_flush),
    .data_load_req_i            (data_load_req),
    .data_load_gnt_o            (data_load_gnt),
    .data_load_rvalid_o         (data_load_rvalid),
    .data_load_rready_i         (data_load_rready),
    .data_load_we_i             (data_load_we),
    .data_load_addr_i           (data_load_addr),
    .data_load_tag_i            (data_load_request_tag),
    .data_load_be_i             (data_load_be),
    .data_load_rdata_o          (data_load_rdata),
    .data_load_tag_o            (data_load_response_tag),
    .data_load_except_raised_o  (data_load_except_raised),
    .data_load_except_code_o    (data_load_except_code),
    .data_store_req_i           (data_store_req),
    .data_store_gnt_o           (data_store_gnt),
    .data_store_rvalid_o        (data_store_rvalid),
    .data_store_rready_i        (data_store_rready),
    .data_store_we_i            (data_store_we),
    .data_store_addr_i          (data_store_addr),
    .data_store_tag_i           (data_store_request_tag),
    .data_store_be_i            (data_store_be),
    .data_store_wdata_i         (data_store_wdata),
    .data_store_tag_o           (data_store_response_tag),
    .data_store_except_raised_o (data_store_except_raised),
    .data_store_except_code_o   (data_store_except_code)
  );

  len5_top #(
    .Len5Cfg(Len5Cfg)
  ) u_len5 (
    .clk_i,
    .rst_ni(core_rst_n),
    .mem_flush_o                (mem_flush),
    .instr_req_o                (instr_req),
    .instr_gnt_i                (instr_gnt),
    .instr_rvalid_i             (instr_rvalid),
    .instr_rready_o             (instr_rready),
    .instr_we_o                 (instr_we),
    .instr_addr_o               (instr_addr),
    .instr_rdata_i              (instr_rdata),
    .instr_except_raised_i      (instr_except_raised),
    .instr_except_code_i        (instr_except_code),
    .data_load_flush_o          (data_load_flush),
    .data_load_req_o            (data_load_req),
    .data_load_gnt_i            (data_load_gnt),
    .data_load_rvalid_i         (data_load_rvalid),
    .data_load_rready_o         (data_load_rready),
    .data_load_we_o             (data_load_we),
    .data_load_addr_o           (data_load_addr),
    .data_load_tag_o            (data_load_request_tag),
    .data_load_be_o             (data_load_be),
    .data_load_rdata_i          (data_load_rdata),
    .data_load_tag_i            (data_load_response_tag),
    .data_load_except_raised_i  (data_load_except_raised),
    .data_load_except_code_i    (data_load_except_code),
    .data_store_req_o           (data_store_req),
    .data_store_gnt_i           (data_store_gnt),
    .data_store_rvalid_i        (data_store_rvalid),
    .data_store_rready_o        (data_store_rready),
    .data_store_we_o            (data_store_we),
    .data_store_addr_o          (data_store_addr),
    .data_store_tag_o           (data_store_request_tag),
    .data_store_be_o            (data_store_be),
    .data_store_wdata_o         (data_store_wdata),
    .data_store_tag_i           (data_store_response_tag),
    .data_store_except_raised_i (data_store_except_raised),
    .data_store_except_code_i   (data_store_except_code),
    .irq_i         ('0),
    .irq_ack_o     (),
    .irq_id_o      (),
    .fetch_enable_i(1'b1),
    .core_sleep_o  ()
  );
endmodule
