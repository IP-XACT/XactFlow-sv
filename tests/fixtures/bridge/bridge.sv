// An interconnect-like module: one host, two devices, and the address table it decodes with.
module bridge #(
    parameter int unsigned NumDevices = 2,
    parameter logic [63:0] ADDR_TABLE = '0,
    localparam int unsigned AW = 32
) (
    input  logic [AW-1:0] host_addr_i,
    input  logic          host_req_i,
    output logic [63:0]   device_addr_o,
    output logic [1:0]    device_req_o
);
endmodule
