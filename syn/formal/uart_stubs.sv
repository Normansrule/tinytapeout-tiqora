// uart_stubs.sv — stand-ins for the host port's receiver and transmitter in
// the protocol proof (host_props.svh): every byte stream and every
// transmitter timing is allowed. The real receiver and transmitter are
// proven on their own (uart_rx_props.svh, uart_tx_props.svh).
`default_nettype none
module tp_uart_rx #(parameter int DIV = 434, parameter int DIVW = 9) (
    input  wire logic clk, input wire logic rst, input wire logic rx_pin,
    output logic [7:0] data, output logic valid);
    (* anyseq *) logic [7:0] f_d;
    (* anyseq *) logic       f_v;
    assign data = f_d; assign valid = f_v;
endmodule
// The idle timer's `tick` is free here too: host_props.svh assumes only its
// contract (uart_tx_props.svh X2), and only inside a frame, where the real
// transmitter is idle.
module tp_uart_tx #(parameter int DIV = 434, parameter int DIVW = 9) (
    input  wire logic clk, input wire logic rst, input wire logic start,
    input  wire logic [7:0] data, output logic tx_pin, output logic busy,
    input  wire logic sync, output logic tick);
    (* anyseq *) logic f_b;
    (* anyseq *) logic f_t;
    assign busy = f_b; assign tx_pin = 1'b1; assign tick = f_t;
endmodule
