// tb_fuzz.sv — random host traffic at the pins, judged by a separate model.
//
// test/fuzz.py writes a random byte stream (writes, reads, pings, cut frames,
// cut frames left silent past the frame timeout, slow writes, random command
// bytes, bytes sent while the chip is replying) with the
// replies and register-port accesses its own protocol model expects. This
// bench plays the stream into the UART pin at 8N1, waits for each reply and
// for the line to go quiet, and logs every reply byte and every register
// access to fuzz_out.txt. fuzz.py then compares the two; this bench only
// checks that the run finished.
//
// Run with:  make fuzz            (FUZZ_SEEDS="1 2 3" to choose seeds)
`default_nettype none
`timescale 1ns/1ps

module tb_fuzz;

    localparam int DIV     = 16;
    localparam int DIVW    = 6;
    localparam int CLK_NS  = 20;
    localparam int BIT_NS  = DIV * CLK_NS;
    localparam int TOW     = 6;       // frame timeout 2^6 bit times = 1024 clocks (fuzz.py TIMEOUT_BITS)

    reg        clk = 1'b0, rst = 1'b1;
    reg        rx  = 1'b1;
    reg  [7:0] cap = 8'h00;           // never changes: EVENT reads stay predictable

    wire [2:0] trig;
    wire       evt_pending, evt_pulse, ovf, heartbeat;
    wire       tx, uart_active;
    wire [2:0] ev_chan;
    wire       ev_edge;
    wire [1:0] ev_count;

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

    integer fo;

    task send_byte(input [7:0] b);
        integer i;
        begin
            rx = 1'b0;
            #(BIT_NS);
            for (i = 0; i < 8; i = i + 1) begin
                rx = b[i];
                #(BIT_NS);
            end
            rx = 1'b1;
            #(BIT_NS);
            #(BIT_NS/2);
        end
    endtask

    // host receiver: every byte the chip sends goes to the log
    integer rx_count = 0;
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
                    $fwrite(fo, "R %02x\n", b);
                    rx_count = rx_count + 1;
                end else
                    $fwrite(fo, "R framing_error\n");
            end
        end
    end

    // the register port, watched from inside
    always @(posedge clk) if (!rst && dut.u_host.reg_req) begin
        if (dut.u_host.reg_we) $fwrite(fo, "A W %0d %08x\n", dut.u_host.reg_addr, dut.u_host.reg_wdata);
        else                   $fwrite(fo, "A R %0d -\n", dut.u_host.reg_addr);
    end

    // quiet: nothing being sent, port not about to send, line idle for `bits`
    task settle(input integer bits, output reg ok);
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
            ok = (guard < 2000);
        end
    endtask

    reg [8*256:1] infile, outfile;
    integer fd, code, nsent, want, late, target, guard, quiet;
    reg [7:0] b;
    reg ok, all_ok;

    initial begin
        if (!$value$plusargs("IN=%s", infile))  infile  = "fuzz_in.txt";
        if (!$value$plusargs("OUT=%s", outfile)) outfile = "fuzz_out.txt";
        fo = $fopen(outfile, "w");
        fd = $fopen(infile, "r");
        if (fd == 0) begin
            $display("  FAIL  cannot open %0s", infile);
            $finish;
        end
        $display("\n=== Tiqora-Serial random host traffic ===");

        repeat (10) @(posedge clk);
        rst = 1'b0;
        repeat (10) @(posedge clk);

        nsent = 0; all_ok = 1'b1;
        code = $fscanf(fd, "%h %d %d %d\n", b, want, late, quiet);
        while (code == 4 && all_ok) begin
            target = rx_count + want;
            send_byte(b);
            nsent = nsent + 1;
            if (late >= 0) begin
                // a byte that arrives while the chip is replying: dropped
                wait (tx === 1'b0);
                send_byte(late[7:0]);
            end
            guard = 0;
            while (rx_count < target && guard < 200) begin
                #(BIT_NS);
                guard = guard + 1;
            end
            settle(3, ok);
            if (guard >= 200 || !ok) begin
                all_ok = 1'b0;
                $display("  FAIL  byte %0d (%02x): reply did not arrive or the line never went quiet", nsent, b);
            end
            #(quiet * BIT_NS);                 // extra silence on the line
            code = $fscanf(fd, "%h %d %d %d\n", b, want, late, quiet);
        end
        $fclose(fd);
        if (all_ok) $fwrite(fo, "END\n");
        $fclose(fo);
        $display("sent %0d bytes, received %0d", nsent, rx_count);
        if (all_ok) $display("FUZZ RUN PASSED");
        $finish;
    end

endmodule
