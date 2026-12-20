// uart_tx_props.svh — the host port's transmitter (tp_uart_tx), spliced in by
// syn/formal/run.sh. A ghost line driver follows 8N1 framing.
// X1 A start while idle sends exactly one frame: the pin is the start bit (0),
//    the data byte LSB first, then the stop bit (1), each held DIV clocks;
//    busy is high exactly while the frame is on the line, and the pin idles
//    high otherwise.
    logic f_past_ok = 1'b0;
    always @(posedge clk) f_past_ok <= 1'b1;
    initial assume (rst);
    always @(*) if (!f_past_ok) assume (rst);
    localparam logic [DIVW-1:0] F_LAST = DIVW'(DIV - 1);
    logic            f_on;
    logic [9:0]      f_fr;
    logic [3:0]      f_b;
    logic [DIVW-1:0] f_c;
    always @(posedge clk)
        if (rst) f_on <= 1'b0;
        else if (!f_on) begin
            if (start) begin f_on <= 1'b1; f_fr <= {1'b1, data, 1'b0}; f_b <= 4'd0; f_c <= '0; end
        end else if (f_c == F_LAST) begin
            f_c <= '0;
            if (f_b == 4'd9) f_on <= 1'b0; else f_b <= f_b + 4'd1;
        end else f_c <= f_c + 1'b1;
    always @(*) if (f_past_ok && !rst) begin
        assert (busy == f_on);
        assert (tx_pin == (f_on ? f_fr[f_b] : 1'b1));
        if (f_on) assert (f_b <= 4'd9 && f_c <= F_LAST && cnt == f_c && bit_idx == f_b && shift == f_fr);
    end
