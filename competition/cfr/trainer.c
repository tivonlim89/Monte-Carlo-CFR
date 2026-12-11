/* External-sampling MCCFR for heads-up NLHE with the Bazaar round-1 rule.
 *
 * Abstraction (must match competition/cfr/bot_template.py exactly):
 *   card:    per street, a bucket of the player's equity vs a random opponent hand that is
 *            consistent with what the player sees (branch K: one opponent card is known;
 *            branch C (clash): two unknown cards, all three market cards dead).
 *            preflop equity = PR #7 tables (t1 for branch K, t0 for branch C),
 *            postflop = Monte Carlo (river in branch K exact over the unknown card).
 *            Buckets = equal-mass quantiles per (street, branch), thresholds from mode "thr".
 *   betting: slots fold / call(check) / raise small / raise big / all-in.
 *            raise extra = frac * (pot + to_call), preflop fracs 0.75/1.5, postflop 0.5/1.0;
 *            small/big only while raises on this street < MAXR.
 *   infoset: (street, branch, seat, pot class at street start, action sequence on this
 *            street, bucket)  -- imperfect recall over earlier streets.
 * Training runs on all cores (hogwild updates of one shared table).
 *
 *   ./trainer thr  <deals> <threads> <outfile>
 *   ./trainer train <seconds> <threads> <thrfile> <outfile>
 */
#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "tables.h"

#ifndef NB
#define NB 24          /* buckets per street (<= 64) */
#endif
#define NA 5
#define STACK 100
#define SBL 1
#define BBL 2
#define SIMS_FLOP 160
#define SIMS_TURN 160
#define SIMS_RIVC 200

static const double FR_PRE[2] = {0.75, 1.5};
static const double FR_POST[2] = {0.5, 1.0};
static const int MAXR[4] = {3, 2, 2, 2};

/* ---------------- evaluator ---------------- */
static int STRT[8192];
static int st_top(int mask) {
    int m = (mask << 1) | ((mask >> 12) & 1);
    for (int h = 13; h >= 4; h--)
        if (((m >> (h - 4)) & 0x1F) == 0x1F) return h - 1;
    return -1;
}
static inline int topk(int mask, int k, int excl1, int excl2, int *out) {
    int n = 0;
    for (int r = 12; r >= 0 && n < k; r--)
        if ((mask >> r & 1) && r != excl1 && r != excl2) out[n++] = r;
    return n;
}
static inline int enc(int cat, const int *r, int n) {
    int v = cat;
    for (int i = 0; i < 5; i++) v = (v << 4) | (i < n ? r[i] : 0);
    return v;
}
static int eval7(const int *c, int n) {
    int cnt[13] = {0}, sm[4] = {0}, sn[4] = {0};
    for (int i = 0; i < n; i++) {
        cnt[c[i] >> 2]++;
        sm[c[i] & 3] |= 1 << (c[i] >> 2);
        sn[c[i] & 3]++;
    }
    int r[5];
    for (int s = 0; s < 4; s++)
        if (sn[s] >= 5) {
            int t = STRT[sm[s]];
            if (t >= 0) { r[0] = t; return enc(8, r, 1); }
            topk(sm[s], 5, -1, -1, r);
            return enc(5, r, 5);
        }
    int q = -1, t1 = -1, t2 = -1, p1 = -1, p2 = -1;
    for (int k = 12; k >= 0; k--) {
        if (cnt[k] == 4) { if (q < 0) q = k; }
        else if (cnt[k] == 3) { if (t1 < 0) t1 = k; else if (t2 < 0) t2 = k; }
        else if (cnt[k] == 2) { if (p1 < 0) p1 = k; else if (p2 < 0) p2 = k; }
    }
    int all = sm[0] | sm[1] | sm[2] | sm[3];
    if (q >= 0) { r[0] = q; topk(all, 1, q, -1, r + 1); return enc(7, r, 2); }
    if (t1 >= 0 && (t2 >= 0 || p1 >= 0)) {
        r[0] = t1; r[1] = t2 > p1 ? t2 : p1; return enc(6, r, 2);
    }
    int st = STRT[all];
    if (st >= 0) { r[0] = st; return enc(4, r, 1); }
    if (t1 >= 0) { r[0] = t1; topk(all, 2, t1, -1, r + 1); return enc(3, r, 3); }
    if (p2 >= 0) { r[0] = p1; r[1] = p2; topk(all, 1, p1, p2, r + 2); return enc(2, r, 3); }
    if (p1 >= 0) { r[0] = p1; topk(all, 3, p1, -1, r + 1); return enc(1, r, 4); }
    topk(all, 5, -1, -1, r);
    return enc(0, r, 5);
}

/* ---------------- rng ---------------- */
typedef struct { uint64_t s[2]; } Rng;
static inline uint64_t rnext(Rng *g) {
    uint64_t a = g->s[0], b = g->s[1];
    g->s[0] = b; a ^= a << 23; g->s[1] = a ^ b ^ (a >> 17) ^ (b >> 26);
    return g->s[1] + b;
}
static inline int rint_(Rng *g, int n) { return (int)((rnext(g) >> 33) % (uint64_t)n); }
static inline double runif(Rng *g) { return (rnext(g) >> 11) * (1.0 / 9007199254740992.0); }

/* ---------------- equity ---------------- */
/* my[2], board[nb], known (-1 = none), dead[nd] */
static double equity(const int *my, const int *board, int nb, int known, const int *dead, int nd,
                     int sims, Rng *g) {
    int used[52] = {0};
    used[my[0]] = used[my[1]] = 1;
    for (int i = 0; i < nb; i++) used[board[i]] = 1;
    for (int i = 0; i < nd; i++) used[dead[i]] = 1;
    if (known >= 0) used[known] = 1;
    int rest[52], nr = 0;
    for (int c = 0; c < 52; c++) if (!used[c]) rest[nr++] = c;
    int a[7], b[7];
    a[0] = my[0]; a[1] = my[1];
    for (int i = 0; i < nb; i++) a[2 + i] = b[2 + i] = board[i];
    if (known >= 0 && nb == 5) { /* exact */
        int va = eval7(a, 7); double sc = 0;
        b[0] = known;
        for (int i = 0; i < nr; i++) {
            b[1] = rest[i]; int vb = eval7(b, 7);
            sc += va > vb ? 1.0 : (va == vb ? 0.5 : 0.0);
        }
        return sc / nr;
    }
    int nopp = known >= 0 ? 1 : 2, need = nopp + 5 - nb;
    double sc = 0;
    for (int s = 0; s < sims; s++) {
        for (int i = 0; i < need; i++) { /* partial shuffle */
            int j = i + rint_(g, nr - i);
            int t = rest[i]; rest[i] = rest[j]; rest[j] = t;
        }
        int k = 0;
        if (known >= 0) { b[0] = known; b[1] = rest[k++]; }
        else { b[0] = rest[k++]; b[1] = rest[k++]; }
        for (int i = nb; i < 5; i++) { a[2 + i] = b[2 + i] = rest[k++]; }
        int va = eval7(a, 7), vb = eval7(b, 7);
        sc += va > vb ? 1.0 : (va == vb ? 0.5 : 0.0);
    }
    return sc / sims;
}

static inline int hcls(int c1, int c2) { /* index into T0 / T1 */
    int r1 = c1 >> 2, r2 = c2 >> 2, s = (c1 & 3) == (c2 & 3);
    int hi = r1 > r2 ? r1 : r2, lo = r1 > r2 ? r2 : r1;
    if (hi == lo) s = 0;
    return (hi * 13 + lo) * 2 + s;
}

/* ---------------- deals ---------------- */
typedef struct {
    float eq[2][4];
    int bk[2][4];
    int branch;  /* 0 = K (known card), 1 = clash */
    int result;  /* +1 seat 0 wins showdown, -1 seat 1, 0 tie */
} Deal;

static float THR[4][2][NB - 1];

static int greedy_pick(int mine, const int *mk, Rng *g) {
    if (runif(g) < 0.15) return rint_(g, 3);
    int best = 0; float bv = -1;
    for (int i = 0; i < 3; i++) {
        float v = T0[hcls(mine, mk[i])];
        if (v > bv) { bv = v; best = i; }
    }
    return best;
}

static void make_deal(Deal *d, Rng *g) {
    int deck[52];
    for (int i = 0; i < 52; i++) deck[i] = i;
    for (int i = 0; i < 12; i++) { int j = i + rint_(g, 52 - i); int t = deck[i]; deck[i] = deck[j]; deck[j] = t; }
    int h0 = deck[0], h1 = deck[1], mk[3] = {deck[2], deck[3], deck[4]};
    int *board = deck + 5;
    int p0 = greedy_pick(h0, mk, g), p1 = greedy_pick(h1, mk, g);
    int hole[2][2], known[2];
    if (p0 != p1) {
        d->branch = 0;
        hole[0][0] = h0; hole[0][1] = mk[p0]; hole[1][0] = h1; hole[1][1] = mk[p1];
        known[0] = mk[p1]; known[1] = mk[p0];
    } else {
        d->branch = 1;
        hole[0][0] = h0; hole[0][1] = deck[10]; hole[1][0] = h1; hole[1][1] = deck[11];
        known[0] = known[1] = -1;
    }
    for (int p = 0; p < 2; p++) {
        int dead[3], nd = 0;
        if (d->branch == 0) { for (int i = 0; i < 3; i++) if (i != p0 && i != p1) dead[nd++] = mk[i]; }
        else { for (int i = 0; i < 3; i++) dead[nd++] = mk[i]; }
        int hc = hcls(hole[p][0], hole[p][1]);
        d->eq[p][0] = d->branch == 0 ? T1[hc * 13 + (known[p] >> 2)] : T0[hc];
        d->eq[p][1] = equity(hole[p], board, 3, known[p], dead, nd, SIMS_FLOP, g);
        d->eq[p][2] = equity(hole[p], board, 4, known[p], dead, nd, SIMS_TURN, g);
        d->eq[p][3] = equity(hole[p], board, 5, known[p], dead, nd, SIMS_RIVC, g);
    }
    int a[7], b[7];
    a[0] = hole[0][0]; a[1] = hole[0][1]; b[0] = hole[1][0]; b[1] = hole[1][1];
    for (int i = 0; i < 5; i++) a[2 + i] = b[2 + i] = board[i];
    int va = eval7(a, 7), vb = eval7(b, 7);
    d->result = va > vb ? 1 : (va < vb ? -1 : 0);
}

static int bucket_of(float e, int st, int br) {
    int b = 0;
    while (b < NB - 1 && e >= THR[st][br][b]) b++;
    return b;
}

/* ---------------- game ---------------- */
typedef struct {
    int contrib[2], sbet[2];
    int street, p, nr, last_raise;
    int need[2];
    int potcls;
    uint64_t seq; int seqlen;
} St;

static int potclass(int pot) {
    static const int ed[] = {4, 8, 14, 24, 40, 70, 120};
    int k = 0;
    while (k < 7 && pot > ed[k]) k++;
    return k;
}

/* raise-to amount for slot 2/3, or -1 if not available */
static void valid_actions(const St *s, int *mask, int *amt) {
    int p = s->p, o = 1 - p;
    int stk = STACK - s->contrib[p], ostk = STACK - s->contrib[o];
    int tc = s->sbet[o] - s->sbet[p];
    if (tc > stk) tc = stk;
    mask[0] = tc > 0; mask[1] = 1; mask[2] = mask[3] = mask[4] = 0;
    if (stk > tc && ostk > 0) {
        int maxr = s->sbet[p] + stk;
        int lr = s->last_raise > BBL ? s->last_raise : BBL;
        int minr = s->sbet[o] + lr; if (minr > maxr) minr = maxr;
        mask[4] = 1; amt[4] = maxr;
        if (s->nr < MAXR[s->street]) {
            int pot = s->contrib[0] + s->contrib[1];
            const double *fr = s->street == 0 ? FR_PRE : FR_POST;
            for (int k = 0; k < 2; k++) {
                int to = s->sbet[p] + tc + (int)(fr[k] * (pot + tc) + 0.5);
                if (to < minr) to = minr;
                if (to < maxr && (k == 0 || to != amt[2] || !mask[2])) { mask[2 + k] = 1; amt[2 + k] = to; }
            }
            if (mask[2] && mask[3] && amt[3] == amt[2]) mask[3] = 0;
        }
    }
}

static inline uint64_t ikey(const St *s, int branch, int bucket) {
    return ((uint64_t)s->street) | ((uint64_t)branch << 2) | ((uint64_t)s->p << 3) |
           ((uint64_t)s->potcls << 4) | ((uint64_t)s->seqlen << 7) | ((uint64_t)bucket << 12) |
           (s->seq << 18);
}

/* ---------------- table ---------------- */
#define HBITS 23
#define HSIZE (1u << HBITS)
typedef struct { uint64_t key; float reg[NA]; float avg[NA]; } Node;
static Node *TAB;
static Node *lookup(uint64_t key) {
    uint64_t k = key + 1;  /* 0 = empty */
    uint64_t h = (k * 0x9E3779B97F4A7C15ull) >> (64 - HBITS);
    for (;;) {
        uint64_t cur = TAB[h].key;
        if (cur == k) return &TAB[h];
        if (cur == 0) {
            uint64_t prev = __sync_val_compare_and_swap(&TAB[h].key, 0, k);
            if (prev == 0 || prev == k) return &TAB[h];
        }
        h = (h + 1) & (HSIZE - 1);
    }
}

static void apply(St *s, int a, const int *amt) {
    int p = s->p, o = 1 - p;
    int stk = STACK - s->contrib[p];
    int tc = s->sbet[o] - s->sbet[p]; if (tc > stk) tc = stk;
    if (a == 1) { s->contrib[p] += tc; s->sbet[p] += tc; }
    else if (a >= 2) {
        int to = amt[a];
        int inc = to - s->sbet[o];
        if (inc >= s->last_raise) s->last_raise = inc;
        s->contrib[p] += to - s->sbet[p]; s->sbet[p] = to;
        s->nr++; s->need[o] = 1;
    }
    s->need[p] = 0;
    s->seq |= (uint64_t)a << (3 * s->seqlen); s->seqlen++;
    s->p = o;
}

static double walk(St s, int trav, const Deal *d, Rng *g, float wt);

/* advance past players who cannot act; returns 1 if terminal (showdown) */
static double settle(St *s, int trav, const Deal *d, Rng *g, float wt, int *done) {
    for (;;) {
        if (!s->need[0] && !s->need[1]) {
            int allin = (STACK - s->contrib[0] == 0) || (STACK - s->contrib[1] == 0);
            if (s->street == 3 || allin) {
                *done = 1;
                int w = d->result * (trav == 0 ? 1 : -1);
                int m = s->contrib[0] < s->contrib[1] ? s->contrib[0] : s->contrib[1];
                return w * m;
            }
            s->street++; s->sbet[0] = s->sbet[1] = 0; s->nr = 0; s->last_raise = BBL;
            s->need[0] = s->need[1] = 1; s->p = 1; s->seq = 0; s->seqlen = 0;
            s->potcls = potclass(s->contrib[0] + s->contrib[1]);
            continue;
        }
        int p = s->p, o = 1 - p;
        if (!s->need[p]) { s->p = o; continue; }
        int stk = STACK - s->contrib[p], ostk = STACK - s->contrib[o];
        int tc = s->sbet[o] - s->sbet[p];
        if (stk == 0 || (ostk == 0 && tc <= 0)) { s->need[p] = 0; s->p = o; continue; }
        *done = 0; return 0;
    }
}

static double walk(St s, int trav, const Deal *d, Rng *g, float wt) {
    int done;
    double tv = settle(&s, trav, d, g, wt, &done);
    if (done) return tv;
    int p = s.p, mask[NA], amt[NA];
    valid_actions(&s, mask, amt);
    Node *n = lookup(ikey(&s, d->branch, d->bk[p][s.street]));
    double sig[NA], tot = 0;
    for (int a = 0; a < NA; a++) { sig[a] = mask[a] && n->reg[a] > 0 ? n->reg[a] : 0; tot += sig[a]; }
    int nv = 0; for (int a = 0; a < NA; a++) nv += mask[a];
    for (int a = 0; a < NA; a++) sig[a] = mask[a] ? (tot > 0 ? sig[a] / tot : 1.0 / nv) : 0;
    if (p == trav) {
        double u[NA], nu = 0;
        for (int a = 0; a < NA; a++) {
            if (!mask[a]) continue;
            if (a == 0) {
                u[a] = (p == trav ? -1 : 1) * (double)s.contrib[p];
            } else {
                St c = s; apply(&c, a, amt); u[a] = walk(c, trav, d, g, wt);
            }
            nu += sig[a] * u[a];
        }
        for (int a = 0; a < NA; a++)
            if (mask[a]) {
                float r = n->reg[a] + (float)(u[a] - nu);
                n->reg[a] = r < -2e6f ? -2e6f : r;
            }
        return nu;
    } else {
        for (int a = 0; a < NA; a++) if (mask[a]) n->avg[a] += wt * (float)sig[a];
        double x = runif(g), c = 0; int a = 0;
        for (a = 0; a < NA; a++) { if (!mask[a]) continue; c += sig[a]; if (x < c) break; }
        if (a == NA) { for (a = NA - 1; !mask[a]; a--); }
        if (a == 0) return (double)s.contrib[p];  /* opponent folds: trav wins opp's contrib */
        St ch = s; apply(&ch, a, amt);
        return walk(ch, trav, d, g, wt);
    }
}

/* ---------------- drivers ---------------- */
typedef struct { int id; long n; double secs; float *eqs; long iters; } Job;
static volatile long GITER = 0;

static void *thr_job(void *arg) {
    Job *j = arg; Rng g = {{0x1234567ull + j->id * 7919, 0xabcdefull ^ (j->id * 104729ull)}};
    for (int i = 0; i < 20; i++) rnext(&g);
    Deal d;
    for (long i = 0; i < j->n; i++) {
        make_deal(&d, &g);
        for (int p = 0; p < 2; p++)
            for (int st = 0; st < 4; st++) j->eqs[(i * 2 + p) * 5 + st] = d.eq[p][st];
        for (int p = 0; p < 2; p++) j->eqs[(i * 2 + p) * 5 + 4] = (float)d.branch;
    }
    return NULL;
}

static int cmpf(const void *a, const void *b) { float x = *(float *)a, y = *(float *)b; return (x > y) - (x < y); }

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

static void *train_job(void *arg) {
    Job *j = arg; Rng g = {{0x9876543ull + j->id * 31337, 0x13579bdfull ^ (j->id * 7777777ull)}};
    for (int i = 0; i < 20; i++) rnext(&g);
    double t0 = now(); Deal d; long it = 0;
    while (now() - t0 < j->secs) {
        for (int k = 0; k < 64; k++) {
            make_deal(&d, &g);
            for (int p = 0; p < 2; p++)
                for (int st = 0; st < 4; st++) d.bk[p][st] = bucket_of(d.eq[p][st], st, d.branch);
            long gi = __sync_add_and_fetch(&GITER, 1);
            float wt = (float)(gi / 10000 + 1);  /* linear averaging, coarse */
            for (int trav = 0; trav < 2; trav++) {
                St s; memset(&s, 0, sizeof s);
                s.contrib[0] = s.sbet[0] = SBL; s.contrib[1] = s.sbet[1] = BBL;
                s.p = 0; s.last_raise = BBL; s.need[0] = s.need[1] = 1; s.potcls = 0;
                walk(s, trav, &d, &g, wt);
            }
            it++;
        }
    }
    j->iters = it;
    return NULL;
}

int main(int argc, char **argv) {
    for (int m = 0; m < 8192; m++) STRT[m] = st_top(m);
    if (argc >= 5 && !strcmp(argv[1], "thr")) {
        long n = atol(argv[2]); int T = atoi(argv[3]);
        pthread_t th[64]; Job jb[64]; float *eqs = malloc(sizeof(float) * n * 2 * 5);
        long per = n / T;
        for (int t = 0; t < T; t++) { jb[t].id = t; jb[t].n = per; jb[t].eqs = eqs + t * per * 10; pthread_create(&th[t], 0, thr_job, &jb[t]); }
        for (int t = 0; t < T; t++) pthread_join(th[t], 0);
        n = per * T;
        FILE *f = fopen(argv[4], "w");
        float *v = malloc(sizeof(float) * n * 2);
        for (int st = 0; st < 4; st++)
            for (int br = 0; br < 2; br++) {
                long m = 0;
                for (long i = 0; i < n * 2; i++) if ((int)eqs[i * 5 + 4] == br) v[m++] = eqs[i * 5 + st];
                qsort(v, m, sizeof(float), cmpf);
                fprintf(f, "%d %d %ld", st, br, m);
                for (int b = 1; b < NB; b++) fprintf(f, " %.5f", v[(long)((double)b * m / NB)]);
                fprintf(f, "\n");
            }
        fclose(f);
        return 0;
    }
    if (argc >= 6 && !strcmp(argv[1], "train")) {
        double secs = atof(argv[2]); int T = atoi(argv[3]);
        FILE *f = fopen(argv[4], "r");
        for (int k = 0; k < 8; k++) {
            int st, br; long m; if (fscanf(f, "%d %d %ld", &st, &br, &m) != 3) return 1;
            for (int b = 0; b < NB - 1; b++) if (fscanf(f, "%f", &THR[st][br][b]) != 1) return 1;
        }
        fclose(f);
        TAB = calloc(HSIZE, sizeof(Node));
        pthread_t th[64]; Job jb[64];
        for (int t = 0; t < T; t++) { jb[t].id = t; jb[t].secs = secs; pthread_create(&th[t], 0, train_job, &jb[t]); }
        for (int t = 0; t < T; t++) pthread_join(th[t], 0);
        long used = 0;
        FILE *o = fopen(argv[5], "w");
        for (uint64_t h = 0; h < HSIZE; h++) {
            if (!TAB[h].key) continue;
            float s = 0; for (int a = 0; a < NA; a++) s += TAB[h].avg[a];
            if (s <= 0) continue;
            used++;
            fprintf(o, "%llu %.0f", (unsigned long long)(TAB[h].key - 1), s);
            for (int a = 0; a < NA; a++) fprintf(o, " %.4f", TAB[h].avg[a] / s);
            fprintf(o, "\n");
        }
        fclose(o);
        fprintf(stderr, "iterations %ld, infosets %ld\n", GITER, used);
        return 0;
    }
    fprintf(stderr, "usage\n");
    return 1;
}
