`timescale 1ns/1ps
// Plays a video stream and register writes into the Verilog that Vitis HLS generated and compares
// every output pixel with expected.bin. All files come from run_rtl_check.py, which computes the
// expected pictures with the Python model.
module tb_rtl;
  localparam int COLUMNS = 1280;
  logic clk = 0, rst_n = 0;
  always #3.5 clk = ~clk;                                             // 142.86 MHz

  logic [31:0] src_d = 0, dst_d, w_d = 0, r_d;
  logic src_v = 0, src_r, src_u = 0, src_l = 0, dst_v, dst_r = 1, dst_u, dst_l;
  logic aw_v = 0, aw_r, w_v = 0, w_r, ar_v = 0, ar_r, r_v, r_r = 0, b_v, b_r = 0;
  logic [13:0] aw_a = 0, ar_a = 0;

  flow_overlay dut (.ap_clk(clk), .ap_rst_n(rst_n),
    .src_TDATA(src_d), .src_TVALID(src_v), .src_TREADY(src_r), .src_TKEEP(4'hF), .src_TSTRB(4'hF),
    .src_TUSER(src_u), .src_TLAST(src_l), .src_TID(1'b0), .src_TDEST(1'b0),
    .dst_TDATA(dst_d), .dst_TVALID(dst_v), .dst_TREADY(dst_r), .dst_TKEEP(), .dst_TSTRB(),
    .dst_TUSER(dst_u), .dst_TLAST(dst_l), .dst_TID(), .dst_TDEST(),
    .s_axi_control_AWVALID(aw_v), .s_axi_control_AWREADY(aw_r), .s_axi_control_AWADDR(aw_a),
    .s_axi_control_WVALID(w_v), .s_axi_control_WREADY(w_r), .s_axi_control_WDATA(w_d), .s_axi_control_WSTRB(4'hF),
    .s_axi_control_ARVALID(ar_v), .s_axi_control_ARREADY(ar_r), .s_axi_control_ARADDR(ar_a),
    .s_axi_control_RVALID(r_v), .s_axi_control_RREADY(r_r), .s_axi_control_RDATA(r_d), .s_axi_control_RRESP(),
    .s_axi_control_BVALID(b_v), .s_axi_control_BREADY(b_r), .s_axi_control_BRESP());

  task axi_write(input [13:0] a, input [31:0] d);
    @(posedge clk); aw_a <= a; aw_v <= 1;
    @(posedge clk); while (!aw_r) @(posedge clk);
    aw_v <= 0; w_d <= d; w_v <= 1;
    @(posedge clk); while (!w_r) @(posedge clk);
    w_v <= 0; b_r <= 1;
    @(posedge clk); while (!b_v) @(posedge clk);
    b_r <= 0;
  endtask
  task axi_read(input [13:0] a, output [31:0] d);
    @(posedge clk); ar_a <= a; ar_v <= 1;
    @(posedge clk); while (!ar_r) @(posedge clk);
    ar_v <= 0; r_r <= 1;
    @(posedge clk); while (!r_v) @(posedge clk);
    d = r_d; r_r <= 0;
  endtask

  // ---- random gaps between pixels and random back-pressure, if plusarg stalls=1
  integer stalls = 0;
  reg [31:0] rnd = 32'h1ACE_B00C;
  always @(posedge clk) rnd <= {rnd[30:0], rnd[31] ^ rnd[21] ^ rnd[1] ^ rnd[0]};
  always @(posedge clk) dst_r <= stalls ? (rnd[17:16] != 0) : 1'b1;

  // ---- video source: lines.txt holds the number of lines of every frame
  integer lines_f, video_f, expect_f, writes_f, n, lines_left = 0, column = 0, gap = 0, sent = 0;
  reg go = 0, first = 0, more = 1;  reg [31:0] word;
  always @(posedge clk) begin
    if (!rst_n || !go) src_v <= 0;
    else begin
      if (src_v && src_r) sent <= sent + 1;
      if (!src_v || src_r) begin
        if (lines_left == 0 && more) begin
          n = $fscanf(lines_f, "%d", lines_left); first = 1; column = 0;
          if (n != 1) begin more = 0; lines_left = 0; end
        end
        if (gap == 0 && more) begin
          n = $fread(word, video_f);
          src_v <= 1; src_d <= word; src_u <= first; src_l <= (column == COLUMNS - 1);
          first = 0; column = column + 1;
          if (column == COLUMNS) begin column = 0; lines_left = lines_left - 1; end
          gap = stalls && rnd[4] ? rnd[9:8] : 0;
        end else begin src_v <= 0; if (gap > 0) gap = gap - 1; end
      end
    end
  end

  // ---- video sink
  integer m, got = 0, bad = 0, cycle = 0, latency_min = 1 << 30, latency_max = 0, entered = 0;
  reg [31:0] want;  reg [1:0] flags [0:63];  integer entry_cycle [0:63];
  always @(posedge clk) begin
    cycle <= cycle + 1;
    if (rst_n && dst_v && dst_r) begin
      m = $fread(want, expect_f);
      if (m != 4 || dst_d !== want || {dst_u, dst_l} !== flags[got % 64] || got >= entered) bad = bad + 1;
      if (cycle - entry_cycle[got % 64] < latency_min) latency_min = cycle - entry_cycle[got % 64];
      if (cycle - entry_cycle[got % 64] > latency_max) latency_max = cycle - entry_cycle[got % 64];
      got = got + 1;
    end
    if (rst_n && src_v && src_r) begin flags[entered % 64] = {src_u, src_l}; entry_cycle[entered % 64] = cycle; entered = entered + 1; end
  end

  // ---- register writes: "pixel address data" per line, done once `pixel` pixels have been sent
  integer at_pixel, k, total;  reg [31:0] address, data, value;
  initial begin
    k = $value$plusargs("stalls=%d", stalls); k = $value$plusargs("total=%d", total);
    lines_f = $fopen("lines.txt", "r"); video_f = $fopen("video.bin", "rb");
    expect_f = $fopen("expected.bin", "rb"); writes_f = $fopen("writes.txt", "r");
    repeat (20) @(posedge clk); rst_n <= 1; repeat (5) @(posedge clk);
    k = $fscanf(writes_f, "%d %h %h", at_pixel, address, data);
    while (k == 3) begin
      if (at_pixel > 0) go = 1;
      wait (sent >= at_pixel);
      axi_write(address[13:0], data);
      k = $fscanf(writes_f, "%d %h %h", at_pixel, address, data);
    end
    go = 1;
    wait (got >= total); repeat (20) @(posedge clk);
    axi_read(14'h18, value);
    $display("RESULT pixels %0d wrong %0d latency %0d..%0d status %08x", got, bad, latency_min, latency_max, value);
    $finish;
  end
endmodule
