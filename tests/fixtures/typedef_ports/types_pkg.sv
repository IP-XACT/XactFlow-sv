package types_pkg;
    typedef struct packed {
        logic       valid;
        logic [7:0] data;
    } packed_req_t;

    typedef struct {
        logic       valid;
        logic [7:0] data;
    } unpacked_req_t;

    typedef union packed {
        logic [7:0] raw;
        logic [7:0] data;
    } packed_word_t;

    typedef union {
        logic [7:0] raw;
        int         count;
    } unpacked_word_t;

    typedef enum logic [1:0] {IDLE, BUSY, DONE} state_t;

    typedef logic [15:0] half_t;

    typedef packed_req_t req_alias_t;
endpackage
