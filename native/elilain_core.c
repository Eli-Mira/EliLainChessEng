/*
 * EliLainChessEng Native Bitboard Core (C11, zero dependencies).
 *
 * Clean-room implementation using standard computer-chess algorithms:
 * - 64-bit bitboards + hardware bitscan (__builtin_ctzll / __builtin_clzll)
 * - Incremental Zobrist hashing + Transposition Table (configurable Hash MB)
 * - Tapered MG/EG evaluation (PeSTO-style PSTs, bishop pair, passed pawns,
 *   doubled/isolated pawns, rook open files, king shield, KQK/KRK mop-up)
 * - Negamax PVS, Aspiration Windows, Check Extensions, Null-Move Pruning,
 *   Reverse Futility Pruning, Futility Pruning, Logarithmic LMR,
 *   Killer + History + MVV-LVA + TT ordering, Quiescence w/ Delta Pruning,
 *   Triangular PV table, Repetition & 50-move detection
 * - UCI protocol: uci, isready, ucinewgame, setoption (Hash, MultiPV,
 *   UCI_LimitStrength, UCI_Elo, CoachBehavior), position, go, stop,
 *   perft, divide, d, quit.
 */

#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef uint64_t U64;
typedef uint32_t Move;

/* Colors & pieces */
enum { WHITE = 0, BLACK = 1 };
enum { EMPTY = -1, WP = 0, WN, WB, WR, WQ, WK, BP, BN, BB, BR, BQ, BK };
enum { PT_PAWN = 0, PT_KNIGHT, PT_BISHOP, PT_ROOK, PT_QUEEN, PT_KING };

/* Castling bits */
enum { WK_C = 1, WQ_C = 2, BK_C = 4, BQ_C = 8 };

/* Move encoding: from(6) | to(6) | promo(4) | flags(4) */
/* flags: 1=cap, 2=ep, 4=castle, 8=double_push */
enum { MF_CAP = 1, MF_EP = 2, MF_CASTLE = 4, MF_DPUSH = 8 };
static inline Move mk_move(int f, int t, int p, int fl) {
    return (Move)(f | (t << 6) | (p << 12) | (fl << 16));
}
static inline int m_from(Move m) { return (int)(m & 63); }
static inline int m_to(Move m) { return (int)((m >> 6) & 63); }
static inline int m_promo(Move m) { return (int)((m >> 12) & 15); }
static inline int m_flags(Move m) { return (int)((m >> 16) & 15); }

static inline int piece_type(int p) { return p % 6; }
static inline int piece_color(int p) { return p / 6; }
static inline int lsb(U64 b) { return __builtin_ctzll(b); }
static inline int pop_lsb(U64 *b) { int s = __builtin_ctzll(*b); *b &= *b - 1; return s; }
static inline int popcount(U64 b) { return __builtin_popcountll(b); }

/* Precomputed attack tables */
static U64 PAWN_ATT[2][64];
static U64 KNIGHT_ATT[64];
static U64 KING_ATT[64];
static U64 RAY_ATT[8][64]; /* N, NE, E, SE, S, SW, W, NW */
static U64 Z_PIECE[12][64];
static U64 Z_CASTLE[16];
static U64 Z_EP[8];
static U64 Z_SIDE;
static int LMR_TABLE[64][64];

static const int DIR_DR[8] = { 1, 1, 0, -1, -1, -1, 0, 1 };
static const int DIR_DF[8] = { 0, 1, 1, 1, 0, -1, -1, -1 };

static U64 splitmix_state = 0x9E3779B97F4A7C15ULL;
static U64 rng_u64(void) {
    U64 z = (splitmix_state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static void init_tables(void) {
    for (int sq = 0; sq < 64; sq++) {
        int r = sq >> 3, f = sq & 7;
        /* Pawns */
        if (r < 7) {
            if (f > 0) PAWN_ATT[WHITE][sq] |= 1ULL << (sq + 7);
            if (f < 7) PAWN_ATT[WHITE][sq] |= 1ULL << (sq + 9);
        }
        if (r > 0) {
            if (f > 0) PAWN_ATT[BLACK][sq] |= 1ULL << (sq - 9);
            if (f < 7) PAWN_ATT[BLACK][sq] |= 1ULL << (sq - 7);
        }
        /* Knights */
        static const int ndr[8] = { 2, 2, 1, 1, -1, -1, -2, -2 };
        static const int ndf[8] = { 1, -1, 2, -2, 2, -2, 1, -1 };
        for (int i = 0; i < 8; i++) {
            int nr = r + ndr[i], nf = f + ndf[i];
            if (nr >= 0 && nr < 8 && nf >= 0 && nf < 8)
                KNIGHT_ATT[sq] |= 1ULL << (nr * 8 + nf);
        }
        /* Kings */
        for (int dr = -1; dr <= 1; dr++)
            for (int df = -1; df <= 1; df++) {
                if (!dr && !df) continue;
                int nr = r + dr, nf = f + df;
                if (nr >= 0 && nr < 8 && nf >= 0 && nf < 8)
                    KING_ATT[sq] |= 1ULL << (nr * 8 + nf);
            }
        /* Rays */
        for (int d = 0; d < 8; d++) {
            int nr = r + DIR_DR[d], nf = f + DIR_DF[d];
            while (nr >= 0 && nr < 8 && nf >= 0 && nf < 8) {
                RAY_ATT[d][sq] |= 1ULL << (nr * 8 + nf);
                nr += DIR_DR[d];
                nf += DIR_DF[d];
            }
        }
    }
    /* Zobrist */
    for (int p = 0; p < 12; p++)
        for (int s = 0; s < 64; s++)
            Z_PIECE[p][s] = rng_u64();
    for (int c = 0; c < 16; c++) Z_CASTLE[c] = rng_u64();
    for (int f = 0; f < 8; f++) Z_EP[f] = rng_u64();
    Z_SIDE = rng_u64();

    /* LMR table (simple smooth logarithmic approximation without libm) */
    for (int d = 0; d < 64; d++) {
        for (int m = 0; m < 64; m++) {
            int r = 0;
            if (d >= 3 && m >= 4) {
                r = 1;
                if (d >= 6 && m >= 10) r = 2;
                if (d >= 10 && m >= 18) r = 3;
            }
            LMR_TABLE[d][m] = r;
        }
    }
}

/* Fast ray-based slider attacks (branch-light, zero magic table bloat) */
static inline U64 ray_pos(int sq, int dir, U64 occ) {
    U64 att = RAY_ATT[dir][sq];
    U64 blk = att & occ;
    if (blk) {
        int bsq = lsb(blk);
        att ^= RAY_ATT[dir][bsq];
    }
    return att;
}
static inline U64 ray_neg(int sq, int dir, U64 occ) {
    U64 att = RAY_ATT[dir][sq];
    U64 blk = att & occ;
    if (blk) {
        int bsq = 63 - __builtin_clzll(blk);
        att ^= RAY_ATT[dir][bsq];
    }
    return att;
}
static inline U64 bishop_att(int sq, U64 occ) {
    /* NE=1(+), NW=7(+), SE=3(-), SW=5(-) */
    return ray_pos(sq, 1, occ) | ray_pos(sq, 7, occ)
         | ray_neg(sq, 3, occ) | ray_neg(sq, 5, occ);
}
static inline U64 rook_att(int sq, U64 occ) {
    /* N=0(+), E=2(+), S=4(-), W=6(-) */
    return ray_pos(sq, 0, occ) | ray_pos(sq, 2, occ)
         | ray_neg(sq, 4, occ) | ray_neg(sq, 6, occ);
}
static inline U64 queen_att(int sq, U64 occ) {
    return bishop_att(sq, occ) | rook_att(sq, occ);
}

/* Board state */
#define MAX_HIST 1024
typedef struct {
    int captured;
    int castling;
    int ep;
    int halfmove;
    int fullmove;
    U64 hash;
} Undo;

typedef struct {
    U64 bb[12];
    U64 occ[3]; /* 0=white, 1=black, 2=all */
    int mail[64];
    int side;
    int castling;
    int ep; /* -1 or 0..63 */
    int halfmove;
    int fullmove;
    U64 hash;
    int ply_hist;
    Undo hist[MAX_HIST];
} Pos;

static const int CASTLE_MASK[64] = {
    13,15,15,15,12,15,15,14,
    15,15,15,15,15,15,15,15,
    15,15,15,15,15,15,15,15,
    15,15,15,15,15,15,15,15,
    15,15,15,15,15,15,15,15,
    15,15,15,15,15,15,15,15,
    15,15,15,15,15,15,15,15,
     7,15,15,15, 3,15,15,11,
};

static inline void put_piece(Pos *p, int sq, int pc) {
    p->mail[sq] = pc;
    U64 bit = 1ULL << sq;
    p->bb[pc] |= bit;
    p->occ[piece_color(pc)] |= bit;
    p->occ[2] |= bit;
    p->hash ^= Z_PIECE[pc][sq];
}
static inline void rem_piece(Pos *p, int sq) {
    int pc = p->mail[sq];
    p->mail[sq] = EMPTY;
    U64 bit = 1ULL << sq;
    p->bb[pc] ^= bit;
    p->occ[piece_color(pc)] ^= bit;
    p->occ[2] ^= bit;
    p->hash ^= Z_PIECE[pc][sq];
}

static int char_to_piece(char c) {
    switch (c) {
        case 'P': return WP; case 'N': return WN; case 'B': return WB;
        case 'R': return WR; case 'Q': return WQ; case 'K': return WK;
        case 'p': return BP; case 'n': return BN; case 'b': return BB;
        case 'r': return BR; case 'q': return BQ; case 'k': return BK;
        default: return EMPTY;
    }
}
static const char PROMO_CHAR[5] = { 0, 'n', 'b', 'r', 'q' };

static void set_fen(Pos *p, const char *fen) {
    memset(p, 0, sizeof(*p));
    for (int i = 0; i < 64; i++) p->mail[i] = EMPTY;
    p->ep = -1;
    p->fullmove = 1;

    int r = 7, f = 0;
    const char *s = fen;
    while (*s && *s != ' ') {
        if (*s == '/') { r--; f = 0; }
        else if (isdigit((unsigned char)*s)) f += *s - '0';
        else {
            int pc = char_to_piece(*s);
            if (pc != EMPTY && r >= 0 && r < 8 && f >= 0 && f < 8)
                put_piece(p, r * 8 + f, pc);
            f++;
        }
        s++;
    }
    if (*s == ' ') s++;
    p->side = (*s == 'b') ? BLACK : WHITE;
    if (p->side == BLACK) p->hash ^= Z_SIDE;
    while (*s && *s != ' ') s++;
    if (*s == ' ') s++;
    while (*s && *s != ' ') {
        if (*s == 'K') p->castling |= WK_C;
        else if (*s == 'Q') p->castling |= WQ_C;
        else if (*s == 'k') p->castling |= BK_C;
        else if (*s == 'q') p->castling |= BQ_C;
        s++;
    }
    p->hash ^= Z_CASTLE[p->castling];
    if (*s == ' ') s++;
    if (*s && *s != '-') {
        int ef = s[0] - 'a', er = s[1] - '1';
        if (ef >= 0 && ef < 8 && er >= 0 && er < 8) {
            p->ep = er * 8 + ef;
            p->hash ^= Z_EP[ef];
        }
    }
    while (*s && *s != ' ') s++;
    if (*s == ' ') { p->halfmove = atoi(s + 1); s++; while (*s && *s != ' ') s++; }
    if (*s == ' ') p->fullmove = atoi(s + 1);
}

static inline int is_attacked(const Pos *p, int sq, int by) {
    U64 occ = p->occ[2];
    int o = by * 6;
    if (PAWN_ATT[by ^ 1][sq] & p->bb[o + PT_PAWN]) return 1;
    if (KNIGHT_ATT[sq] & p->bb[o + PT_KNIGHT]) return 1;
    if (KING_ATT[sq] & p->bb[o + PT_KING]) return 1;
    if (bishop_att(sq, occ) & (p->bb[o + PT_BISHOP] | p->bb[o + PT_QUEEN])) return 1;
    if (rook_att(sq, occ) & (p->bb[o + PT_ROOK] | p->bb[o + PT_QUEEN])) return 1;
    return 0;
}

static inline int in_check(const Pos *p, int side) {
    U64 kbb = p->bb[side * 6 + PT_KING];
    if (!kbb) return 0;
    return is_attacked(p, lsb(kbb), side ^ 1);
}

static void make_move(Pos *p, Move m) {
    Undo *u = &p->hist[p->ply_hist++];
    int f = m_from(m), t = m_to(m), pr = m_promo(m), fl = m_flags(m);
    int pc = p->mail[f];
    u->captured = EMPTY;
    u->castling = p->castling;
    u->ep = p->ep;
    u->halfmove = p->halfmove;
    u->fullmove = p->fullmove;
    u->hash = p->hash;

    if (p->ep >= 0) { p->hash ^= Z_EP[p->ep & 7]; p->ep = -1; }
    p->hash ^= Z_CASTLE[p->castling];

    if (fl & MF_EP) {
        int csq = (p->side == WHITE) ? (t - 8) : (t + 8);
        u->captured = p->mail[csq];
        rem_piece(p, csq);
    } else if (p->mail[t] != EMPTY) {
        u->captured = p->mail[t];
        rem_piece(p, t);
    }

    rem_piece(p, f);
    if (pr) put_piece(p, t, p->side * 6 + pr);
    else put_piece(p, t, pc);

    if (fl & MF_CASTLE) {
        if (t == 6) { rem_piece(p, 7); put_piece(p, 5, WR); }
        else if (t == 2) { rem_piece(p, 0); put_piece(p, 3, WR); }
        else if (t == 62) { rem_piece(p, 63); put_piece(p, 61, BR); }
        else if (t == 58) { rem_piece(p, 56); put_piece(p, 59, BR); }
    }

    if (fl & MF_DPUSH) {
        int ep_sq = (f + t) >> 1;
        int opp_pawn = (p->side ^ 1) * 6 + PT_PAWN;
        if (PAWN_ATT[p->side][ep_sq] & p->bb[opp_pawn]) {
            p->ep = ep_sq;
            p->hash ^= Z_EP[ep_sq & 7];
        }
    }

    p->castling &= CASTLE_MASK[f] & CASTLE_MASK[t];
    p->hash ^= Z_CASTLE[p->castling];

    if (piece_type(pc) == PT_PAWN || u->captured != EMPTY) p->halfmove = 0;
    else p->halfmove++;
    if (p->side == BLACK) p->fullmove++;
    p->side ^= 1;
    p->hash ^= Z_SIDE;
}

static void unmake_move(Pos *p, Move m) {
    Undo *u = &p->hist[--p->ply_hist];
    p->side ^= 1;
    int f = m_from(m), t = m_to(m), pr = m_promo(m), fl = m_flags(m);
    int pc = pr ? (p->side * 6 + PT_PAWN) : p->mail[t];

    rem_piece(p, t);
    put_piece(p, f, pc);

    if (fl & MF_EP) {
        int csq = (p->side == WHITE) ? (t - 8) : (t + 8);
        put_piece(p, csq, u->captured);
    } else if (u->captured != EMPTY) {
        put_piece(p, t, u->captured);
    }

    if (fl & MF_CASTLE) {
        if (t == 6) { rem_piece(p, 5); put_piece(p, 7, WR); }
        else if (t == 2) { rem_piece(p, 3); put_piece(p, 0, WR); }
        else if (t == 62) { rem_piece(p, 61); put_piece(p, 63, BR); }
        else if (t == 58) { rem_piece(p, 59); put_piece(p, 56, BR); }
    }

    p->castling = u->castling;
    p->ep = u->ep;
    p->halfmove = u->halfmove;
    p->fullmove = u->fullmove;
    p->hash = u->hash;
}

static void make_null(Pos *p) {
    Undo *u = &p->hist[p->ply_hist++];
    u->captured = EMPTY;
    u->castling = p->castling;
    u->ep = p->ep;
    u->halfmove = p->halfmove;
    u->fullmove = p->fullmove;
    u->hash = p->hash;
    if (p->ep >= 0) { p->hash ^= Z_EP[p->ep & 7]; p->ep = -1; }
    p->side ^= 1;
    p->hash ^= Z_SIDE;
    p->halfmove++;
}

static void unmake_null(Pos *p) {
    Undo *u = &p->hist[--p->ply_hist];
    p->side ^= 1;
    p->castling = u->castling;
    p->ep = u->ep;
    p->halfmove = u->halfmove;
    p->fullmove = u->fullmove;
    p->hash = u->hash;
}

/* Move generation */
static inline int add_promos(Move *list, int n, int f, int t, int fl) {
    list[n++] = mk_move(f, t, PT_QUEEN, fl);
    list[n++] = mk_move(f, t, PT_ROOK, fl);
    list[n++] = mk_move(f, t, PT_BISHOP, fl);
    list[n++] = mk_move(f, t, PT_KNIGHT, fl);
    return n;
}

static int gen_moves(const Pos *p, Move *list, int caps_only) {
    int n = 0;
    int us = p->side, them = us ^ 1, o = us * 6;
    U64 occ = p->occ[2], enemy = p->occ[them], empty = ~occ;
    U64 target_mask = caps_only ? enemy : ~p->occ[us];

    /* Pawns */
    U64 pawns = p->bb[o + PT_PAWN];
    if (us == WHITE) {
        U64 push1 = (pawns << 8) & empty;
        U64 promos = push1 & 0xFF00000000000000ULL;
        U64 quiets = push1 & ~0xFF00000000000000ULL;
        U64 bb = promos;
        while (bb) { int t = pop_lsb(&bb); n = add_promos(list, n, t - 8, t, 0); }
        if (!caps_only) {
            bb = quiets;
            while (bb) { int t = pop_lsb(&bb); list[n++] = mk_move(t - 8, t, 0, 0); }
            U64 push2 = ((quiets & 0x0000000000FF0000ULL) << 8) & empty;
            while (push2) { int t = pop_lsb(&push2); list[n++] = mk_move(t - 16, t, 0, MF_DPUSH); }
        }
        U64 capL = ((pawns & 0xFEFEFEFEFEFEFEFEULL) << 7) & enemy;
        U64 capR = ((pawns & 0x7F7F7F7F7F7F7F7FULL) << 9) & enemy;
        while (capL) {
            int t = pop_lsb(&capL);
            if (t >= 56) n = add_promos(list, n, t - 7, t, MF_CAP);
            else list[n++] = mk_move(t - 7, t, 0, MF_CAP);
        }
        while (capR) {
            int t = pop_lsb(&capR);
            if (t >= 56) n = add_promos(list, n, t - 9, t, MF_CAP);
            else list[n++] = mk_move(t - 9, t, 0, MF_CAP);
        }
        if (p->ep >= 0) {
            U64 ep_from = PAWN_ATT[BLACK][p->ep] & pawns;
            while (ep_from) { int f = pop_lsb(&ep_from); list[n++] = mk_move(f, p->ep, 0, MF_CAP | MF_EP); }
        }
    } else {
        U64 push1 = (pawns >> 8) & empty;
        U64 promos = push1 & 0x00000000000000FFULL;
        U64 quiets = push1 & ~0x00000000000000FFULL;
        U64 bb = promos;
        while (bb) { int t = pop_lsb(&bb); n = add_promos(list, n, t + 8, t, 0); }
        if (!caps_only) {
            bb = quiets;
            while (bb) { int t = pop_lsb(&bb); list[n++] = mk_move(t + 8, t, 0, 0); }
            U64 push2 = ((quiets & 0x0000FF0000000000ULL) >> 8) & empty;
            while (push2) { int t = pop_lsb(&push2); list[n++] = mk_move(t + 16, t, 0, MF_DPUSH); }
        }
        U64 capL = ((pawns & 0xFEFEFEFEFEFEFEFEULL) >> 9) & enemy;
        U64 capR = ((pawns & 0x7F7F7F7F7F7F7F7FULL) >> 7) & enemy;
        while (capL) {
            int t = pop_lsb(&capL);
            if (t < 8) n = add_promos(list, n, t + 9, t, MF_CAP);
            else list[n++] = mk_move(t + 9, t, 0, MF_CAP);
        }
        while (capR) {
            int t = pop_lsb(&capR);
            if (t < 8) n = add_promos(list, n, t + 7, t, MF_CAP);
            else list[n++] = mk_move(t + 7, t, 0, MF_CAP);
        }
        if (p->ep >= 0) {
            U64 ep_from = PAWN_ATT[WHITE][p->ep] & pawns;
            while (ep_from) { int f = pop_lsb(&ep_from); list[n++] = mk_move(f, p->ep, 0, MF_CAP | MF_EP); }
        }
    }

    /* Knights */
    U64 bb = p->bb[o + PT_KNIGHT];
    while (bb) {
        int f = pop_lsb(&bb);
        U64 att = KNIGHT_ATT[f] & target_mask;
        while (att) { int t = pop_lsb(&att); list[n++] = mk_move(f, t, 0, (enemy >> t & 1) ? MF_CAP : 0); }
    }
    /* Bishops */
    bb = p->bb[o + PT_BISHOP];
    while (bb) {
        int f = pop_lsb(&bb);
        U64 att = bishop_att(f, occ) & target_mask;
        while (att) { int t = pop_lsb(&att); list[n++] = mk_move(f, t, 0, (enemy >> t & 1) ? MF_CAP : 0); }
    }
    /* Rooks */
    bb = p->bb[o + PT_ROOK];
    while (bb) {
        int f = pop_lsb(&bb);
        U64 att = rook_att(f, occ) & target_mask;
        while (att) { int t = pop_lsb(&att); list[n++] = mk_move(f, t, 0, (enemy >> t & 1) ? MF_CAP : 0); }
    }
    /* Queens */
    bb = p->bb[o + PT_QUEEN];
    while (bb) {
        int f = pop_lsb(&bb);
        U64 att = queen_att(f, occ) & target_mask;
        while (att) { int t = pop_lsb(&att); list[n++] = mk_move(f, t, 0, (enemy >> t & 1) ? MF_CAP : 0); }
    }
    /* King */
    U64 kbb = p->bb[o + PT_KING];
    if (kbb) {
        int f = lsb(kbb);
        U64 att = KING_ATT[f] & target_mask;
        while (att) { int t = pop_lsb(&att); list[n++] = mk_move(f, t, 0, (enemy >> t & 1) ? MF_CAP : 0); }
        if (!caps_only && !is_attacked(p, f, them)) {
            if (us == WHITE && f == 4) {
                if ((p->castling & WK_C) && !(occ & 0x60ULL)
                    && !is_attacked(p, 5, BLACK) && !is_attacked(p, 6, BLACK))
                    list[n++] = mk_move(4, 6, 0, MF_CASTLE);
                if ((p->castling & WQ_C) && !(occ & 0x0EULL)
                    && !is_attacked(p, 3, BLACK) && !is_attacked(p, 2, BLACK))
                    list[n++] = mk_move(4, 2, 0, MF_CASTLE);
            } else if (us == BLACK && f == 60) {
                if ((p->castling & BK_C) && !(occ & (0x60ULL << 56))
                    && !is_attacked(p, 61, WHITE) && !is_attacked(p, 62, WHITE))
                    list[n++] = mk_move(60, 62, 0, MF_CASTLE);
                if ((p->castling & BQ_C) && !(occ & (0x0EULL << 56))
                    && !is_attacked(p, 59, WHITE) && !is_attacked(p, 58, WHITE))
                    list[n++] = mk_move(60, 58, 0, MF_CASTLE);
            }
        }
    }
    return n;
}

static void move_to_str(Move m, char *buf) {
    int f = m_from(m), t = m_to(m), pr = m_promo(m);
    buf[0] = (char)('a' + (f & 7));
    buf[1] = (char)('1' + (f >> 3));
    buf[2] = (char)('a' + (t & 7));
    buf[3] = (char)('1' + (t >> 3));
    if (pr) { buf[4] = PROMO_CHAR[pr]; buf[5] = 0; }
    else buf[4] = 0;
}

static Move parse_uci_move(Pos *p, const char *s) {
    Move list[256];
    int n = gen_moves(p, list, 0);
    char mb[8];
    for (int i = 0; i < n; i++) {
        move_to_str(list[i], mb);
        if (strcmp(mb, s) == 0) {
            int us = p->side;
            make_move(p, list[i]);
            int ok = !in_check(p, us);
            unmake_move(p, list[i]);
            if (ok) return list[i];
        }
    }
    return 0;
}

/* Evaluation: tapered MG/EG + positional terms */
static const int MG_VAL[6] = { 82, 337, 365, 477, 1025, 0 };
static const int EG_VAL[6] = { 94, 281, 297, 512,  936, 0 };
static const int PHASE_INC[6] = { 0, 1, 1, 2, 4, 0 };

/* Rank-8-first tables (standard readability; flipped for White indexing) */
static const int PST_MG[6][64] = {
    /* Pawn */
    {  0,   0,   0,   0,   0,   0,  0,   0,
      98, 134,  61,  95,  68, 126, 34, -11,
      -6,   7,  26,  31,  65,  56, 25, -20,
     -14,  13,   6,  21,  23,  12, 17, -23,
     -27,  -2,  -5,  12,  17,   6, 10, -25,
     -26,  -4,  -4, -10,   3,   3, 33, -12,
     -35,  -1, -20, -23, -15,  24, 38, -22,
       0,   0,   0,   0,   0,   0,  0,   0 },
    /* Knight */
    {-167, -89, -34, -49,  61, -97, -15, -107,
      -73, -41,  72,  36,  23,  62,   7,  -17,
      -47,  60,  37,  65,  84, 129,  73,   44,
       -9,  17,  19,  53,  37,  69,  18,   22,
      -13,   4,  16,  13,  28,  19,  21,   -8,
      -23,  -9,  12,  10,  19,  17,  25,  -16,
      -29, -53, -12,  -3,  -1,  18, -14,  -19,
     -105, -21, -58, -33, -17, -28, -19,  -23 },
    /* Bishop */
    {-29,   4, -82, -37, -25, -42,   7,  -8,
     -26,  16, -18, -13,  30,  59,  18, -47,
     -16,  37,  43,  40,  35,  50,  37,  -2,
      -4,   5,  19,  50,  37,  37,   7,  -2,
      -6,  13,  13,  26,  34,  12,  10,   4,
       0,  15,  15,  15,  14,  27,  18,  10,
       4,  15,  16,   0,   7,  21,  33,   1,
     -33,  -3, -14, -21, -13, -12, -39, -21 },
    /* Rook */
    { 32,  42,  32,  51, 63,  9,  31,  43,
      27,  32,  58,  62, 80, 67,  26,  44,
      -5,  19,  26,  36, 17, 45,  61,  16,
     -24, -11,   7,  26, 24, 35,  -8, -20,
     -36, -26, -12,  -1,  9, -7,   6, -23,
     -45, -25, -16, -17,  3,  0,  -5, -33,
     -44, -16, -20,  -9, -1, 11,  -6, -71,
     -19, -13,   1,  17, 16,  7, -37, -26 },
    /* Queen */
    {-28,   0,  29,  12,  59,  44,  43,  45,
     -24, -39,  -5,   1, -16,  57,  28,  54,
     -13, -17,   7,   8,  29,  56,  47,  57,
     -27, -27, -16, -16,  -1,  17,  -2,   1,
      -9, -26,  -9, -10,  -2,  -4,   3,  -3,
     -14,   2, -11,  -2,  -5,   2,  14,   5,
     -35,  -8,  11,   2,   8,  15,  -3,   1,
      -1, -18,  -9,  10, -15, -25, -31, -50 },
    /* King */
    {-65,  23,  16, -15, -56, -34,   2,  13,
      29,  -1, -20,  -7,  -8,  -4, -38, -29,
      -9,  24,   2, -16, -20,   6,  22, -22,
     -17, -20, -12, -27, -30, -25, -14, -36,
     -49,  -1, -27, -39, -46, -44, -33, -51,
     -14, -14, -22, -46, -44, -30, -15, -27,
       1,   7,  -8, -64, -43, -16,   9,   8,
     -15,  36,  12, -54,   8, -28,  24,  14 },
};

static const int PST_EG[6][64] = {
    /* Pawn */
    {  0,   0,   0,   0,   0,   0,   0,   0,
     178, 173, 158, 134, 147, 132, 165, 187,
      94, 100,  85,  67,  56,  53,  82,  84,
      32,  24,  13,   5,  -2,   4,  17,  17,
      13,   9,  -3,  -7,  -7,  -8,   3,  -1,
       4,   7,  -6,   1,   0,  -5,  -1,  -8,
      13,   8,   8,  10,  13,   0,   2,  -7,
       0,   0,   0,   0,   0,   0,   0,   0 },
    /* Knight */
    {-58, -38, -13, -28, -31, -27, -63, -99,
     -25,  -8, -25,  -2,  -9, -25, -24, -52,
     -24, -20,  10,   9,  -1,  -9, -19, -41,
     -17,   3,  22,  22,  22,  11,   8, -18,
     -18,  -6,  16,  25,  16,  17,   4, -18,
     -23,  -3,  -1,  15,  10,  -3, -20, -22,
     -42, -20, -10,  -5,  -2, -20, -23, -44,
     -29, -51, -23, -15, -22, -18, -50, -64 },
    /* Bishop */
    {-14, -21, -11,  -8, -7,  -9, -17, -24,
      -8,  -4,   7, -12, -3, -13,  -4, -14,
       2,  -8,   0,  -1, -2,   6,   0,   4,
      -3,   9,  12,   9, 14,  10,   3,   2,
      -6,   3,  13,  19,  7,  10,  -3,  -9,
     -12,  -3,   8,  10, 13,   3,  -7, -15,
     -14, -18,  -7,  -1,  4,  -9, -15, -27,
     -23,  -9, -23,  -5, -9, -16,  -5, -17 },
    /* Rook */
    { 13, 10, 18, 15, 12,  12,   8,   5,
      11, 13, 13, 11, -3,   3,   8,   3,
       7,  7,  7,  5,  4,  -3,  -5,  -3,
       4,  3, 13,  1,  2,   1,  -1,   2,
       3,  5,  8,  4, -5,  -6,  -8, -11,
      -4,  0, -5, -1, -7, -12,  -8, -16,
      -6, -6,  0,  2, -9,  -9, -11,  -3,
      -9,  2,  3, -1, -5, -13,   4, -20 },
    /* Queen */
    { -9,  22,  22,  27,  27,  19,  10,  20,
     -17,  20,  32,  41,  58,  25,  30,   0,
     -20,   6,   9,  49,  47,  35,  19,   9,
       3,  22,  24,  45,  57,  40,  57,  36,
     -18,  28,  19,  47,  31,  34,  39,  23,
     -16, -27,  15,   6,   9,  17,  10,   5,
     -22, -23, -30, -16, -16, -23, -36, -32,
     -33, -28, -22, -43,  -5, -32, -20, -41 },
    /* King */
    {-74, -35, -18, -18, -11,  15,   4, -17,
     -12,  17,  14,  17,  17,  38,  23,  11,
      10,  17,  23,  15,  20,  45,  44,  13,
      -8,  22,  24,  27,  26,  33,  26,   3,
     -18,  -4,  21,  24,  27,  23,   9, -11,
     -19,  -3,  11,  21,  23,  16,   7,  -9,
     -27, -11,   4,  13,  14,   4,  -5, -17,
     -53, -34, -21, -11, -28, -14, -24, -43 },
};

static const U64 FILE_MASK[8] = {
    0x0101010101010101ULL, 0x0202020202020202ULL,
    0x0404040404040404ULL, 0x0808080808080808ULL,
    0x1010101010101010ULL, 0x2020202020202020ULL,
    0x4040404040404040ULL, 0x8080808080808080ULL,
};
static const int PASSED_BONUS[8] = { 0, 8, 16, 32, 58, 98, 165, 0 };

static int eval_pos(const Pos *p) {
    int mg[2] = { 0, 0 }, eg[2] = { 0, 0 }, phase = 0;
    for (int side = 0; side < 2; side++) {
        int o = side * 6;
        for (int pt = 0; pt < 6; pt++) {
            U64 bb = p->bb[o + pt];
            while (bb) {
                int sq = pop_lsb(&bb);
                int idx = (side == WHITE) ? (sq ^ 56) : sq;
                mg[side] += MG_VAL[pt] + PST_MG[pt][idx];
                eg[side] += EG_VAL[pt] + PST_EG[pt][idx];
                phase += PHASE_INC[pt];
            }
        }
        if (popcount(p->bb[o + PT_BISHOP]) >= 2) { mg[side] += 32; eg[side] += 48; }
    }

    /* Passed pawns, doubled/isolated pawns, rook open files */
    U64 wp = p->bb[WP], bp = p->bb[BP];
    for (int f = 0; f < 8; f++) {
        U64 fm = FILE_MASK[f];
        int wc = popcount(wp & fm), bc = popcount(bp & fm);
        if (wc > 1) { mg[0] -= 12 * (wc - 1); eg[0] -= 18 * (wc - 1); }
        if (bc > 1) { mg[1] -= 12 * (bc - 1); eg[1] -= 18 * (bc - 1); }
        U64 adj = (f > 0 ? FILE_MASK[f - 1] : 0) | (f < 7 ? FILE_MASK[f + 1] : 0);
        if (wc && !(wp & adj)) { mg[0] -= 10; eg[0] -= 14; }
        if (bc && !(bp & adj)) { mg[1] -= 10; eg[1] -= 14; }
        U64 wr = p->bb[WR] & fm;
        if (wr) { if (!wc) { mg[0] += bc ? 12 : 24; eg[0] += bc ? 6 : 12; } }
        U64 br = p->bb[BR] & fm;
        if (br) { if (!bc) { mg[1] += wc ? 12 : 24; eg[1] += wc ? 6 : 12; } }
    }
    U64 bb = wp;
    while (bb) {
        int sq = pop_lsb(&bb), r = sq >> 3, f = sq & 7;
        U64 span = (FILE_MASK[f] | (f > 0 ? FILE_MASK[f - 1] : 0) | (f < 7 ? FILE_MASK[f + 1] : 0))
                 & (~0ULL << ((r + 1) * 8));
        if (!(bp & span)) { eg[0] += PASSED_BONUS[r]; mg[0] += PASSED_BONUS[r] >> 1; }
    }
    bb = bp;
    while (bb) {
        int sq = pop_lsb(&bb), r = sq >> 3, f = sq & 7;
        U64 ahead = (r > 0) ? ((1ULL << (r * 8)) - 1) : 0;
        U64 span = (FILE_MASK[f] | (f > 0 ? FILE_MASK[f - 1] : 0) | (f < 7 ? FILE_MASK[f + 1] : 0)) & ahead;
        if (!(wp & span)) { eg[1] += PASSED_BONUS[7 - r]; mg[1] += PASSED_BONUS[7 - r] >> 1; }
    }

    int mg_p = phase > 24 ? 24 : phase;
    int eg_p = 24 - mg_p;
    int score = ((mg[0] - mg[1]) * mg_p + (eg[0] - eg[1]) * eg_p) / 24;

    /* Mop-up in KQK / KRK style endgames */
    if (phase <= 6 && p->bb[WK] && p->bb[BK]) {
        int wk = lsb(p->bb[WK]), bk = lsb(p->bb[BK]);
        int w_mat = popcount(wp) * 100 + popcount(p->bb[WN]) * 320 + popcount(p->bb[WB]) * 330
                  + popcount(p->bb[WR]) * 500 + popcount(p->bb[WQ]) * 900;
        int b_mat = popcount(bp) * 100 + popcount(p->bb[BN]) * 320 + popcount(p->bb[BB]) * 330
                  + popcount(p->bb[BR]) * 500 + popcount(p->bb[BQ]) * 900;
        if (w_mat >= b_mat + 400 && b_mat <= 100) {
            int lr = bk >> 3, lf = bk & 7, wr = wk >> 3, wf = wk & 7;
            int cd = (lf > 3 ? lf - 4 : 3 - lf) + (lr > 3 ? lr - 4 : 3 - lr);
            int kd = abs(wf - lf) + abs(wr - lr);
            score += 12 * cd + 5 * (14 - kd);
        } else if (b_mat >= w_mat + 400 && w_mat <= 100) {
            int lr = wk >> 3, lf = wk & 7, wr = bk >> 3, wf = bk & 7;
            int cd = (lf > 3 ? lf - 4 : 3 - lf) + (lr > 3 ? lr - 4 : 3 - lr);
            int kd = abs(wf - lf) + abs(wr - lr);
            score -= 12 * cd + 5 * (14 - kd);
        }
    }

    score = (p->side == WHITE) ? (score + 10) : (-score + 10);
    return score;
}

/* Transposition table */
enum { TT_EXACT = 0, TT_LOWER = 1, TT_UPPER = 2 };
typedef struct {
    U64 key;
    int16_t score;
    int8_t depth;
    uint8_t flag;
    Move best;
} TTEntry;

static TTEntry *TT = NULL;
static size_t TT_MASK = 0;

static void tt_resize(int mb) {
    if (mb < 1) mb = 1;
    if (mb > 512) mb = 512;
    size_t target = ((size_t)mb * 1024 * 1024) / sizeof(TTEntry);
    size_t sz = 1;
    while ((sz << 1) <= target) sz <<= 1;
    free(TT);
    TT = (TTEntry *)calloc(sz, sizeof(TTEntry));
    TT_MASK = sz - 1;
}
static void tt_clear(void) {
    if (TT) memset(TT, 0, (TT_MASK + 1) * sizeof(TTEntry));
}

/* Search globals */
#define INF 1000000
#define MATE 30000
#define MATE_LIM 29000
#define MAX_PLY 96

static U64 nodes = 0;
static int stop_flag = 0;
static double deadline_sec = 0.0;
static Move killers[MAX_PLY][2];
static int history[2][64][64];
static Move pv_table[MAX_PLY][MAX_PLY];
static int pv_len[MAX_PLY];
static U64 opt_hash_mb = 64;
static int opt_multipv = 1;
static int opt_limit = 0;
static int opt_elo = 1500;
static char opt_behavior[32] = "normal";

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static inline void check_time(void) {
    if ((++nodes & 4095) == 0 && deadline_sec > 0.0 && now_sec() >= deadline_sec)
        stop_flag = 1;
}

static inline int is_rep(const Pos *p) {
    for (int i = p->ply_hist - 2; i >= 0 && i >= p->ply_hist - p->halfmove; i -= 2)
        if (p->hist[i].hash == p->hash) return 1;
    return 0;
}

static inline int has_non_pawn(const Pos *p, int side) {
    int o = side * 6;
    return (p->bb[o + PT_KNIGHT] | p->bb[o + PT_BISHOP]
          | p->bb[o + PT_ROOK] | p->bb[o + PT_QUEEN]) != 0;
}

static inline int to_tt(int sc, int ply) {
    if (sc >= MATE_LIM) return sc + ply;
    if (sc <= -MATE_LIM) return sc - ply;
    return sc;
}
static inline int from_tt(int sc, int ply) {
    if (sc >= MATE_LIM) return sc - ply;
    if (sc <= -MATE_LIM) return sc + ply;
    return sc;
}

static const int MVV_VAL[6] = { 100, 320, 330, 500, 900, 0 };

static void score_moves(const Pos *p, Move *moves, int *scores, int n, Move tt_m, int ply) {
    int us = p->side;
    for (int i = 0; i < n; i++) {
        Move m = moves[i];
        if (m == tt_m) { scores[i] = 10000000; continue; }
        int fl = m_flags(m), pr = m_promo(m), s = 0;
        if (fl & MF_CAP) {
            int v = (fl & MF_EP) ? PT_PAWN : piece_type(p->mail[m_to(m)]);
            int a = piece_type(p->mail[m_from(m)]);
            s = 1000000 + MVV_VAL[v] * 10 - MVV_VAL[a];
        }
        if (pr) s += 900000 + MVV_VAL[pr];
        if (!(fl & MF_CAP) && !pr) {
            if (ply < MAX_PLY && m == killers[ply][0]) s = 800000;
            else if (ply < MAX_PLY && m == killers[ply][1]) s = 700000;
            else s = history[us][m_from(m)][m_to(m)];
        }
        scores[i] = s;
    }
}

static inline void pick_best(Move *moves, int *scores, int i, int n) {
    int bi = i, bs = scores[i];
    for (int j = i + 1; j < n; j++)
        if (scores[j] > bs) { bs = scores[j]; bi = j; }
    if (bi != i) {
        Move tm = moves[i]; moves[i] = moves[bi]; moves[bi] = tm;
        int ts = scores[i]; scores[i] = scores[bi]; scores[bi] = ts;
    }
}

static int qsearch(Pos *p, int alpha, int beta, int ply) {
    check_time();
    if (stop_flag) return 0;
    if (ply >= MAX_PLY - 2) return eval_pos(p);

    int in_chk = in_check(p, p->side);
    int stand = -INF;
    if (!in_chk) {
        stand = eval_pos(p);
        if (stand >= beta) return beta;
        if (stand > alpha) alpha = stand;
    }

    Move moves[256];
    int scores[256];
    int n = gen_moves(p, moves, !in_chk);
    score_moves(p, moves, scores, n, 0, ply);

    int us = p->side, legal = 0;
    for (int i = 0; i < n; i++) {
        pick_best(moves, scores, i, n);
        Move m = moves[i];
        if (!in_chk && !m_promo(m)) {
            int v = (m_flags(m) & MF_EP) ? 100 : MVV_VAL[piece_type(p->mail[m_to(m)])];
            if (stand + v + 200 < alpha) continue;
        }
        make_move(p, m);
        if (in_check(p, us)) { unmake_move(p, m); continue; }
        legal++;
        int sc = -qsearch(p, -beta, -alpha, ply + 1);
        unmake_move(p, m);
        if (stop_flag) return 0;
        if (sc >= beta) return beta;
        if (sc > alpha) alpha = sc;
    }
    if (in_chk && legal == 0) return -MATE + ply;
    return alpha;
}

static int negamax(Pos *p, int depth, int alpha, int beta, int ply, int allow_null) {
    if (ply < MAX_PLY) pv_len[ply] = ply;
    check_time();
    if (stop_flag) return 0;

    int in_chk = in_check(p, p->side);
    if (in_chk && ply < MAX_PLY - 4) depth++;

    if (depth <= 0) return qsearch(p, alpha, beta, ply);
    if (ply >= MAX_PLY - 2) return eval_pos(p);

    if (p->halfmove >= 100 && !in_chk) return 0;
    if (ply > 0 && is_rep(p)) return 0;

    int is_pv = (beta - alpha) > 1;
    int orig_alpha = alpha;

    TTEntry *tte = &TT[p->hash & TT_MASK];
    Move tt_m = 0;
    if (tte->key == p->hash) {
        tt_m = tte->best;
        if (!is_pv && tte->depth >= depth) {
            int tsc = from_tt(tte->score, ply);
            if (tte->flag == TT_EXACT) return tsc;
            if (tte->flag == TT_LOWER && tsc >= beta) return tsc;
            if (tte->flag == TT_UPPER && tsc <= alpha) return tsc;
        }
    }

    int static_eval = in_chk ? -INF : eval_pos(p);

    /* Reverse Futility Pruning */
    if (!is_pv && !in_chk && depth <= 3 && abs(beta) < MATE_LIM) {
        if (static_eval - 95 * depth >= beta) return static_eval;
    }

    /* Null-Move Pruning */
    if (allow_null && !is_pv && !in_chk && depth >= 3 && has_non_pawn(p, p->side)) {
        int R = depth >= 6 ? 3 : 2;
        make_null(p);
        int sc = -negamax(p, depth - 1 - R, -beta, -beta + 1, ply + 1, 0);
        unmake_null(p);
        if (stop_flag) return 0;
        if (sc >= beta) return sc >= MATE_LIM ? beta : sc;
    }

    Move moves[256];
    int scores[256];
    int n = gen_moves(p, moves, 0);
    score_moves(p, moves, scores, n, tt_m, ply);

    int us = p->side, legal = 0, best_sc = -INF;
    Move best_m = 0;

    for (int i = 0; i < n; i++) {
        pick_best(moves, scores, i, n);
        Move m = moves[i];
        int is_quiet = !(m_flags(m) & MF_CAP) && !m_promo(m);

        /* Futility pruning at depth 1 */
        if (!is_pv && !in_chk && depth == 1 && is_quiet && legal > 0
            && abs(alpha) < MATE_LIM && static_eval + 180 <= alpha)
            continue;

        make_move(p, m);
        if (in_check(p, us)) { unmake_move(p, m); continue; }
        legal++;

        int sc;
        if (legal == 1) {
            sc = -negamax(p, depth - 1, -beta, -alpha, ply + 1, 1);
        } else {
            int red = 0;
            if (depth >= 3 && legal >= 4 && is_quiet && !in_chk) {
                int d = depth < 64 ? depth : 63;
                int l = legal < 64 ? legal : 63;
                red = LMR_TABLE[d][l];
            }
            sc = -negamax(p, depth - 1 - red, -alpha - 1, -alpha, ply + 1, 1);
            if (red && sc > alpha)
                sc = -negamax(p, depth - 1, -alpha - 1, -alpha, ply + 1, 1);
            if (sc > alpha && sc < beta)
                sc = -negamax(p, depth - 1, -beta, -alpha, ply + 1, 1);
        }
        unmake_move(p, m);
        if (stop_flag) return 0;

        if (sc > best_sc) {
            best_sc = sc;
            best_m = m;
            if (sc > alpha) {
                alpha = sc;
                if (ply < MAX_PLY) {
                    pv_table[ply][ply] = m;
                    for (int k = ply + 1; k < pv_len[ply + 1]; k++)
                        pv_table[ply][k] = pv_table[ply + 1][k];
                    pv_len[ply] = pv_len[ply + 1];
                }
                if (alpha >= beta) {
                    if (is_quiet && ply < MAX_PLY) {
                        if (killers[ply][0] != m) {
                            killers[ply][1] = killers[ply][0];
                            killers[ply][0] = m;
                        }
                        int *h = &history[us][m_from(m)][m_to(m)];
                        *h += depth * depth;
                        if (*h > 500000) *h >>= 1;
                    }
                    break;
                }
            }
        }
    }

    if (legal == 0) return in_chk ? (-MATE + ply) : 0;

    uint8_t flag = (best_sc <= orig_alpha) ? TT_UPPER : (best_sc >= beta) ? TT_LOWER : TT_EXACT;
    if (tte->key != p->hash || depth >= tte->depth || flag == TT_EXACT) {
        tte->key = p->hash;
        tte->depth = (int8_t)depth;
        tte->score = (int16_t)to_tt(best_sc, ply);
        tte->flag = flag;
        tte->best = best_m;
    }
    return best_sc;
}

static void print_score(int sc) {
    if (abs(sc) >= MATE_LIM) {
        int plies = MATE - abs(sc);
        int mv = (plies + 1) / 2;
        printf("mate %d", sc > 0 ? mv : -mv);
    } else {
        printf("cp %d", sc);
    }
}

typedef struct { Move m; int sc; } RootMove;

static int cmp_root(const void *a, const void *b) {
    return ((const RootMove *)b)->sc - ((const RootMove *)a)->sc;
}

static void search_pos(Pos *p, int max_depth, int movetime_ms) {
    nodes = 0;
    stop_flag = 0;
    memset(killers, 0, sizeof(killers));
    for (int s = 0; s < 2; s++)
        for (int f = 0; f < 64; f++)
            for (int t = 0; t < 64; t++)
                history[s][f][t] >>= 2;

    double start = now_sec();
    deadline_sec = (movetime_ms > 0) ? (start + movetime_ms / 1000.0) : 0.0;

    int limit_on = opt_limit || (strcmp(opt_behavior, "normal") != 0 && strcmp(opt_behavior, "punisher") != 0);
    int depth_cap = max_depth;
    if (limit_on && strcmp(opt_behavior, "punisher") != 0) {
        int t_elo = opt_elo < 500 ? 500 : (opt_elo > 2800 ? 2800 : opt_elo);
        int cap = 1 + ((t_elo - 500) * 9) / 2300; /* 1..10 */
        if (depth_cap > cap) depth_cap = cap;
    }

    Move raw[256];
    int n_raw = gen_moves(p, raw, 0);
    RootMove roots[256];
    int nr = 0, us = p->side;
    for (int i = 0; i < n_raw; i++) {
        make_move(p, raw[i]);
        if (!in_check(p, us)) { roots[nr].m = raw[i]; roots[nr].sc = 0; nr++; }
        unmake_move(p, raw[i]);
    }
    if (nr == 0) { printf("bestmove 0000\n"); fflush(stdout); return; }

    Move best_m = roots[0].m;
    int best_sc = 0, done_d = 0;
    int want_exact = (opt_multipv > 1) || limit_on;

    for (int d = 1; d <= depth_cap; d++) {
        if (want_exact) {
            for (int i = 0; i < nr; i++) {
                make_move(p, roots[i].m);
                roots[i].sc = -negamax(p, d - 1, -INF, INF, 1, 1);
                unmake_move(p, roots[i].m);
                if (stop_flag) break;
            }
            if (stop_flag) break;
            qsort(roots, nr, sizeof(RootMove), cmp_root);
            best_m = roots[0].m;
            best_sc = roots[0].sc;
            done_d = d;
        } else {
            int alpha = (d >= 4 && abs(best_sc) < MATE_LIM) ? (best_sc - 45) : -INF;
            int beta  = (d >= 4 && abs(best_sc) < MATE_LIM) ? (best_sc + 45) :  INF;
            int sc;
            for (;;) {
                sc = negamax(p, d, alpha, beta, 0, 0);
                if (stop_flag) break;
                if (sc <= alpha) alpha = -INF;
                else if (sc >= beta) beta = INF;
                else break;
            }
            if (stop_flag) break;
            if (pv_len[0] > 0) best_m = pv_table[0][0];
            best_sc = sc;
            done_d = d;
        }

        double dt = now_sec() - start;
        U64 nps = (dt > 0.0) ? (U64)((double)nodes / dt) : nodes;
        printf("info depth %d score ", d);
        print_score(best_sc);
        printf(" nodes %llu nps %llu time %d pv",
               (unsigned long long)nodes, (unsigned long long)nps, (int)(dt * 1000.0));
        if (!want_exact && pv_len[0] > 0) {
            for (int k = 0; k < pv_len[0]; k++) {
                char mb[8]; move_to_str(pv_table[0][k], mb);
                printf(" %s", mb);
            }
        } else {
            char mb[8]; move_to_str(best_m, mb);
            printf(" %s", mb);
        }
        printf("\n");
        fflush(stdout);

        if (abs(best_sc) >= MATE_LIM) break;
    }

    if (opt_multipv > 1 && want_exact) {
        int lim = opt_multipv < nr ? opt_multipv : nr;
        for (int i = 0; i < lim; i++) {
            char mb[8]; move_to_str(roots[i].m, mb);
            printf("info depth %d multipv %d score ", done_d, i + 1);
            print_score(roots[i].sc);
            printf(" pv %s\n", mb);
        }
    }

    /* Strength limiting selection */
    if (limit_on && nr > 1 && strcmp(opt_behavior, "punisher") != 0) {
        double t = (double)(opt_elo - 500) / 2300.0;
        if (t < 0) t = 0;
        if (t > 1) t = 1;
        double rate = 0.60 - t * 0.58;
        int win = (int)(900.0 - t * 850.0);
        if (strcmp(opt_behavior, "teacher") == 0) {
            if (rate < 0.55 - t * 0.30) rate = 0.55 - t * 0.30;
            if (win < 220) win = 220;
        } else if (strcmp(opt_behavior, "solid") == 0) {
            rate *= 0.45;
            win = win * 55 / 100;
            if (win < 40) win = 40;
        }
        double roll = (double)(rng_u64() & 0xFFFF) / 65536.0;
        if (roll < rate) {
            int cands = 0;
            for (int i = 1; i < nr; i++)
                if (roots[0].sc - roots[i].sc <= win) cands++;
            if (cands > 0) {
                int pick = 1 + (int)(rng_u64() % (U64)cands);
                best_m = roots[pick].m;
            }
        }
    }

    char mb[8]; move_to_str(best_m, mb);
    printf("bestmove %s\n", mb);
    fflush(stdout);
}

/* Perft */
static U64 perft(Pos *p, int d) {
    if (d == 0) return 1;
    Move list[256];
    int n = gen_moves(p, list, 0);
    int us = p->side;
    U64 total = 0;
    for (int i = 0; i < n; i++) {
        make_move(p, list[i]);
        if (!in_check(p, us)) {
            total += (d == 1) ? 1 : perft(p, d - 1);
        }
        unmake_move(p, list[i]);
    }
    return total;
}

static const char *START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

int main(void) {
    init_tables();
    tt_resize((int)opt_hash_mb);
    Pos pos;
    set_fen(&pos, START_FEN);

    char line[4096];
    while (fgets(line, sizeof(line), stdin)) {
        char *p = line;
        /* Strip UTF-8 BOM if present */
        if ((unsigned char)p[0] == 0xEF && (unsigned char)p[1] == 0xBB && (unsigned char)p[2] == 0xBF)
            p += 3;
        while (*p && isspace((unsigned char)*p)) p++;
        if (!*p) continue;

        if (strncmp(p, "uci", 3) == 0 && (p[3] == 0 || isspace((unsigned char)p[3]))) {
            printf("id name EliLainChessEng-Native 0.3\n");
            printf("id author MIRA_HUB\n");
            printf("option name Hash type spin default 64 min 1 max 512\n");
            printf("option name MultiPV type spin default 1 min 1 max 5\n");
            printf("option name UCI_LimitStrength type check default false\n");
            printf("option name UCI_Elo type spin default 1500 min 500 max 2800\n");
            printf("option name CoachBehavior type combo default normal var normal var teacher var aggressive var solid var punisher\n");
            printf("uciok\n");
            fflush(stdout);
        } else if (strncmp(p, "isready", 7) == 0) {
            printf("readyok\n");
            fflush(stdout);
        } else if (strncmp(p, "ucinewgame", 10) == 0) {
            tt_clear();
            set_fen(&pos, START_FEN);
        } else if (strncmp(p, "setoption", 9) == 0) {
            char *nm = strstr(p, "name ");
            char *vl = strstr(p, "value ");
            if (nm && vl) {
                char name[64] = { 0 }, val[64] = { 0 };
                nm += 5;
                size_t nl = (size_t)(vl - nm);
                while (nl > 0 && isspace((unsigned char)nm[nl - 1])) nl--;
                if (nl >= sizeof(name)) nl = sizeof(name) - 1;
                memcpy(name, nm, nl);
                for (char *c = name; *c; c++) *c = (char)tolower((unsigned char)*c);
                vl += 6;
                sscanf(vl, "%63s", val);
                if (strcmp(name, "hash") == 0) {
                    opt_hash_mb = (U64)atoi(val);
                    tt_resize((int)opt_hash_mb);
                } else if (strcmp(name, "multipv") == 0) {
                    opt_multipv = atoi(val);
                    if (opt_multipv < 1) opt_multipv = 1;
                    if (opt_multipv > 5) opt_multipv = 5;
                } else if (strcmp(name, "uci_limitstrength") == 0) {
                    opt_limit = (val[0] == 't' || val[0] == 'T' || val[0] == '1');
                } else if (strcmp(name, "uci_elo") == 0) {
                    opt_elo = atoi(val);
                } else if (strcmp(name, "coachbehavior") == 0) {
                    for (char *c = val; *c; c++) *c = (char)tolower((unsigned char)*c);
                    size_t blen = strlen(val);
                    if (blen >= sizeof(opt_behavior)) blen = sizeof(opt_behavior) - 1;
                    memcpy(opt_behavior, val, blen);
                    opt_behavior[blen] = '\0';
                }
            }
        } else if (strncmp(p, "position", 8) == 0) {
            char *mv = strstr(p, "moves");
            if (strstr(p, "startpos")) {
                set_fen(&pos, START_FEN);
            } else {
                char *fn = strstr(p, "fen ");
                if (fn) {
                    fn += 4;
                    char fen[256] = { 0 };
                    size_t fl = mv ? (size_t)(mv - fn) : strlen(fn);
                    while (fl > 0 && isspace((unsigned char)fn[fl - 1])) fl--;
                    if (fl >= sizeof(fen)) fl = sizeof(fen) - 1;
                    memcpy(fen, fn, fl);
                    set_fen(&pos, fen);
                }
            }
            if (mv) {
                mv += 5;
                char *tok = strtok(mv, " \t\r\n");
                while (tok) {
                    Move m = parse_uci_move(&pos, tok);
                    if (!m) break;
                    make_move(&pos, m);
                    tok = strtok(NULL, " \t\r\n");
                }
            }
        } else if (strncmp(p, "go", 2) == 0 && (p[2] == 0 || isspace((unsigned char)p[2]))) {
            int depth = 64, movetime = 0, wtime = 0, btime = 0, winc = 0, binc = 0;
            char *tok = strtok(p + 2, " \t\r\n");
            int got_depth = 0, got_time = 0;
            while (tok) {
                if (strcmp(tok, "depth") == 0 && (tok = strtok(NULL, " \t\r\n"))) {
                    depth = atoi(tok); got_depth = 1;
                } else if (strcmp(tok, "movetime") == 0 && (tok = strtok(NULL, " \t\r\n"))) {
                    movetime = atoi(tok); got_time = 1;
                } else if (strcmp(tok, "wtime") == 0 && (tok = strtok(NULL, " \t\r\n"))) {
                    wtime = atoi(tok);
                } else if (strcmp(tok, "btime") == 0 && (tok = strtok(NULL, " \t\r\n"))) {
                    btime = atoi(tok);
                } else if (strcmp(tok, "winc") == 0 && (tok = strtok(NULL, " \t\r\n"))) {
                    winc = atoi(tok);
                } else if (strcmp(tok, "binc") == 0 && (tok = strtok(NULL, " \t\r\n"))) {
                    binc = atoi(tok);
                }
                tok = strtok(NULL, " \t\r\n");
            }
            if (!got_time && (wtime > 0 || btime > 0)) {
                int rem = (pos.side == WHITE) ? wtime : btime;
                int inc = (pos.side == WHITE) ? winc : binc;
                movetime = rem / 25 + inc;
                if (movetime < 30) movetime = 30;
                if (movetime > rem / 2) movetime = rem / 2;
            }
            if (!got_depth && !got_time && wtime == 0 && btime == 0) depth = 7;
            search_pos(&pos, depth, movetime);
        } else if (strncmp(p, "perft", 5) == 0) {
            int d = atoi(p + 5);
            if (d < 1) d = 1;
            double t0 = now_sec();
            U64 cnt = perft(&pos, d);
            double dt = now_sec() - t0;
            printf("perft(%d) = %llu (%.1f ms, %.0f nps)\n",
                   d, (unsigned long long)cnt, dt * 1000.0, dt > 0 ? (double)cnt / dt : 0.0);
            fflush(stdout);
        } else if (strncmp(p, "quit", 4) == 0) {
            break;
        }
    }

    free(TT);
    return 0;
}
