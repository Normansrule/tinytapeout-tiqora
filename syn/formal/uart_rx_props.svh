// uart_rx_props.svh — the host port's receiver (tp_uart_rx), spliced in by
// syn/formal/run.sh. A ghost sender drives rx_pin with good 8N1 frames of free
// data at DIV clocks a bit, back to back or with any idle time between them.
// Y1 Every frame with a good stop bit is delivered exactly once, and one whose
//    stop bit is 0 (a framing error, followed by the line idling high for a
//    bit time, as a sender must) is dropped, its false restart rejected by
//    the mid-bit start check: `valid` is high for one clock,
//    H + 3 + 9*DIV clocks after the start bit's falling edge (two clocks of
//    synchroniser, then a sample in the middle of each bit, H = DIV/2), and
//    `data` is then the byte that was sent. Nothing else raises `valid`.
// Glitches and baud mismatch are left to simulation.
    logic f_past_ok = 1'b0;
    always @(posedge clk) f_past_ok <= 1'b1;
    initial assume (rst);
    always @(*) if (!f_past_ok) assume (rst);
    localparam int F_H = DIV / 2;
    localparam logic [12:0] F_DELIVER = 13'(F_H + 3 + 9 * DIV);
    localparam logic [12:0] F_END     = 13'(10 * DIV - 1);      // a good frame's last clock
    localparam logic [12:0] F_ENDB    = 13'(11 * DIV - 1);      // a bad one, with its idle bit time
    localparam logic [12:0] F_T0      = 13'(F_H + 3 + 9 * DIV); // receiver back in idle
    (* anyseq *) logic       f_go;
    (* anyseq *) logic [7:0] f_byte;
    (* anyseq *) logic       f_badnext;
    logic        f_bad;                                    // this frame's stop bit is 0
    logic        f_son, f_p1, f_p2;
    logic [7:0]  f_sd;
    logic [12:0] f_t;                                      // clocks since this frame's start edge
    wire  [10:0] f_fr = {1'b1, !f_bad, f_sd, 1'b0};
    wire  [12:0] f_end = f_bad ? F_ENDB : F_END;
    // the bit on the line now: f_t / DIV, without a divider
    logic [3:0]  f_sb;
    logic [DIVW-1:0] f_sc;
    always @(*) assume (rx_pin == (f_son ? f_fr[f_sb] : 1'b1));
    always @(posedge clk) begin
        f_p1 <= rst ? 1'b1 : rx_pin; f_p2 <= rst ? 1'b1 : f_p1;   // reset presets the synchroniser to idle
        if (rst) f_son <= 1'b0;
        else if ((!f_son || f_t == f_end) && f_go) begin
            f_son <= 1'b1; f_sd <= f_byte; f_bad <= f_badnext; f_t <= 13'd0; f_sb <= 4'd0; f_sc <= '0;
        end else if (f_son && f_t == f_end) f_son <= 1'b0;
        else if (f_son) begin
            f_t <= f_t + 13'd1;
            if (f_sc == DIVW'(DIV - 1)) begin f_sc <= '0; f_sb <= f_sb + 4'd1; end
            else f_sc <= f_sc + 1'b1;
        end
    end
    wire [12:0] f_cnt = {{(13 - DIVW){1'b0}}, cnt};
    wire [3:0]  f_j   = {1'b0, bit_idx};
    always @(*) if (f_past_ok && !rst) begin
        // Y1
        assert (valid == (f_son && f_t == F_DELIVER && !f_bad));
        if (valid) assert (data == f_sd);
        // what makes it inductive
        assert (sync0 == f_p1 && sync1 == f_p2);
        if (f_son) assert (f_t <= f_end && f_sb <= (f_bad ? 4'd10 : 4'd9) && f_sc <= DIVW'(DIV - 1) &&
                           f_t == 13'(DIV) * {9'd0, f_sb} + {{(13 - DIVW){1'b0}}, f_sc});
        if (!f_son || f_t == 13'd0) assert (f_p1 && f_p2);
        if (f_son && f_t == 13'd1) assert (!f_p1 && f_p2);
        assert ((state == S_IDLE) == (!f_son || f_t <= 13'd2 ||
                                     (f_t >= F_T0 && !(f_bad && f_t > F_T0 && f_t <= F_T0 + 13'(F_H)))));
        if (f_son && f_bad && f_t > F_T0 && f_t <= F_T0 + 13'(F_H))   // the false restart
            assert (state == S_START && f_cnt == f_t - F_T0 - 13'd1);
        if (state == S_START && !(f_bad && f_t > F_T0)) assert (f_son && f_cnt + 13'd3 == f_t && f_cnt <= 13'(F_H - 1));
        if (state == S_DATA) begin
            assert (f_son && f_t == 13'(F_H + 3) + 13'(DIV) * {9'd0, f_j} + f_cnt && f_cnt <= 13'(DIV - 1));
            assert ((({8'd0, shift} << f_j) >> 8) == {8'd0, f_sd & ((8'd1 << f_j) - 8'd1)});
        end
        if (state == S_STOP) assert (f_son && f_t == 13'(F_H + 3 + 8 * DIV) + f_cnt && f_cnt <= 13'(DIV - 1) && shift == f_sd);
    end
