module predictor_test #(
  parameter int unsigned Depth=256, Columns=8, ColumnBits=14,
  localparam int unsigned AddrBits = Depth > 1 ? $clog2(Depth) : 1
) (
  input logic clk_i, output logic done_o
);
  typedef logic [Columns-1:0][ColumnBits-1:0] row_t;
  logic read_en_i, write_en_i;
  logic [AddrBits-1:0] read_addr_i, write_addr_i;
  logic [Columns-1:0] write_mask_i;
  row_t read_data_o, write_data_i;
  row_t expected, reference[Depth];
  sram_1r1w #(.Depth(Depth), .Columns(Columns), .ColumnBits(ColumnBits)) dut(.*);

  initial begin
    done_o = 0;
    for (int i=0; i<Depth+10000; i++) begin
      @(negedge clk_i);
      read_en_i = i>=Depth && (i==Depth || i%4!=1);
      write_en_i = i<=Depth || i%5!=2;
      read_addr_i = AddrBits'($urandom % Depth);
      write_addr_i = i<Depth ? AddrBits'(i) : (i%2==0 ? read_addr_i : AddrBits'($urandom % Depth));
      write_mask_i = i<=Depth ? '1 : Columns'($urandom);
      write_data_i = row_t'({$urandom,$urandom,$urandom,$urandom});
      if (read_en_i) expected = reference[read_addr_i];
      for (int c=0; c<Columns; c++)
        if (write_en_i && write_mask_i[c]) reference[write_addr_i][c] = write_data_i[c];
      @(posedge clk_i);
      #1;
      if (i>=Depth && read_data_o!==expected) $fatal(1,"Incorrect predictor SRAM value at step %0d",i);
    end
    $display("PASS depth=%0d columns=%0d bits=%0d",Depth,Columns,ColumnBits);
    done_o = 1;
  end
endmodule

module predictor_tb;
  bit clk;
  logic [4:0] done;
  always #5 clk = ~clk;
  predictor_test #(256,8,14) p(clk,done[0]);
  predictor_test #(64,1,68) e(clk,done[1]);
  predictor_test #(256,8,2) g(clk,done[2]);
  predictor_test #(16,27,1) t(clk,done[3]);
  predictor_test #(1,1,1) s(clk,done[4]);
  initial begin
    wait (&done);
    $finish;
  end
endmodule
