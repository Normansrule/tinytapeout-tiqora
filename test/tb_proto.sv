// tb_proto.sv — the host port's framing and command handling, at the pins.
//
// tb_uart.sv shows the protocol works when the host behaves. This bench
// checks what happens when the line or the host does not:
//
//   framing   a byte with a low stop bit is dropped; a glitch shorter than
//             half a bit is not a start bit
//   commands  every byte other than 0x01, 0x02, 0x03 gets exactly one NAK,
//             and the port is ready for the next command afterwards
//   commit    a write reaches the registers in one clock, with all 32 bits,
//             only after its sixth byte; a partial frame commits nothing
//   address   only the low four bits of the address byte are decoded;
//             unmapped offsets read as zero and a write to one touches nothing
//   late      bytes that arrive while the chip is still replying are ignored
//   loss      a third edge into the 2-deep queue is dropped and raises the
//             sticky overflow flag; the two queued events read back in order
//   timeout   a frame cut short is dropped once 2^TOW bit times (TO_CLK =
//             DIV << TOW clocks) in a row pass with no byte, so the next
//             command is parsed as a command and nothing half received is
//             written; a byte TO_CLK clocks after the one before (TO_CLK - 1
//             silent clocks) still continues the frame and one clock later
//             it does not, whatever the byte before it arrived at; a slow
//             host whose gaps stay under the timeout still gets through
//   reconnect bytes sent before the timeout still count as the rest of the
//             cut frame, but it never commits; after the timeout the next
//             ping answers; reset also recovers the port, with the queue and
//             overflow flag cleared
//   no LATE  STAT bit 7 stays 0 after a late deadline: the flag Tiqora has
//             is left out of this tile, which did not route with it
//   burst     an edge that arrives while a multi-pin burst is still being
//             queued replaces the waiting event, and overflow says so
//   deadlines a deadline already past when its write commits fires on the
//             next clock; the signed compare's window is 2^31 ticks, checked
//             5,000 ticks inside and outside it
//   coherence a read reply is one sample: TIME's four bytes are the tick the
//             port read, and an edge captured mid-reply waits for the next read
//
// Every check is printed with its result, and the run ends with a count.
// Run with:  make proto
`default_nettype none
`timescale 1ns/1ps

module tb_proto;

    localparam int DIV     = 16;
    localparam int DIVW    = 6;
    localparam int CLK_NS  = 20;
    localparam int BIT_NS  = DIV * CLK_NS;
    localparam int TOW     = 6;                // frame timeout: 2^6 bit times = 1024 clocks, 6.4 byte times here
    localparam int TO_CLK  = DIV << TOW;
    localparam int TO_NS   = TO_CLK * CLK_NS;

    reg        clk = 1'b0, rst = 1'b1;
    reg        rx  = 1'b1;
    reg  [7:0] cap = 8'h00;

    wire [2:0] trig;
    wire       evt_pending, evt_pulse, ovf, heartbeat;
    wire       tx, uart_active;
    wire [2:0] ev_chan;
    wire       ev_edge;
    wire [1:0] ev_count;

    integer errors = 0, checks = 0;

    task chk(input cond, input string name);
        begin
            checks = checks + 1;
            if (!cond) begin
                errors = errors + 1;
                $display("  FAIL  %0s", name);
            end else
                $display("  ok    %0s", name);
        end
    endtask

    always #(CLK_NS/2) clk = ~clk;

    tp_sync_soc #(
        .NCH(8), .NCMP(3), .DEPTH(2), .PTRW(1),
        .FRACW(24), .FILTW(0), .DIV(DIV), .DIVW(DIVW), .TOW(TOW)
    ) dut (
        .clk(clk), .rst(rst),
        .cap_pin(cap), .trig_pin(trig),
        .evt_pending(evt_pending), .evt_pulse(evt_pulse), .ovf_pin(ovf),
        .heartbeat(heartbeat),
        .uart_rx(rx), .uart_tx(tx), .uart_active(uart_active),
        .ev_chan(ev_chan), .ev_edge(ev_edge), .ev_count(ev_count)
    );

`include "sync_tap_serial.svh"


    // ---- host side: one 8N1 byte; `stop` = 0 sends a framing error ----
    task send_raw(input [7:0] b, input stop);
        integer i;
        begin
            rx = 1'b0;
            #(BIT_NS);
            for (i = 0; i < 8; i = i + 1) begin
                rx = b[i];
                #(BIT_NS);
            end
            rx = stop;
            #(BIT_NS);
            rx = 1'b1;
            #(BIT_NS/2);
        end
    endtask

    task send_byte(input [7:0] b);
        send_raw(b, 1'b1);
    endtask

    // ---- host side: an always-listening receiver (see tb_uart.sv) ----
    reg [7:0] rxq [0:1023];
    integer   rxq_wr = 0, rxq_rd = 0;

    initial begin : rx_monitor
        reg [7:0] b;
        integer   k;
        forever begin
            wait (tx === 1'b0);
            #(BIT_NS/2);
            if (tx === 1'b0) begin
                for (k = 0; k < 8; k = k + 1) begin
                    #(BIT_NS);
                    b[k] = tx;
                end
                #(BIT_NS);
                if (tx === 1'b1) begin
                    rxq[rxq_wr % 1024] = b;
                    rxq_wr = rxq_wr + 1;
                end
            end
        end
    end

    // Wait until the chip has nothing left to send and its TX line has been
    // quiet for `bits` bit times, then return how many reply bytes arrived.
    // (Not `uart_active`: that stays high while a frame is half received.)
    task settle(input integer bits, output integer n);
        integer quiet, guard;
        begin
            quiet = 0; guard = 0;
            while (quiet < bits && guard < 2000) begin
                #(BIT_NS);
                guard = guard + 1;
                if (dut.u_host.tx_busy || dut.u_host.state == 3'd3 || dut.u_host.state == 3'd4 ||
                    tx !== 1'b1) quiet = 0;
                else quiet = quiet + 1;
            end
            if (guard >= 2000) $display("  FAIL  the chip never went quiet");
            n = rxq_wr - rxq_rd;
        end
    endtask

    function automatic [7:0] pop_rx();
        pop_rx = rxq[rxq_rd % 1024];
        rxq_rd = rxq_rd + 1;
    endfunction

    task drop_rx();
        rxq_rd = rxq_wr;
    endtask

    // ---- the register port, watched from inside ----
    integer     req_count = 0;
    reg  [3:0]  last_addr;
    reg         last_we;
    reg  [31:0] last_wdata;
    integer     strobes = 0;     // any write strobe or pop inside the sync unit

    always @(posedge clk) if (!rst) begin
        if (dut.u_host.reg_req) begin
            req_count  = req_count + 1;
            last_addr  = dut.u_host.reg_addr;
            last_we    = dut.u_host.reg_we;
            last_wdata = dut.u_host.reg_wdata;
        end
        if (dut.u_sync.arm_we || dut.u_sync.pulse_we || dut.u_sync.pw_we ||
            dut.u_sync.cfg_we || dut.u_sync.adj_we  || dut.u_sync.rate_we ||
            dut.u_sync.fifo_pop)
            strobes = strobes + 1;
    end

    // ---- clocks and timebase values of deadline and read events ----
    integer     clk_n = 0, arm_clk = 0;
    integer     rise_clk [0:2], fall_clk [0:2];
    reg  [31:0] arm_now = 0, rise_now = 0, rd_now = 0;
    reg  [2:0]  trig_q = 3'b000;
    initial begin rise_clk[0] = 0; fall_clk[0] = 0; end

    always @(posedge clk) begin
        clk_n = clk_n + 1;
        if (dut.u_sync.arm_we && dut.u_sync.arm_sel == 2'd0) begin
            arm_clk = clk_n; arm_now = dut.u_sync.now;
        end
        if (dut.u_host.reg_req && !dut.u_host.reg_we && dut.u_host.reg_addr == 4'h0)
            rd_now = dut.u_sync.now;
    end
    always @(negedge clk) begin
        if (trig[0] && !trig_q[0]) begin rise_clk[0] = clk_n; rise_now = dut.u_sync.now; end
        if (!trig[0] && trig_q[0]) fall_clk[0] = clk_n;
        trig_q = trig;
    end

    // ---- clock-exact byte spacing, for the timeout boundary ----
    // Every bit edge of send_byte lands on a falling clock edge when the
    // byte starts on one (BIT_NS is a whole number of clocks), so the
    // receiver's latency from start bit to rx_valid is a constant, measured
    // here on the first byte. send_gap then starts a byte so that its
    // rx_valid comes exactly `gap` clocks after the previous byte's, and the
    // check reads the spacing back from the port rather than trusting it.
    integer cyc = 0, rxv_cyc = -1, rxv_prev = -1, rx_lat = -1;
    always @(posedge clk) begin
        cyc = cyc + 1;
        if (dut.u_host.rx_valid) begin rxv_prev = rxv_cyc; rxv_cyc = cyc; end
    end

    task send_at_neg(input [7:0] b);
        integer s0, r0;
        begin
            @(negedge clk);
            s0 = cyc; r0 = rxv_cyc;
            send_byte(b);
            while (rxv_cyc == r0) @(negedge clk);
            if (rx_lat < 0) rx_lat = rxv_cyc - s0;
        end
    endtask

    task send_gap(input [7:0] b, input integer gap);
        integer r0;
        begin
            r0 = rxv_cyc;
            while (cyc < r0 + gap - rx_lat) @(negedge clk);
            send_byte(b);
            while (rxv_cyc == r0) @(negedge clk);
        end
    endtask

    task do_ping(output logic good);
        integer n;
        reg [7:0] a, b;
        begin
            send_byte(8'h03);
            settle(4, n);
            good = 1'b0;
            if (n == 2) begin
                a = pop_rx(); b = pop_rx();
                good = (a === 8'h5A) && (b === 8'h01);
            end else drop_rx();
        end
    endtask

    task do_read(input [7:0] abyte, output [31:0] d, output logic good);
        integer n;
        begin
            send_byte(8'h02);
            send_byte(abyte);
            settle(4, n);
            good = (n == 4);
            d = 32'hxxxx_xxxx;
            if (good) begin
                d[7:0] = pop_rx(); d[15:8] = pop_rx(); d[23:16] = pop_rx(); d[31:24] = pop_rx();
            end else drop_rx();
        end
    endtask

    task do_write(input [7:0] abyte, input [31:0] d, output logic good);
        integer n;
        begin
            send_byte(8'h01);
            send_byte(abyte);
            send_byte(d[7:0]); send_byte(d[15:8]); send_byte(d[23:16]); send_byte(d[31:24]);
            settle(4, n);
            good = (n == 1) && (rxq[rxq_rd % 1024] === 8'h06);
            drop_rx();
        end
    endtask

    logic       ok, ok2;
    integer     seed = 1;      // +SEED=n to change; printed at the start
    integer     n, i, nak_bad, req0, str0, bad;
    reg  [31:0] v, d;
    reg  [7:0]  b;

    initial begin
        $dumpfile("tb_proto.vcd");
        $dumpvars(0, tb_proto);
        $display("\n=== Tiqora-Serial host port: framing and bad input ===");
        if ($value$plusargs("SEED=%d", seed)) ;
        $display("  random seed %0d", seed);
        repeat (8) @(posedge clk);
        rst = 1'b0;
        #(BIT_NS * 2);

        do_ping(ok);
        chk(ok, "a ping after reset answers 5A 01");

        // -------------------------------------------------------------
        $display("\n[framing]");
        send_raw(8'h03, 1'b0);                     // ping with a low stop bit
        settle(30, n);
        chk(n == 0 && dut.u_host.state == 3'd0, "a byte with a low stop bit is dropped, no reply");
        do_ping(ok);
        chk(ok, "and the next good ping answers normally");

        rx = 1'b0; #(BIT_NS * 4 / 10); rx = 1'b1;  // a 0.4-bit glitch
        settle(30, n);
        chk(n == 0 && dut.u_host.state == 3'd0, "a glitch shorter than half a bit is not a start bit");

        // -------------------------------------------------------------
        $display("\n[unknown commands]");
        nak_bad = 0;
        req0 = req_count;
        for (i = 0; i < 256; i = i + 1) begin
            if (i < 1 || i > 3) begin
                send_byte(i[7:0]);
                settle(3, n);
                if (n != 1 || rxq[rxq_rd % 1024] !== 8'h15) nak_bad = nak_bad + 1;
                drop_rx();
            end
        end
        chk(nak_bad == 0, "all 253 other command bytes get exactly one NAK (0x15) each");
        chk(req_count == req0, "and none of them reaches the registers");
        do_ping(ok);
        chk(ok, "the port takes a ping straight after the sweep");

        // -------------------------------------------------------------
        $display("\n[commit]");
        req0 = req_count;
        send_byte(8'h01); send_byte(8'h07); send_byte(8'hAA); send_byte(8'hBB);
        settle(30, n);
        chk(req_count == req0, "a write that stops after 2 of 4 data bytes commits nothing");
        chk(n == 0, "and sends no reply");
        send_byte(8'hCC); send_byte(8'hDD);
        settle(4, n);
        chk(n == 1 && rxq[rxq_rd % 1024] === 8'h06, "the two missing bytes complete it: ACK");
        drop_rx();
        chk(req_count == req0 + 1 && last_we && last_addr == 4'h7 && last_wdata == 32'hDDCC_BBAA,
            "one register access, one clock, all 32 bits (PW = 0xDDCCBBAA)");

        req0 = req_count;
        bad = 0;
        for (i = 0; i < 8; i = i + 1) begin
            d = $random(seed);
            do_write(8'h07, d, ok);
            if (!ok || last_wdata !== d) bad = bad + 1;
        end
        chk(bad == 0 && req_count == req0 + 8, "8 random writes: 8 accesses, each with the exact word sent");
        do_write(8'h07, 32'd64, ok);               // put the pulse width back

        // -------------------------------------------------------------
        $display("\n[address]");
        bad = 0;
        for (i = 3; i < 16; i = i + 1) begin
            do_read(i[7:0], v, ok);
            if (!ok || v !== 32'd0) bad = bad + 1;
        end
        chk(bad == 0, "reads of offsets 3..15 (write-only or unmapped) return 0");

        str0 = strobes;
        bad = 0;
        for (i = 6; i < 16; i = i + 1) begin
            if (i == 6 || i > 10) begin
                do_write(i[7:0], 32'hFFFF_FFFF, ok);
                if (!ok) bad = bad + 1;
            end
        end
        chk(bad == 0, "writes to unmapped offsets 6, 11..15 are acknowledged");
        chk(strobes == str0, "and none of them touches a register inside the sync unit");

        do_read(8'h20, v, ok);                     // 0x20: low nibble 0, SR_TIME
        chk(ok && v !== 32'd0 && last_addr == 4'h0,
            "only the low four address bits are decoded: 0x20 reads the timebase");

        // -------------------------------------------------------------
        $display("\n[late commands]");
        send_byte(8'h02); send_byte(8'h00);         // read TIME: a 4-byte reply
        // Send a ping while that reply is still on the wire.
        #(BIT_NS * 12);
        req0 = req_count;
        send_byte(8'h03);
        settle(4, n);
        chk(n == 4, "a ping sent during a 4-byte reply is ignored: 4 bytes come back, not 6");
        drop_rx();
        do_ping(ok);
        chk(ok, "the port is ready for the next command afterwards");

        // -------------------------------------------------------------
        $display("\n[queue loss]");
        do_write(8'h03, 32'h0000_0007, ok);        // CFG: CAP0..2, rising edges
        @(negedge clk) cap[0] = 1'b1;
        repeat (50) @(negedge clk);
        cap[1] = 1'b1;
        repeat (50) @(negedge clk);
        cap[2] = 1'b1;
        repeat (50) @(negedge clk);
        chk(ok && ovf === 1'b1 && ev_count == 2'd2,
            "three edges into the 2-deep queue: two queued, overflow pin high");
        do_read(8'h02, v, ok);
        chk(ok && v[1:0] == 2'd2 && v[5] && v[6], "STAT agrees: count 2, full, overflow");
        do_read(8'h01, v, ok);
        do_read(8'h01, d, ok2);
        chk(ok && ok2 && v[31:27] == 5'b0_000_1 && d[31:27] == 5'b0_001_1 &&
            d[26:0] - v[26:0] == 27'd50,
            "the two oldest read back in order: CAP0 then CAP1, rising, 50 ticks apart");
        do_read(8'h01, v, ok);
        chk(ok && v === 32'd0, "a third read returns 0: the CAP2 edge was dropped, not delayed");
        do_read(8'h02, v, ok);
        chk(ok && v[4] && v[6] && ovf === 1'b1,
            "the queue is empty and overflow stays set until reset");

        // -------------------------------------------------------------
        $display("\n[timeout]");
        req0 = req_count;
        send_byte(8'h01); send_byte(8'h07); send_byte(8'hAA);   // a write cut after 3 bytes
        #(2 * TO_NS);                                          // the host goes quiet
        chk(dut.u_host.state == 3'd0 && req_count == req0,
            "a write cut after 3 bytes is dropped after the timeout: port back at a command, nothing written");
        do_write(8'h07, 32'h1234_5678, ok);
        chk(ok && req_count == req0 + 1 && last_addr == 4'h7 && last_we && last_wdata == 32'h1234_5678,
            "cut frame then a good write: ACKed, and it lands whole, once (PW = 0x12345678)");
        req0 = req_count;
        send_byte(8'h01);                                      // a write cut after its command byte
        #(2 * TO_NS);
        do_ping(ok);
        chk(ok && req_count == req0, "a write cut after its command byte is dropped: the next ping answers 5A 01");
        send_byte(8'h02);                                      // a read cut after its command byte
        #(2 * TO_NS);
        do_read(8'h02, v, ok);
        chk(ok && req_count == req0 + 1 && !last_we && last_addr == 4'h2 && v[4],
            "a read cut after its command byte is dropped: the next read returns STAT, one access");
        req0 = req_count;
        send_byte(8'h01); #(TO_NS * 3 / 4); send_byte(8'h07);  // a slow host: every gap 3/4 of the timeout
        for (i = 0; i < 4; i = i + 1) begin
            #(TO_NS * 3 / 4);
            send_byte(8'h11 * (i + 1));
        end
        settle(4, n);
        ok = (n == 1) && (rxq[rxq_rd % 1024] === 8'h06); drop_rx();
        chk(ok && req_count == req0 + 1 && last_wdata == 32'h4433_2211,
            "a slow host with every gap 3/4 of the timeout still gets its write through");

        // the boundary, to the clock: rx_valid to rx_valid
        req0 = req_count;
        send_at_neg(8'h01);
        send_gap(8'h07, TO_CLK);
        bad = (rxv_cyc - rxv_prev != TO_CLK);
        for (i = 0; i < 4; i = i + 1) begin
            send_gap(8'h21 * (i + 1), TO_CLK);
            if (rxv_cyc - rxv_prev != TO_CLK) bad = 1;
        end
        settle(4, n);
        ok = (n == 1) && (rxq[rxq_rd % 1024] === 8'h06); drop_rx();
        chk(!bad && rx_lat > 0, "bytes spaced exactly TO_CLK = 2^TOW bit times apart (TO_CLK - 1 silent clocks), measured at the port");
        chk(ok && req_count == req0 + 1 && last_addr == 4'h7 && last_wdata == 32'h8463_4221,
            "a write with every byte TO_CLK clocks after the last is one frame: ACK, PW = 0x84634221");
        req0 = req_count;
        send_at_neg(8'h01); send_gap(8'h07, 160); send_gap(8'hAA, 160);
        send_gap(8'h03, TO_CLK + 1);                           // TO_CLK silent clocks, then a ping
        bad = (rxv_cyc - rxv_prev != TO_CLK + 1);
        settle(4, n);
        ok = (n == 2) && (rxq[rxq_rd % 1024] === 8'h5A) && (rxq[(rxq_rd + 1) % 1024] === 8'h01); drop_rx();
        chk(!bad && ok && req_count == req0,
            "one clock later is too late: after TO_CLK silent clocks the cut write is gone and the byte is a ping (5A 01)");
        // the same two edges after bytes at spacings that are not whole bit
        // times: the count starts from the last byte, whatever its phase
        req0 = req_count;
        send_at_neg(8'h01); send_gap(8'h07, 163); send_gap(8'h5A, TO_CLK);
        bad = (rxv_cyc - rxv_prev != TO_CLK);
        send_gap(8'h6B, 171); send_gap(8'h7C, 189); send_gap(8'h8D, TO_CLK);
        if (rxv_cyc - rxv_prev != TO_CLK) bad = 1;
        settle(4, n);
        ok = (n == 1) && (rxq[rxq_rd % 1024] === 8'h06); drop_rx();
        chk(!bad && ok && req_count == req0 + 1 && last_addr == 4'h7 && last_wdata == 32'h8D7C_6B5A,
            "after bytes 163, 171 and 189 clocks apart, a byte TO_CLK clocks after the last still continues the write: ACK, PW = 0x8D7C6B5A");
        req0 = req_count;
        send_at_neg(8'h01); send_gap(8'h07, 167); send_gap(8'hAA, 181);
        send_gap(8'h03, TO_CLK + 1);
        bad = (rxv_cyc - rxv_prev != TO_CLK + 1);
        settle(4, n);
        ok = (n == 2) && (rxq[rxq_rd % 1024] === 8'h5A) && (rxq[(rxq_rd + 1) % 1024] === 8'h01); drop_rx();
        chk(!bad && ok && req_count == req0,
            "after bytes 167 and 181 clocks apart, TO_CLK silent clocks still drop the cut write: the byte is a ping (5A 01)");

        // -------------------------------------------------------------
        $display("\n[reconnection]");
        req0 = req_count;
        send_byte(8'h01); send_byte(8'h07); send_byte(8'hAA); send_byte(8'hBB);
        settle(30, n);                              // the host goes away here
        send_byte(8'h03);                           // and comes back with a ping, before the timeout
        settle(30, n);
        chk(n == 0 && req_count == req0,
            "a ping sent before the timeout is taken as the cut write's fifth byte: no reply, nothing written");
        #(2 * TO_NS);
        do_ping(ok);
        chk(ok && req_count == req0, "after the timeout the next ping answers 5A 01 and the cut write never lands");
        send_byte(8'h01); send_byte(8'h07); send_byte(8'hAA);  // cut again, and this time reset
        @(negedge clk) rst = 1'b1;
        repeat (4) @(negedge clk);
        rst = 1'b0;
        #(BIT_NS * 2);
        do_ping(ok);
        chk(ok && req_count == req0, "reset recovers a cut frame too: the next ping answers 5A 01, nothing written");
        do_read(8'h02, v, ok);
        chk(ok && v[4] && !v[6] && ovf === 1'b0, "reset also empties the queue and clears overflow");

        // -------------------------------------------------------------
        $display("\n[burst]");
        cap = 8'h00;                                // capture is off after reset
        do_write(8'h03, 32'h0000_0007, ok);        // CFG: CAP0..2, rising edges
        @(negedge clk) cap[1:0] = 2'b11;           // two pins in one clock
        @(negedge clk) cap[2]   = 1'b1;            // a third, one clock later
        repeat (10) @(negedge clk);
        chk(ok && ovf === 1'b1,
            "an edge one clock after a two-pin burst drops the waiting CAP1 event and raises overflow");
        do_read(8'h01, v, ok);
        do_read(8'h01, d, ok2);
        chk(ok && ok2 && v[31:27] == 5'b0_000_1 && d[31:27] == 5'b0_010_1 && d[26:0] - v[26:0] == 27'd1,
            "the queue holds CAP0 then CAP2, one tick apart");

        $display("\n[no LATE flag in this chip]");
        do_read(8'h00, v, ok);
        do_write(8'h05, v - 32'd100, ok2);         // CMP1, already passed
        do_read(8'h02, d, ok);
        chk(ok && ok2 && !d[9], "a deadline already passed when written still fires at once");
        chk(ok && !d[7], "STAT bit 7 stays 0: the LATE flag is not built in Tiqora-Serial");

        // -------------------------------------------------------------
        $display("\n[late deadlines]");
        // A host cannot know the exact tick its write lands on: six bytes
        // take about 1,000 clocks here (6,000+ at the real 434 divider).
        // The comparator takes the signed difference, so a deadline that
        // has already passed fires at once, and one less than 2^31 ticks
        // ahead waits. These checks pin both sides of that window.
        do_write(8'h07, 32'd8, ok);                 // PW = 8 ticks
        do_read(8'h00, v, ok2);                     // TIME
        do_write(8'h04, v, ok);                     // CMP0 = a tick already gone
        repeat (40) @(negedge clk);
        chk(ok && ok2 && rise_clk[0] - arm_clk == 1 && fall_clk[0] - rise_clk[0] == 8,
            "a deadline already in the past fires on the first clock after the write commits, 8 ticks wide");
        $display("        measured: armed at tick %0d, TRIG0 high at tick %0d (deadline was %0d, %0d ticks late)",
                 arm_now, rise_now, v, rise_now - v);
        do_read(8'h02, d, ok);
        chk(ok && d[8] == 1'b0, "and the channel disarms after it fires");

        do_read(8'h00, v, ok2);
        d = rise_clk[0];
        do_write(8'h04, v + 32'h8000_0000 - 32'd5000, ok);   // 2^31 - 5000 ahead
        repeat (3000) @(negedge clk);
        do_read(8'h02, v, ok);
        chk(ok && ok2 && rise_clk[0] == d && v[8] == 1'b1,
            "a deadline 2^31 - 5,000 ticks ahead stays armed: it is in the future");

        do_read(8'h00, v, ok2);
        do_write(8'h04, v + 32'h8000_0000 + 32'd5000, ok);   // past the window
        repeat (40) @(negedge clk);
        chk(ok && ok2 && rise_clk[0] - arm_clk == 1,
            "a deadline 2^31 + 5,000 ticks ahead is outside the window: it reads as late and fires at once");

        // -------------------------------------------------------------
        $display("\n[reply coherence]");
        // A read reply is four bytes long and the timebase keeps counting
        // while they go out. The port loads the whole word in the clock it
        // reads the register, so the four bytes are one sample.
        do_read(8'h00, v, ok);
        chk(ok && v == rd_now && dut.u_sync.now - rd_now > 32'd500,
            "the 4 bytes of a TIME reply are the timebase of the clock the port read it, not a mix of later ticks");
        $display("        measured: reply %0d, timebase at the read %0d, %0d ticks later when checked",
                 v, rd_now, dut.u_sync.now - rd_now);

        do_write(8'h03, 32'h0000_0008, ok);        // CFG: CAP3 rising only
        @(negedge clk) cap[3] = 1'b1;
        repeat (20) @(negedge clk);
        send_byte(8'h02); send_byte(8'h01);         // read EVENT
        #(BIT_NS * 12);                             // the reply is on the wire now
        @(negedge clk) cap[3] = 1'b0;
        repeat (4) @(negedge clk) ;
        cap[3] = 1'b1;                              // a second CAP3 edge mid-reply
        settle(4, n);
        ok = (n == 4);
        if (ok) begin
            v[7:0] = pop_rx(); v[15:8] = pop_rx(); v[23:16] = pop_rx(); v[31:24] = pop_rx();
        end else drop_rx();
        do_read(8'h01, d, ok2);
        chk(ok && ok2 && v[31:27] == 5'b0_011_1 && d[31:27] == 5'b0_011_1 && d[26:0] > v[26:0],
            "an edge that lands while an EVENT reply is going out does not change it; it is the next read");
        do_read(8'h01, v, ok);
        chk(ok && v === 32'd0, "and each read popped exactly one event");

        // -------------------------------------------------------------
        $display("\n[simultaneous edges]");
        // Two channels in the same clock: the lower one is queued at once,
        // the other waits one clock in the backlog and keeps the shared
        // timestamp, so neither is lost and both read back equal times.
        @(negedge clk) cap[2:1] = 2'b00;            // CFG is CAP3-only: not captured
        repeat (20) @(negedge clk);
        do_write(8'h03, 32'h0000_0006, ok);        // CFG: CAP1, CAP2 rising
        @(negedge clk) cap[2:1] = 2'b11;            // both rise in one clock
        repeat (20) @(negedge clk);
        chk(ok && ev_count == 2'd2, "two edges in one clock: both queued");
        do_read(8'h01, v, ok);
        do_read(8'h01, d, ok2);
        chk(ok && ok2 && v[31:27] == 5'b0_001_1 && d[31:27] == 5'b0_010_1,
            "they read back lowest channel first: CAP1 then CAP2, rising");
        chk(ok && ok2 && d[26:0] == v[26:0],
            "and both carry the timestamp of the clock they rose in");
        if (d[26:0] != v[26:0]) $display("        CAP1 at %0d, CAP2 at %0d", v[26:0], d[26:0]);
        do_read(8'h01, v, ok);
        chk(ok && v === 32'd0, "then the queue is empty: each edge went in once");

        $display("\n%0d checks, %0d failures", checks, errors);
        if (errors == 0) $display("SERIAL PROTOCOL PASSED\n");
        else             $display("SERIAL PROTOCOL FAILED\n");
        $finish;
    end

endmodule
