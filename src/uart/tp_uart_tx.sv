// tp_uart_tx.sv — 8N1 serial transmitter.
//
// Same bit period as tp_uart_rx. Pulse `start` with `data` valid while
// `busy` is low; the byte goes out start bit first, least significant
// data bit first, one stop bit.
//
// Idle timer (contract): while `busy` is low the bit-time counter and the
// bit index keep running instead of holding, so the idle transmitter is a
// free 16-bit-time timer. `sync` (taken only while `busy` is low) restarts
// it, and `tick` is high on every clock that ends a run of 16 bit times
// (16 * DIV clocks) since the last `sync`, for as long as `busy` stays low:
// with `sync` on clock t, `tick` is high on t + 16*DIV*k (k >= 1) and on no
// other clock in between. The host port uses it for its frame timeout,
// which is only counted while the transmitter is idle (inside a command,
// before any reply), so the timeout costs a few tick-counting flip-flops
// instead of a full-width clock counter. `start` still restarts the bit
// timing from zero, so a byte goes out exactly as before.
`default_nettype none

module tp_uart_tx #(
    parameter int DIV  = 434,
    parameter int DIVW = 9
) (
    input  wire  logic       clk,
    input  wire  logic       rst,
    input  wire  logic       start,
    input  wire  logic [7:0] data,
    output logic             tx_pin,
    output logic             busy,
    input  wire  logic       sync,      // restart the idle timer (ignored while busy)
    output logic             tick       // 16 bit times since sync, while idle
);

    logic [DIVW-1:0] cnt;
    logic [3:0]      bit_idx;
    logic [9:0]      shift;      // {stop, data[7:0], start}
    logic            wrap;       // last clock of a bit time

    assign wrap = (cnt == (DIVW'(DIV) - 1'b1));
    // bit_idx stops at 9 while busy, so this is only ever high while idle
    assign tick = wrap && (&bit_idx);

    always_ff @(posedge clk) begin
        if (rst) begin
            cnt     <= '0;
            bit_idx <= 4'd0;
            shift   <= 10'h3FF;
            tx_pin  <= 1'b1;
            busy    <= 1'b0;
        end else if (!busy) begin
            tx_pin <= 1'b1;
            // idle timer: bit times since sync, modulo 16
            cnt    <= (sync || wrap) ? '0 : cnt + 1'b1;
            if (sync)      bit_idx <= 4'd0;
            else if (wrap) bit_idx <= bit_idx + 4'd1;
            if (start) begin
                shift   <= {1'b1, data, 1'b0};
                busy    <= 1'b1;
                cnt     <= '0;
                bit_idx <= 4'd0;
                tx_pin  <= 1'b0;          // start bit immediately
            end
        end else begin
            if (wrap) begin
                cnt <= '0;
                if (bit_idx == 4'd9) begin
                    busy   <= 1'b0;
                    tx_pin <= 1'b1;
                end else begin
                    bit_idx <= bit_idx + 1'b1;
                    tx_pin  <= shift[bit_idx + 4'd1];
                end
            end else begin
                cnt <= cnt + 1'b1;
            end
        end
    end

endmodule : tp_uart_tx
