package fields_pkg;
    localparam int W = 8;

    typedef enum logic [1:0] {IDLE, BUSY, DONE} state_t;

    typedef struct packed {
        logic         valid;
        logic [W-1:0] data;
    } beat_t;

    typedef struct {
        logic                  flag;
        logic [3:0][7:0]       bytes;
        beat_t                 beat;
        struct packed {
            logic x;
        }                      anon;
        state_t                state;
        int                    count;
        beat_t                 beats [2];
        beat_t [1:0]           pair;
        union packed {
            logic [3:0] raw;
            logic [3:0] alt;
        }                      word;
    } fields_t;

    typedef struct {
        logic valid;
        real  weight;
    } with_real_t;
endpackage
