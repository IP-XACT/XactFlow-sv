// An interconnect-like module whose bus interfaces each map onto part of a shared vector port.
typedef struct packed {
    logic [7:0] addr;
    logic       req;
} req_t;

module sliced_ports #(
    parameter int W = 8
) (
    input  logic [1:0]      host_req_i,
    input  logic [63:0]     host_addr_i,
    output logic [1:0]      host_gnt_o,
    input  logic [2*W-1:0]  host_data_i,
    input  logic            single_i,
    input  logic [7:0]      array_i [2],
    input  logic [1:0][7:0] packed2_i,
    input  req_t            req_i,
    input  logic [0:7]      ascending_i
);
endmodule
