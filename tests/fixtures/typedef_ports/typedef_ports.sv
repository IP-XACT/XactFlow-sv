module typedef_ports
    import types_pkg::*;
(
    input  types_pkg::packed_req_t packed_req_i,
    input  unpacked_req_t          unpacked_req_i,
    input  packed_word_t           packed_word_i,
    output unpacked_word_t         unpacked_word_o,
    output state_t                 state_o,
    output half_t                  half_o,
    output half_t [1:0]            halves_o,
    input  req_alias_t             alias_req_i,
    input  packed_req_t [3:0]      packed_reqs_i,
    input  unpacked_req_t          unpacked_reqs_i [2]
);
endmodule
