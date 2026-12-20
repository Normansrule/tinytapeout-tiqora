// tp_host_uart.sv — the host port. This is what makes the 1x1 tile usable.
//
// Without a core there is nothing on the chip to configure the sync unit or
// read a timestamp back. This module is the missing piece: a serial port
// that reaches the same register interface the bus drives in the full chip.
//
// "Programmed over USB-C like an ESP32" means exactly what it means for an
// ESP32 devkit: a USB-to-UART bridge presents a serial port on the host and
// drives two pins on the chip. On the Tiny Tapeout demo board that bridge
// is the onboard RP2040, and the pins are the Tiny Tapeout recommended UART
// pins, so no external adapter is needed.
//
// Wire protocol, least significant byte first throughout:
//
//   host -> chip                          chip -> host
//   ------------------------------------  ---------------------------
//   0x01 addr d0 d1 d2 d3   write         0x06                   ACK
//   0x02 addr               read          d0 d1 d2 d3
//   0x03                    ping          0x5A ver         magic, version
//   anything else                         0x15                   NAK
//
// `addr` is a sync register offset, 0 to 10 (see tp_pkg.sv). Reading offset
// 1 pops the event queue, exactly as it does from the core in the full chip.
//
// Frame timeout (contract): once a command has started (its first byte is
// in) and before its last byte, every byte must follow the one before it
// within 2^TOW bit times, that is 2^TOW * DIV clocks. If 2^TOW * DIV clocks
// in a row pass with no byte, the partial frame is dropped: nothing is
// written, nothing is replied, and the next byte is read as a command byte.
// A byte that arrives in time still counts as the next byte of the frame,
// however long the frame takes. The count is exact to the clock (it starts
// from the clock of the last byte, see Cost), not a window. Without this a
// host that died mid-frame left the port waiting, and the next host's first
// command completed the dead frame (a cut write then committed the new
// command's bytes as its data).
//
// Clock assumption and width: the tile runs at 50 MHz (info.yaml clock_hz)
// with DIV = 434 (115,200 baud), and TOW = 11 gives 2^11 bit times =
// 888,832 clocks = 17.78 ms. The timeout must outlast any gap a host leaves
// inside one frame (a USB full-speed bridge moves data in 1 ms frames; a
// host that writes byte by byte can sleep a 15.6 ms Windows timer tick),
// and must expire well before a host gives up on a reply and retries
// (tpctl.py waits 1 s). TOW = 10 (8.9 ms) misses the first bound, so 11 is
// the narrowest power of two that meets both. The timeout is counted in bit
// times, so it scales with the clock exactly as the baud rate does: at a
// slower clock it grows in proportion (88.9 ms at 10 MHz), still under 1 s
// down to about 0.89 MHz.
//
// Cost: the transmitter is idle for the whole of a command (it only runs in
// H_SEND, and the port leaves H_SEND only once it is idle again), so its
// bit-time counter and bit index, which would otherwise sit still, run as a
// timer instead (tp_uart_tx.sv, idle timer): every received byte restarts
// it (`sync`), and it ticks once per 16 bit times. Here a (TOW-4)-bit
// counter of those ticks, cleared by the same byte, and an all-ones detect
// on a tick: 7 flip-flops instead of the 20 a clock counter needs. The
// counter is not gated by state: it also runs between frames, where nothing
// reads it, and every frame starts with a byte that clears it and the
// transmitter's timer (the formal proof, syn/formal/host_props.svh, covers
// the port against the timer's contract, and uart_tx_props.svh proves the
// transmitter keeps that contract).
//
// Area: one 32-bit register carries the write data in and the read data
// out, because the two are never live at the same time. The register port
// is driven combinationally during the single H_DO cycle, so it needs no
// registers of its own either.
`default_nettype none

module tp_host_uart #(
    parameter int  DIV     = 434,
    parameter int  DIVW    = 9,
    parameter int  TOW     = 11,          // frame timeout: 2^TOW bit times with no byte (TOW >= 5)
    parameter logic [7:0] VERSION = 8'h01
) (
    input  wire  logic        clk,
    input  wire  logic        rst,

    input  wire  logic        rx_pin,
    output logic              tx_pin,

    output logic              reg_req,
    output logic [3:0]        reg_addr,
    output logic              reg_we,
    output logic [31:0]       reg_wdata,
    input  wire  logic [31:0] reg_rdata,

    output logic              active
);

    localparam logic [7:0] CMD_WRITE = 8'h01;
    localparam logic [7:0] CMD_READ  = 8'h02;
    localparam logic [7:0] CMD_PING  = 8'h03;
    localparam logic [7:0] RSP_ACK   = 8'h06;
    localparam logic [7:0] RSP_NAK   = 8'h15;
    localparam logic [7:0] RSP_MAGIC = 8'h5A;

    localparam logic [2:0] H_CMD   = 3'd0;   // waiting for a command byte
    localparam logic [2:0] H_ADDR  = 3'd1;   // waiting for the address
    localparam logic [2:0] H_DATA  = 3'd2;   // collecting 4 write bytes
    localparam logic [2:0] H_DO    = 3'd3;   // one cycle on the register port
    localparam logic [2:0] H_SEND  = 3'd4;   // shifting the reply out

    logic [7:0] rx_data;
    logic       rx_valid;

    tp_uart_rx #(.DIV(DIV), .DIVW(DIVW)) u_rx (
        .clk(clk), .rst(rst), .rx_pin(rx_pin),
        .data(rx_data), .valid(rx_valid)
    );

    logic [2:0]  state;
    logic [31:0] payload;     // write data in, reply out: never both at once
    logic [2:0]  count;       // bytes left to receive or to send
    logic        is_write;
    logic        tx_busy, tx_go;
    logic        to_tick;     // 16 bit times since the last byte (transmitter idle timer)

    // A byte is launched combinationally, so the transmitter captures
    // payload[7:0] in the same cycle the payload shifts down — no separate
    // transmit-data register.
    assign tx_go = (state == H_SEND) && (count != 3'd0) && !tx_busy;

    tp_uart_tx #(.DIV(DIV), .DIVW(DIVW)) u_tx (
        .clk(clk), .rst(rst), .start(tx_go), .data(payload[7:0]),
        .tx_pin(tx_pin), .busy(tx_busy),
        .sync(rx_valid), .tick(to_tick)
    );

    // Register port: live only during H_DO, driven straight from state.
    assign reg_req   = (state == H_DO);
    assign reg_we    = is_write;
    // payload feeds six write paths in the sync unit, spread across the tile.
    tp_drive #(.W(32)) u_wdata_drv (.a(payload), .x(reg_wdata));

    assign active = (state != H_CMD) || tx_busy;

    // Ticks (16 bit times each) since the last byte. Inside a frame it is
    // all ones from the 2^(TOW-4)-1-th tick, and the next tick, on the
    // 2^TOW * DIV-th silent clock, is the timeout; a byte on that clock still
    // wins. Only H_ADDR and H_DATA look at it.
    logic [TOW-5:0] idle;
    logic           timeout;
    assign timeout = (&idle) && to_tick;
    always_ff @(posedge clk) begin
        if (rst || rx_valid) idle <= '0;
        else                 idle <= idle + (TOW-4)'(to_tick);
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state    <= H_CMD;
            payload  <= 32'd0;
            count    <= 3'd0;
            is_write <= 1'b0;
            reg_addr <= 4'd0;
        end else begin
            unique case (state)

                H_CMD: begin
                    if (rx_valid) begin
                        unique case (rx_data)
                            CMD_WRITE: begin
                                is_write <= 1'b1;
                                state    <= H_ADDR;
                            end
                            CMD_READ: begin
                                is_write <= 1'b0;
                                state    <= H_ADDR;
                            end
                            CMD_PING: begin
                                payload <= {16'd0, VERSION, RSP_MAGIC};
                                count   <= 3'd2;
                                state   <= H_SEND;
                            end
                            default: begin
                                payload <= {24'd0, RSP_NAK};
                                count   <= 3'd1;
                                state   <= H_SEND;
                            end
                        endcase
                    end
                end

                H_ADDR: begin
                    if (rx_valid) begin
                        reg_addr <= rx_data[3:0];
                        count    <= 3'd4;
                        state    <= is_write ? H_DATA : H_DO;
                    end else if (timeout) begin
                        state    <= H_CMD;          // cut frame: drop it
                    end
                end

                H_DATA: begin
                    if (rx_valid) begin
                        // least significant byte arrives first, so shift
                        // each new byte in at the top
                        payload <= {rx_data, payload[31:8]};
                        count   <= count - 3'd1;
                        if (count == 3'd1) state <= H_DO;
                    end else if (timeout) begin
                        state   <= H_CMD;           // cut frame: nothing is written
                    end
                end

                H_DO: begin
                    // The access happens combinationally in this cycle; a
                    // read of tp_pkg::SR_EVENT pops the queue at this clock edge,
                    // after its head has been captured here.
                    if (is_write) begin
                        payload <= {24'd0, RSP_ACK};
                        count   <= 3'd1;
                    end else begin
                        payload <= reg_rdata;
                        count   <= 3'd4;
                    end
                    state <= H_SEND;
                end

                H_SEND: begin
                    if (tx_go) begin
                        payload <= {8'd0, payload[31:8]};
                        count   <= count - 3'd1;
                    end else if (count == 3'd0 && !tx_busy) begin
                        state <= H_CMD;
                    end
                end

                default: state <= H_CMD;
            endcase
        end
    end

endmodule : tp_host_uart
