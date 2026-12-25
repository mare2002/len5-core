// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Native instructions, loads and stores do not traverse AXI.
module runner_memory #(
  parameter int unsigned IMEM_SIZE_BYTES = 65536,
  parameter int unsigned DMEM_SIZE_BYTES = 262144,
  parameter int unsigned IMEM_LATENCY    = 1,
  parameter int unsigned DMEM_LATENCY    = 1,
  parameter int unsigned FREQ_MHZ        = 50,
  parameter int unsigned N = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_MULTIPLE_ISSUES,
  parameter int unsigned TagLen = len5_config_pkg::DEFAULT_LEN5_CFG.BUFF_IDX_LEN,
  parameter bit LoadDrain = len5_config_pkg::DEFAULT_LEN5_CFG.LOAD_BUFFER_DRAIN_ON_FLUSH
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
  input  logic        s_axi_rready,

  output logic core_rst_no,
  input  logic mem_flush_i,

  input  logic instr_req_i,
  output logic instr_gnt_o,
  output logic instr_rvalid_o,
  input  logic instr_rready_i,
  input  logic instr_we_i,
  input  logic [63:0] instr_addr_i,
  output logic [N-1:0][31:0] instr_rdata_o,
  output logic [N-1:0] instr_except_raised_o,
  output len5_pkg::except_code_t [N-1:0] instr_except_code_o,

  input  logic data_load_flush_i,
  input  logic data_load_req_i,
  output logic data_load_gnt_o,
  output logic data_load_rvalid_o,
  input  logic data_load_rready_i,
  input  logic data_load_we_i,
  input  logic [63:0] data_load_addr_i,
  input  logic [TagLen-1:0] data_load_tag_i,
  input  logic [7:0] data_load_be_i,
  output logic [63:0] data_load_rdata_o,
  output logic [TagLen-1:0] data_load_tag_o,
  output logic data_load_except_raised_o,
  output len5_pkg::except_code_t data_load_except_code_o,

  input  logic data_store_req_i,
  output logic data_store_gnt_o,
  output logic data_store_rvalid_o,
  input  logic data_store_rready_i,
  input  logic data_store_we_i,
  input  logic [63:0] data_store_addr_i,
  input  logic [TagLen-1:0] data_store_tag_i,
  input  logic [7:0] data_store_be_i,
  input  logic [63:0] data_store_wdata_i,
  output logic [TagLen-1:0] data_store_tag_o,
  output logic data_store_except_raised_o,
  output len5_pkg::except_code_t data_store_except_code_o
);
  import len5_pkg::*;
  import runner_pkg::*;

  localparam int unsigned IShift = $clog2(4*N);
  localparam int unsigned IAddr = $clog2(IMEM_SIZE_BYTES) - IShift;
  localparam int unsigned DAddr = $clog2(DMEM_SIZE_BYTES) - 3;
  localparam int unsigned CountBits = $clog2(LOG_SIZE_BYTES + 1);

  typedef struct packed {
    logic [TagLen-1:0] tag;
    logic [2:0]        offset;
    logic [7:0]        be;
    except_code_t      code;
  } load_meta_t;

  if (!(IMEM_LATENCY inside {1, 2}) || !(DMEM_LATENCY inside {1, 2}) ||
      !(N inside {1, 2, 4, 8}) || IMEM_SIZE_BYTES < 32768 || IMEM_SIZE_BYTES > 262144 ||
      DMEM_SIZE_BYTES < 32768 || DMEM_SIZE_BYTES > 1048576 ||
      (IMEM_SIZE_BYTES & (IMEM_SIZE_BYTES - 1)) != 0 ||
      (DMEM_SIZE_BYTES & (DMEM_SIZE_BYTES - 1)) != 0) begin : gen_bad_params
    $fatal(1, "Unsupported FPGA RAM geometry or latency");
  end

  logic active_q, stopping_q, run, done_q, abort_q, error_q, overflow_q;
  logic armed_q, wrote_i_q, wrote_d_q, clear_cmd, start_cmd, abort_cmd;
  logic [31:0] session_q, runs_q, fault_q;
  logic [ 7:0] exit_q;
  logic [CountBits-1:0] count_q;
  logic fetch, load, store, serial_write, exit_write, store_fault;
  logic imem_read, imem_write, dmem_read, dmem_write;
  logic [IAddr-1:0] imem_raddr;
  logic [DAddr-1:0] dmem_raddr, dmem_waddr;
  logic [32*N-1:0] imem_word, instr_data;
  logic [4*N-1:0] imem_be;
  logic [63:0] dmem_word, load_data, dmem_wdata;
  logic [7:0] dmem_be;
  logic fetch_advance, load_advance, store_advance, load_cancel, collision;
  logic fetch_in_range, load_in_range, store_in_range, serial_hit, exit_hit;
  logic [IAddr-1:0] instr_idx;
  logic [DAddr-1:0] load_idx, store_idx;
  except_code_t instr_code, fetch_code, store_code;
  load_meta_t load_meta, answer;
  logic [63:0] shifted_data;

  // Processor-system port
  logic ps_owner, ps_read, ps_write, ps_error, ps_memory, ps_aligned;
  logic ps_imem, ps_dmem, ps_log, reg_valid, session_write;
  logic [31:0] ps_addr, ps_wdata, ps_rdata, reg_data, reg_q;
  logic [3:0] ps_strb;
  logic imem_sel_q, dmem_sel_q, log_sel_q;
  logic [4:0] lane_q;
  logic [31:0] log_data;
  logic log_write, log_read, log_full;

  runner_axi u_axi (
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
    .owner_i (!active_q),
    .owner_o (ps_owner),
    .read_o  (ps_read),
    .write_o (ps_write),
    .addr_o  (ps_addr),
    .wdata_o (ps_wdata),
    .strb_o  (ps_strb),
    .error_i (ps_error),
    .rdata_i (ps_rdata)
  );

  assign ps_aligned = ps_addr[1:0] == '0;
  assign ps_imem = ps_addr >= IMEM_OFFSET && ps_addr < IMEM_OFFSET + IMEM_SIZE_BYTES;
  assign ps_dmem = ps_addr >= DMEM_OFFSET && ps_addr < DMEM_OFFSET + DMEM_SIZE_BYTES;
  assign ps_log  = ps_addr >= LOG_OFFSET && ps_addr < LOG_OFFSET + LOG_SIZE_BYTES;
  assign ps_memory = ps_owner && ps_aligned && (ps_imem || ps_dmem);

  assign session_write = ps_write && ps_owner && ps_addr == REG_SESSION && &ps_strb;
  assign clear_cmd = ps_write && ps_owner && ps_addr == REG_CMD && &ps_strb && ps_wdata == CMD_CLEAR;
  assign start_cmd = ps_write && ps_owner && ps_addr == REG_CMD && &ps_strb && ps_wdata == CMD_START &&
                     armed_q && wrote_i_q && wrote_d_q;
  assign abort_cmd = ps_write && ps_addr == REG_CMD && &ps_strb && ps_wdata == CMD_ABORT;
  assign ps_error = ps_write ? !(ps_memory || session_write || clear_cmd || start_cmd || abort_cmd) :
                               !(ps_memory || (ps_log && ps_owner && ps_aligned) || reg_valid);

  always_comb begin : status_mux
    reg_valid = 1'b1;
    unique case (ps_addr)
      REG_ID:        reg_data = RUNNER_ID;
      REG_VERSION:   reg_data = RUNNER_VERSION;
      REG_IMEM_SIZE: reg_data = IMEM_SIZE_BYTES;
      REG_DMEM_SIZE: reg_data = DMEM_SIZE_BYTES;
      REG_LOG_SIZE:  reg_data = LOG_SIZE_BYTES;
      REG_BOOT_PC:   reg_data = BOOT_PC;
      REG_FREQ_MHZ:  reg_data = FREQ_MHZ;
      REG_LATENCY:   reg_data = (DMEM_LATENCY << 16) | IMEM_LATENCY;
      REG_STATUS:    reg_data = {26'b0, abort_q, overflow_q, error_q, done_q, active_q, !active_q};
      REG_EXIT:      reg_data = 32'(exit_q);
      REG_COUNT:     reg_data = 32'(count_q);
      REG_FAULT:     reg_data = fault_q;
      REG_SESSION:   reg_data = session_q;
      REG_RUNS:      reg_data = runs_q;
      REG_IMEM_BASE: reg_data = IMEM_BASE_ADDR;
      REG_DMEM_BASE: reg_data = DMEM_BASE_ADDR;
      REG_IMPL:      reg_data = RAM_IMPL;
      default: begin
        reg_valid = 1'b0;
        reg_data  = '0;
      end
    endcase
  end

  always_ff @(posedge clk_i) begin : loader_read
    if (ps_read) begin
      reg_q      <= reg_data;
      imem_sel_q <= ps_imem;
      dmem_sel_q <= ps_dmem;
      log_sel_q  <= ps_log;
      lane_q     <= ps_addr[4:0];
    end
  end
  assign ps_rdata = imem_sel_q ? imem_word[8*lane_q[IShift-1:0]+:32] :
                    dmem_sel_q ? (lane_q[2] ? dmem_word[63:32] : dmem_word[31:0]) :
                    log_sel_q  ? log_data : reg_q;

  // Retire the terminating store response before publishing DONE and READY.
  assign core_rst_no = rst_ni && active_q;
  assign run = core_rst_no && !stopping_q;

  always_ff @(posedge clk_i or negedge rst_ni) begin : ownership
    if (!rst_ni) begin
      active_q   <= 1'b0;
      stopping_q <= 1'b0;
      done_q     <= 1'b0;
      armed_q    <= 1'b0;
      wrote_i_q  <= 1'b0;
      wrote_d_q  <= 1'b0;
      session_q  <= '0;
      runs_q     <= '0;
    end else begin
      if (session_write) session_q <= ps_wdata;
      if (clear_cmd) begin
        armed_q   <= 1'b1;
        done_q    <= 1'b0;
        wrote_i_q <= 1'b0;
        wrote_d_q <= 1'b0;
      end else if (start_cmd) begin
        active_q <= 1'b1;
        armed_q  <= 1'b0;
        runs_q   <= runs_q + 1'b1;
      end else if (stopping_q) begin
        active_q   <= 1'b0;
        stopping_q <= 1'b0;
        done_q     <= 1'b1;
      end else if (run && (exit_write || abort_cmd || store_fault)) begin
        stopping_q <= 1'b1;
      end else if (ps_write && ps_memory && (|ps_strb)) begin
        if (ps_imem) wrote_i_q <= 1'b1;
        if (ps_dmem) wrote_d_q <= 1'b1;
      end
    end
  end

  // Fetch/load faults can be speculative. Record their address, but only
  // terminate on a bad authorized store, explicit exit or abort.
  always_ff @(posedge clk_i or negedge rst_ni) begin : results
    if (!rst_ni) begin
      count_q    <= '0;
      exit_q     <= '0;
      fault_q    <= '0;
      abort_q    <= 1'b0;
      overflow_q <= 1'b0;
      error_q    <= 1'b0;
    end else if (clear_cmd) begin
      count_q    <= '0;
      exit_q     <= '0;
      fault_q    <= '0;
      abort_q    <= 1'b0;
      overflow_q <= 1'b0;
      error_q    <= 1'b0;
    end else if (run) begin
      if (log_write) count_q <= count_q + 1'b1;
      if (serial_write && log_full) overflow_q <= 1'b1;
      if (exit_write) exit_q <= data_store_wdata_i[7:0];
      if (abort_cmd) abort_q <= 1'b1;
      if (abort_cmd || store_fault || (serial_write && log_full)) error_q <= 1'b1;
      if (store_fault) fault_q <= data_store_addr_i[31:0];
      else if (load && load_meta.code != E_UNKNOWN) fault_q <= data_load_addr_i[31:0];
      else if (fetch && instr_code != E_UNKNOWN) fault_q <= instr_addr_i[31:0];
    end
  end

  // Dedicated BRAM. A full buffer cannot wrap.
  (* ram_style = "block" *) logic [31:0] log_mem[LOG_SIZE_BYTES/4];
  assign log_full  = count_q == CountBits'(LOG_SIZE_BYTES);
  assign log_write = serial_write && !log_full;
  assign log_read  = ps_read && ps_owner && ps_log && ps_aligned;
  always_ff @(posedge clk_i) begin : output_capture
    if (log_read) log_data <= log_mem[ps_addr[CountBits-2:2]];
    if (log_write) begin
      for (int lane = 0; lane < 4; lane++) begin
        if (count_q[1:0] == 2'(lane)) log_mem[count_q[CountBits-2:2]][8*lane+:8] <= data_store_wdata_i[7:0];
      end
    end
  end

  // Aligned banks always contain complete bundles.
  assign instr_gnt_o = run && fetch_advance && !mem_flush_i;
  assign fetch = instr_gnt_o && instr_req_i;
  assign instr_idx = IAddr'((instr_addr_i - 64'(IMEM_BASE_ADDR)) >> IShift);
  assign fetch_in_range = instr_addr_i >= 64'(IMEM_BASE_ADDR) &&
                          instr_addr_i < 64'(IMEM_BASE_ADDR) + 64'(IMEM_SIZE_BYTES);
  assign instr_code = |instr_addr_i[1:0] ? E_I_ADDR_MISALIGNED :
                      !fetch_in_range || instr_we_i ? E_I_ACCESS_FAULT : E_UNKNOWN;
  assign imem_read  = run ? fetch && instr_code == E_UNKNOWN : ps_read && ps_memory && ps_imem;
  assign imem_raddr = run ? instr_idx : ps_addr[IAddr+IShift-1:IShift];
  assign imem_write = ps_write && ps_memory && ps_imem;
  assign imem_be = (4*N)'(ps_strb) << ps_addr[IShift-1:0];

  runner_ram #(
    .Width(32*N),
    .Bytes(IMEM_SIZE_BYTES)
  ) u_imem (
    .clk_i,
    .read_i (imem_read),
    .raddr_i(imem_raddr),
    .rdata_o(imem_word),
    .write_i(imem_write),
    .waddr_i(ps_addr[IAddr+IShift-1:IShift]),
    .wdata_i({N{ps_wdata}}),
    .be_i   (imem_be)
  );

  runner_response #(
    .Latency(IMEM_LATENCY),
    .Width  (32*N),
    .MetaT  (except_code_t)
  ) u_fetch (
    .clk_i,
    .rst_ni   (core_rst_no),
    .clear_i  (mem_flush_i),
    .accept_i (fetch),
    .meta_i   (instr_code),
    .ram_i    (imem_word),
    .advance_o(fetch_advance),
    .valid_o  (instr_rvalid_o),
    .ready_i  (instr_rready_i),
    .meta_o   (fetch_code),
    .data_o   (instr_data)
  );
  assign instr_rdata_o = fetch_code == E_UNKNOWN ? instr_data : '0;
  assign instr_except_raised_o = {N{fetch_code != E_UNKNOWN}};
  assign instr_except_code_o = {N{fetch_code}};

  // Masks encode the size before byte lane positioning.
  function automatic logic bad_alignment(logic [2:0] offset, logic [7:0] be);
    case (be)
      8'h03: return offset[0];
      8'h0f: return |offset[1:0];
      8'hff: return |offset;
      default: return 1'b0;
    endcase
  endfunction

  assign load_in_range = data_load_addr_i >= 64'(DMEM_BASE_ADDR) &&
                         data_load_addr_i < 64'(DMEM_BASE_ADDR) + 64'(DMEM_SIZE_BYTES);
  assign store_in_range = data_store_addr_i >= 64'(DMEM_BASE_ADDR) &&
                          data_store_addr_i < 64'(DMEM_BASE_ADDR) + 64'(DMEM_SIZE_BYTES);
  assign serial_hit = data_store_addr_i == 64'(SERIAL_ADDR);
  assign exit_hit   = data_store_addr_i == 64'(EXIT_ADDR);
  assign load_idx  = DAddr'((data_load_addr_i - 64'(DMEM_BASE_ADDR)) >> 3);
  assign store_idx = DAddr'((data_store_addr_i - 64'(DMEM_BASE_ADDR)) >> 3);
  assign load_meta.tag = data_load_tag_i;
  assign load_meta.offset = data_load_addr_i[2:0];
  assign load_meta.be = data_load_be_i;
  assign load_meta.code = bad_alignment(data_load_addr_i[2:0], data_load_be_i) ? E_LD_ADDR_MISALIGNED :
                          !load_in_range || data_load_we_i ||
                          !(data_load_be_i inside {8'h01, 8'h03, 8'h0f, 8'hff}) ? E_LD_ACCESS_FAULT : E_UNKNOWN;

  assign store_code = !data_store_we_i ? E_ST_ACCESS_FAULT :
                      bad_alignment(data_store_addr_i[2:0], data_store_be_i) ? E_ST_ADDR_MISALIGNED :
                      !(store_in_range || serial_hit || exit_hit) ||
                      !(data_store_be_i inside {8'h01, 8'h03, 8'h0f, 8'hff}) ? E_ST_ACCESS_FAULT : E_UNKNOWN;

  assign store_advance = !data_store_rvalid_o || data_store_rready_i;
  assign data_store_gnt_o = run && store_advance;
  assign store = data_store_req_i && data_store_gnt_o;
  assign store_fault = store && store_code != E_UNKNOWN;
  assign serial_write = store && !store_fault && serial_hit;
  assign exit_write   = store && !store_fault && exit_hit;

  // Keep collisions independent of UltraRAM port ordering.
  assign collision = store && store_in_range && load_idx == store_idx;
  assign load_cancel = !LoadDrain && data_load_flush_i;
  assign data_load_gnt_o = run && load_advance && !collision && !load_cancel;
  assign load = data_load_req_i && data_load_gnt_o;

  assign dmem_read = run ? load && load_meta.code == E_UNKNOWN : ps_read && ps_memory && ps_dmem;
  assign dmem_write = run ? store && store_in_range && !store_fault : ps_write && ps_memory && ps_dmem;
  assign dmem_raddr = run ? load_idx : ps_addr[DAddr+2:3];
  assign dmem_waddr = run ? store_idx : ps_addr[DAddr+2:3];
  assign dmem_wdata = run ? data_store_wdata_i << (8 * data_store_addr_i[2:0]) : {2{ps_wdata}};
  assign dmem_be = run ? data_store_be_i << data_store_addr_i[2:0] :
                   ps_addr[2] ? {ps_strb, 4'b0} : {4'b0, ps_strb};

  runner_ram #(
    .Width(64),
    .Bytes(DMEM_SIZE_BYTES)
  ) u_dmem (
    .clk_i,
    .read_i (dmem_read),
    .raddr_i(dmem_raddr),
    .rdata_o(dmem_word),
    .write_i(dmem_write),
    .waddr_i(dmem_waddr),
    .wdata_i(dmem_wdata),
    .be_i   (dmem_be)
  );

  runner_response #(
    .Latency(DMEM_LATENCY),
    .Width  (64),
    .MetaT  (load_meta_t)
  ) u_load (
    .clk_i,
    .rst_ni   (core_rst_no),
    .clear_i  (load_cancel),
    .accept_i (load),
    .meta_i   (load_meta),
    .ram_i    (dmem_word),
    .advance_o(load_advance),
    .valid_o  (data_load_rvalid_o),
    .ready_i  (data_load_rready_i),
    .meta_o   (answer),
    .data_o   (load_data)
  );

  assign data_load_tag_o = answer.tag;
  assign data_load_except_code_o = answer.code;
  assign data_load_except_raised_o = answer.code != E_UNKNOWN;
  assign shifted_data = load_data >> (8 * answer.offset);
  for (genvar b = 0; b < 8; b++) begin : gen_load_byte
    assign data_load_rdata_o[8*b+:8] = answer.be[b] && !data_load_except_raised_o ? shifted_data[8*b+:8] : '0;
  end

  always_ff @(posedge clk_i or negedge core_rst_no) begin : store_response
    if (!core_rst_no) data_store_rvalid_o <= 1'b0;
    else if (store_advance) data_store_rvalid_o <= store;
  end
  always_ff @(posedge clk_i) begin
    if (store) begin
      data_store_tag_o <= data_store_tag_i;
      data_store_except_code_o <= store_code;
    end
  end
  assign data_store_except_raised_o = data_store_except_code_o != E_UNKNOWN;
endmodule
