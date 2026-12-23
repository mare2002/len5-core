// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// One slot per AXI channel. A simultaneous read retires before the write.
// In LOAD, wait for read retirement before START. In RUN the R and B
// channels advance independently, even when the other response is stalled.
module runner_axi (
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

  input  logic        owner_i,
  output logic        owner_o,
  output logic        read_o,
  output logic        write_o,
  output logic [31:0] addr_o,
  output logic [31:0] wdata_o,
  output logic [ 3:0] strb_o,
  input  logic        error_i,
  input  logic [31:0] rdata_i
);
  logic aw_q, w_q, ar_q;
  logic aw_owner_q, w_owner_q, ar_owner_q;
  logic [21:0] awaddr_q, araddr_q;
  logic can_write, reading_q;
  logic unused_prot;

  assign unused_prot = &{1'b0, s_axi_awprot, s_axi_arprot};
  assign can_write = !s_axi_bvalid && !ar_q && !reading_q &&
                     (!s_axi_rvalid || !owner_i || (aw_q && !aw_owner_q) || (w_q && !w_owner_q));
  assign s_axi_awready = rst_ni && can_write && !aw_q;
  assign s_axi_wready  = rst_ni && can_write && !w_q;
  assign s_axi_arready = rst_ni && !ar_q && !reading_q && !s_axi_rvalid &&
                          !(aw_q && w_q) && (!owner_i || (!s_axi_bvalid && !aw_q && !w_q));

  assign read_o  = ar_q;
  assign write_o = can_write && aw_q && w_q;
  assign addr_o  = {10'b0, ar_q ? araddr_q : awaddr_q};
  // Remember the access rights at acceptance, including split writes at exit.
  assign owner_o = owner_i && (ar_q ? ar_owner_q : aw_owner_q && w_owner_q);

  always_ff @(posedge clk_i) begin : capture
    if (s_axi_awready && s_axi_awvalid) begin
      awaddr_q   <= s_axi_awaddr;
      aw_owner_q <= owner_i;
    end
    if (s_axi_wready && s_axi_wvalid) begin
      wdata_o   <= s_axi_wdata;
      strb_o    <= s_axi_wstrb;
      w_owner_q <= owner_i;
    end
    if (s_axi_arready && s_axi_arvalid) begin
      araddr_q   <= s_axi_araddr;
      ar_owner_q <= owner_i;
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : transfers
    if (!rst_ni) begin
      aw_q         <= 1'b0;
      w_q          <= 1'b0;
      ar_q         <= 1'b0;
      reading_q    <= 1'b0;
      s_axi_bvalid <= 1'b0;
      s_axi_rvalid <= 1'b0;
      s_axi_bresp  <= '0;
      s_axi_rresp  <= '0;
      s_axi_rdata  <= '0;
    end else begin
      if (s_axi_awready) aw_q <= s_axi_awvalid;
      if (s_axi_wready) w_q <= s_axi_wvalid;
      if (write_o) begin
        aw_q         <= 1'b0;
        w_q          <= 1'b0;
        s_axi_bvalid <= 1'b1;
        s_axi_bresp  <= {error_i, 1'b0};
      end else if (s_axi_bready) s_axi_bvalid <= 1'b0;

      ar_q <= s_axi_arready && s_axi_arvalid;
      reading_q <= read_o;
      if (read_o) s_axi_rresp <= {error_i, 1'b0};
      if (reading_q) begin
        s_axi_rvalid <= 1'b1;
        s_axi_rdata  <= s_axi_rresp[1] ? '0 : rdata_i;
      end else if (s_axi_rready) s_axi_rvalid <= 1'b0;
    end
  end
endmodule
