// host_props.svh — the host port's command protocol (tp_host_uart), spliced in
// by syn/formal/run.sh, with the UART replaced by uart_stubs.sv: any byte on
// any clock, any transmitter timing. A reference model reads the byte stream
// as the protocol table in the RTL header defines it.
// H1 Access: the register port is used for exactly one clock per complete
//    write (0x01 addr d0..d3) or read (0x02 addr), on the clock after its
//    last byte, at addr[3:0], with the write data assembled least
//    significant byte first. Ping, unknown bytes and partial commands never
//    touch it.
// H2 Reply: the bytes handed to the transmitter are exactly the reply, in
//    order: ACK (0x06) for a write; the four register bytes read on the
//    access clock, least significant first; 0x5A then VERSION for a ping;
//    NAK (0x15) for anything else. One is launched whenever the transmitter
//    is free and a reply byte is owed, and none otherwise.
// H3 Timeout: inside a frame (after its first byte, before its last) the
//    reference model counts the clocks with no byte since the last one. A
//    byte on any of the first F_TIMEOUT silent clocks continues the frame;
//    once F_TIMEOUT clocks in a row are silent the frame is gone: no
//    access, no reply, and the next byte is a command byte. F_TIMEOUT is the
//    contract value from the RTL header, 2^TOW bit times of DIV clocks
//    (888,832 clocks, 17.78 ms at 50 MHz), written here as a plain integer
//    count of clocks, not as the RTL's tick counter and all-ones detect.
//    The transmitter's idle timer is free in the stub; inside a frame (where
//    the real transmitter is idle: it only starts in H_SEND) it is assumed to
//    keep its contract, proven on the real one in uart_tx_props.svh X2: a
//    tick on every 16 * DIV-th clock after the last byte, and on no other.
// H4 One access at a time: the register port is never used in two clocks
//    in a row, so an ADJ write, which lands in the clock after its own, has
//    landed before any next access reads the time or arms a deadline.
// Host contract: the host waits for the whole reply before its next command
// (bytes that arrive mid-reply are not modelled).
    logic f_past_ok = 1'b0;
    always @(posedge clk) f_past_ok <= 1'b1;
    initial assume (rst);
    always @(*) if (!f_past_ok) assume (rst);

    localparam logic [2:0] F_L = 3'd0, F_A = 3'd1, F_D = 3'd2, F_X = 3'd3, F_R = 3'd4;
    logic [2:0]  f_ph;
    logic        f_isw;
    logic [7:0]  f_addr;
    logic [31:0] f_wd, f_rep;
    logic [2:0]  f_k, f_left;
    localparam logic [63:0] F_TIMEOUT = 64'(DIV) << TOW; // silent clocks that end a frame
    logic [31:0] f_quiet;                                // silent clocks since the frame's last byte
    // the transmitter idle timer's contract (uart_tx_props.svh X2), inside a frame
    localparam int F_P = 16 * DIV;
    logic [31:0] f_tc;                                   // clocks since the last byte, modulo F_P
    always @(posedge clk)
        if (rst || rx_valid) f_tc <= 32'd0;
        else f_tc <= (f_tc == 32'(F_P - 1)) ? 32'd0 : f_tc + 32'd1;
    always @(*) if (f_past_ok && !rst && (f_ph == F_A || f_ph == F_D)) assume (to_tick == (f_tc == 32'(F_P - 1)));
    always @(*) if (f_past_ok && !rst && (f_ph == F_X || f_ph == F_R)) assume (!rx_valid);
    always @(posedge clk) begin
        if (rst) f_ph <= F_L;
        else if ((f_ph == F_A || f_ph == F_D) && !rx_valid) begin
            // H3: one more silent clock; the F_TIMEOUT-th drops the frame
            if (64'(f_quiet) + 64'd1 >= F_TIMEOUT) f_ph <= F_L;
            else f_quiet <= f_quiet + 32'd1;
        end
        else unique case (f_ph)
            F_L: if (rx_valid) begin f_quiet <= 32'd0;
                if (rx_data == 8'h01 || rx_data == 8'h02) begin f_isw <= (rx_data == 8'h01); f_ph <= F_A; end
                else if (rx_data == 8'h03) begin f_rep <= {16'd0, VERSION, 8'h5A}; f_left <= 3'd2; f_ph <= F_R; end
                else begin f_rep <= 32'h15; f_left <= 3'd1; f_ph <= F_R; end
            end
            F_A: if (rx_valid) begin f_quiet <= 32'd0; f_addr <= rx_data; f_k <= 3'd0; f_ph <= f_isw ? F_D : F_X; end
            F_D: if (rx_valid) begin
                f_quiet <= 32'd0;
                f_wd[8 * f_k[1:0] +: 8] <= rx_data;
                f_k <= f_k + 3'd1;
                if (f_k == 3'd3) f_ph <= F_X;
            end
            F_X: begin f_rep <= f_isw ? 32'h06 : reg_rdata; f_left <= f_isw ? 3'd1 : 3'd4; f_ph <= F_R; end
            default: if (tx_go) begin f_rep <= {8'd0, f_rep[31:8]}; f_left <= f_left - 3'd1; end
                     else if (f_left == 3'd0 && !tx_busy) f_ph <= F_L;
        endcase
    end
    logic f_was_req = 1'b0;
    always @(posedge clk) f_was_req <= !rst && reg_req;
    always @(*) if (f_past_ok && !rst) begin
        // H4
        if (f_was_req) assert (!reg_req);
        // H1
        assert (reg_req == (f_ph == F_X));
        if (f_ph == F_X) assert (reg_addr == f_addr[3:0] && reg_we == f_isw && (!f_isw || reg_wdata == f_wd));
        // H2
        if (tx_go) assert (f_ph == F_R && f_left != 3'd0 && payload[7:0] == f_rep[7:0]);
        if (f_ph == F_R && f_left != 3'd0 && !tx_busy) assert (tx_go);
        // what makes it inductive
        assert (f_ph <= F_R);
        if (f_ph == F_L) assert (state == H_CMD);
        if (f_ph == F_A || f_ph == F_D) assert (64'(f_quiet) < F_TIMEOUT && f_tc < 32'(F_P) &&
                                                {32'd0, f_quiet} == 64'(idle) * 64'(F_P) + 64'(f_tc));
        if (f_ph == F_A) assert (state == H_ADDR && is_write == f_isw);
        if (f_ph == F_D) assert (state == H_DATA && is_write && f_isw && f_k <= 3'd3 && count == 3'd4 - f_k &&
                                 reg_addr == f_addr[3:0] &&
                                 (({32'd0, payload} >> (6'd32 - {f_k, 3'b000})) == ({32'd0, f_wd} & ((64'd1 << {f_k, 3'b000}) - 64'd1))));
        if (f_ph == F_X) assert (state == H_DO && is_write == f_isw);
        if (f_ph == F_R) assert (state == H_SEND && count == f_left && f_left <= 3'd4 &&
                                 ({32'd0, payload} & ((64'd1 << {f_left, 3'b000}) - 64'd1)) == ({32'd0, f_rep} & ((64'd1 << {f_left, 3'b000}) - 64'd1)));
    end
