// tb_basys3.sv — Tiqora-Serial on the simulated Basys 3, driven the way a
// PC drives the real board: bytes over the USB serial pins at 115,200 baud
// (434 clocks per bit at 50 MHz), buttons, and the LEDs watched. Nothing
// inside the design is probed, so `make netlist` runs it on the netlist too.
// It ends with the wave meter: a square wave on SW0 measured over the link,
// exact to the clock.
`default_nettype none
`timescale 1ns/1ps
module tb_basys3;
    localparam int DIV = 434;
    reg clk = 0, btnC = 0, btnL = 0, btnR = 0, btnU = 0, btnD = 0, RsRx = 1;
    reg [15:0] sw = 16'h0000;
    wire [15:0] led; wire [6:0] seg; wire dp; wire [3:0] an; wire RsTx;
    always #5 clk = ~clk;
    // Pins only, so the same bench runs on the RTL and on the synthesized
    // netlist (make netlist): a 50 MHz reference for the bench's own UART
    // timing, and reset released seen on LED 8 (rst_n).
    reg c50 = 1'b0;
    always @(posedge clk) c50 <= ~c50;
    basys3_top dut (.clk(clk), .btnC(btnC), .btnL(btnL), .btnR(btnR), .btnU(btnU), .btnD(btnD),
                    .sw(sw), .led(led), .seg(seg), .dp(dp), .an(an), .RsRx(RsRx), .RsTx(RsTx));

    integer errors = 0, checks = 0;
    task chk(input cond, input [8*120:1] msg);
        begin checks = checks + 1;
              if (cond) $display("  ok    %0s", msg); else begin errors = errors + 1; $display("  FAIL  %0s", msg); end end
    endtask

    reg [7:0] rx_buf [0:255]; integer rx_n = 0;
    always begin : pc_receiver
        integer i; reg [7:0] b;
        @(posedge c50);
        if (led[8] && RsTx === 1'b0) begin
            repeat (DIV / 2) @(posedge c50);
            for (i = 0; i < 8; i = i + 1) begin repeat (DIV) @(posedge c50); b[i] = RsTx; end
            repeat (DIV) @(posedge c50);
            rx_buf[rx_n % 256] = b; rx_n = rx_n + 1;
        end
    end
    task send(input [7:0] b);
        integer i;
        begin RsRx = 0; repeat (DIV) @(posedge c50);
              for (i = 0; i < 8; i = i + 1) begin RsRx = b[i]; repeat (DIV) @(posedge c50); end
              RsRx = 1; repeat (DIV) @(posedge c50); end
    endtask
    task await(input integer n);                 // wait until n more reply bytes have arrived
        integer start, t; begin start = rx_n; t = 0;
              while (rx_n < start + n && t < 40 * DIV) begin repeat (100) @(posedge c50); t = t + 100; end end
    endtask
    function [31:0] last32; input integer dummy;
        last32 = {rx_buf[(rx_n - 1) % 256], rx_buf[(rx_n - 2) % 256], rx_buf[(rx_n - 3) % 256], rx_buf[(rx_n - 4) % 256]};
    endfunction
    task read_reg(input [7:0] aa, output [31:0] v);
        begin send(8'h02); send(aa); await(4); v = last32(0); end
    endtask
    task write_reg(input [7:0] aa, input [31:0] d, output ok);
        begin send(8'h01); send(aa); send(d[7:0]); send(d[15:8]); send(d[23:16]); send(d[31:24]);
              await(1); ok = (rx_buf[(rx_n - 1) % 256] == 8'h06); end
    endtask

    reg [31:0] t1, t2, st, ev; reg ok; reg saw_trig;
    // the wave meter's square wave on SW0 (CAP0), counted in 50 MHz clocks
    localparam int W_HIGH = 40000, W_LOW = 80000, W_PERIODS = 3;
    reg wave_on = 1'b0; integer w_cnt = 0;
    always @(posedge c50) if (wave_on) begin
        w_cnt = w_cnt + 1;
        if (w_cnt == W_LOW) sw[0] = 1'b1;
        else if (w_cnt == W_LOW + W_HIGH) begin sw[0] = 1'b0; w_cnt = 0; end
    end
    always @(posedge c50) if (led[0] === 1'b1) saw_trig = 1'b1;
    initial begin
        saw_trig = 1'b0;
        $display("\n=== Tiqora-Serial on the Basys 3 (simulated board, 115200 baud) ===");
        while (led[8] !== 1'b1) @(posedge c50);
        repeat (100) @(posedge c50);
        send(8'h03); await(2);
        chk(rx_buf[0] == 8'h5A && rx_buf[1] == 8'h01, "ping over the USB serial pins answers 5A 01");
        read_reg(8'd0, t1); read_reg(8'd0, t2);
        chk(t2 > t1, "the timebase advances between two reads");
        $display("        TIME read twice: %0d, then %0d (%0d ticks apart)", t1, t2, t2 - t1);
        write_reg(8'd3, 32'h0000_0008, ok);
        chk(ok, "CFG write (capture channel 3, rising edge) acknowledged with 06");
        saw_trig = 1'b0;
        btnL = 1; repeat (2000) @(posedge c50); btnL = 0;
        read_reg(8'd2, st);
        chk((st & 32'hF) >= 1, "pressing BTNL queued an event");
        read_reg(8'd1, ev);
        chk(ev[30:28] == 3'd3 && ev[27] == 1'b1, "the event is channel 3 (BTNL), rising edge");
        $display("        event word %08h: channel %0d, %s, timestamp %0d", ev, ev[30:28], ev[27] ? "rising" : "falling", ev[26:0]);
        chk(ev[26:0] > t2[26:0], "and is timestamped after the earlier TIME reads");
        write_reg(8'd10, 32'h0000_0001, ok);
        repeat (2000) @(posedge c50);
        chk(ok && saw_trig, "PULSE fires trigger 0, seen on LED 0");
        // Wave meter, the way tpctl's measure_wave runs it over this link:
        // capture off, drain, capture both edges of CAP0 only, then read
        // 2 * periods + 2 edges and reduce them as wave_from_events does.
        begin : wave
            reg [31:0] e [0:15]; integer ne, t, n_per, p, p_min, p_max, p_sum, h_sum, r_last, f_last;
            reg have_r, alt, dir, dir_ok;
            write_reg(8'd3, 32'h0, ok);
            read_reg(8'd2, st); t = 0;
            while (!st[4] && t < 8) begin read_reg(8'd1, ev); read_reg(8'd2, st); t = t + 1; end
            write_reg(8'd3, 32'h0001_0001, ok);
            chk(ok && st[4], "capture off and the queue drained, then CAP0 armed for both edges");
            wave_on = 1'b1; ne = 0; t = 0;
            while (ne < 2 * W_PERIODS + 2 && t < 400) begin
                read_reg(8'd2, st); t = t + 1;
                if (!st[4]) begin read_reg(8'd1, ev); e[ne] = ev; ne = ne + 1; end
            end
            wave_on = 1'b0;
            chk(ne == 2 * W_PERIODS + 2 && !st[6], "eight edges read over serial, and the queue never overflowed");
            n_per = 0; p_sum = 0; h_sum = 0; p_min = 32'h7FFF_FFFF; p_max = 0; have_r = 1'b0; alt = 1'b1; dir_ok = 1'b0;
            for (int i = 0; i < ne; i++) if (n_per < W_PERIODS && !e[i][31] && e[i][30:28] == 3'd0) begin
                if (dir_ok && e[i][27] == dir) alt = 1'b0;
                dir = e[i][27]; dir_ok = 1'b1;
                if (!e[i][27]) f_last = e[i][26:0];
                else begin
                    if (have_r) begin
                        p = (e[i][26:0] - r_last) & 32'h07FF_FFFF;
                        p_sum = p_sum + p; h_sum = h_sum + ((f_last - r_last) & 32'h07FF_FFFF);
                        if (p < p_min) p_min = p; if (p > p_max) p_max = p;
                        n_per = n_per + 1;
                    end
                    r_last = e[i][26:0]; have_r = 1'b1;
                end
            end
            $display("        wave: %0d periods, %0d to %0d ticks each, high %0d of %0d ticks", n_per, p_min, p_max, h_sum, p_sum);
            chk(alt && n_per == W_PERIODS, "the edges alternate rising and falling: three full periods");
            chk(p_min == W_HIGH + W_LOW && p_max == W_HIGH + W_LOW, "every period is exactly the 120,000 clocks the bench drove");
            chk(h_sum == W_PERIODS * W_HIGH, "and the high time exactly 40,000 clocks a period (33.3% duty)");
        end
        $display("\n%0d checks, %0d failures", checks, errors);
        if (errors == 0) $display("BASYS 3 SIMULATION PASSED\n"); else $display("BASYS 3 SIMULATION FAILED\n");
        if (errors != 0) $fatal(1, "Basys 3 simulation failed");   // nonzero exit for make and CI
        $finish;
    end
endmodule
