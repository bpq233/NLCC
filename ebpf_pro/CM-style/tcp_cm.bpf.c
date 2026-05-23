// tcp_cm.bpf.c
#include "vmlinux.h"

#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_endian.h>

char LICENSE[] SEC("license") = "GPL";

#define DEFAULT_INIT_CWND_PKTS   1000
#define DEFAULT_MIN_CWND_PKTS    100
#define DEFAULT_MAX_CWND_PKTS    1000000

#define DEFAULT_MD_PERCENT       10
#define DEFAULT_AI_PKTS_PER_RTT  100

#define AI_SCALE                 1024
#define DEFAULT_LOSS_INTERVAL_NS 100000000ULL  // 100ms

/*
 * 单次 tcp_rate_gen 更新时，最多增加多少个 packet。
 * 作用：避免 ACK burst 导致 shared_cwnd 一次暴涨。
 */
#define MAX_INC_PKTS_PER_UPDATE  64

struct config {
    __u16 port;

    __u32 init_cwnd_pkts;
    __u32 min_cwnd_pkts;
    __u32 max_cwnd_pkts;

    __u32 md_percent;
    __u32 ai_pkts_per_rtt;
};

struct metrics {
    __u64 total_send_bytes;
    __u64 total_retrans_bytes;

    __u64 send_packet;
    __u64 retrans_packet;

    __u64 total_acked_pkts;
    __u64 total_lost_pkts;

    __u64 rtt_sum_ms;
    __u64 rtt_cnt;
};

struct cm_state {
    /*
     * 跨流共享总窗口，单位 packet。
     * 每次 ACK/loss 在 eBPF 中更新。
     */
    __u64 shared_cwnd_pkts;

    /*
     * 慢启动阈值，单位 packet。
     * shared_cwnd_pkts < shared_ssthresh_pkts: slow start
     * shared_cwnd_pkts >= shared_ssthresh_pkts: congestion avoidance
     */
    __u64 shared_ssthresh_pkts;

    /*
     * additive increase fixed-point 累积器。
     * 只在 congestion avoidance 阶段使用。
     */
    __u64 ack_accum_scaled;

    __u64 total_acked_pkts;
    __u64 total_lost_pkts;
    __u64 loss_events;
    __u64 loss_reduce_events;

    /*
     * SRTT，单位 us。
     */
    __u64 srtt_us;

    __u64 rtt_sum_ms;
    __u64 rtt_cnt;

    __u64 last_loss_ns;
    __u64 last_update_ns;
};

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 1);
    __type(key, __u32);
    __type(value, struct config);
} config_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, 1);
    __type(key, __u32);
    __type(value, struct metrics);
} metrics_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 1);
    __type(key, __u32);
    __type(value, struct cm_state);
} cm_state_map SEC(".maps");

static __always_inline struct config *get_config(void)
{
    __u32 key = 0;
    return bpf_map_lookup_elem(&config_map, &key);
}

static __always_inline struct metrics *get_metrics(void)
{
    __u32 key = 0;
    return bpf_map_lookup_elem(&metrics_map, &key);
}

static __always_inline struct cm_state *get_cm_state(void)
{
    __u32 key = 0;
    return bpf_map_lookup_elem(&cm_state_map, &key);
}

static __always_inline __u32 cfg_or_default(__u32 v, __u32 def)
{
    return v ? v : def;
}

static __always_inline int match_port(struct sock *sk)
{
    struct config *cfg;
    __u16 sport = 0;
    __u16 dport = 0;

    if (!sk)
        return 0;

    cfg = get_config();
    if (!cfg)
        return 0;

    /*
     * port = 0 表示不过滤端口。
     */
    if (cfg->port == 0)
        return 1;

    /*
     * skc_num   = 本地端口，host byte order
     * skc_dport = 对端端口，network byte order
     */
    sport = BPF_CORE_READ(sk, __sk_common.skc_num);
    dport = bpf_ntohs(BPF_CORE_READ(sk, __sk_common.skc_dport));

    if (sport == cfg->port || dport == cfg->port)
        return 1;

    return 0;
}

static __always_inline int before_seq(__u32 seq1, __u32 seq2)
{
    return (__s32)(seq1 - seq2) < 0;
}

static __always_inline void load_cm_params(struct config *cfg,
                                           __u32 *init_cwnd,
                                           __u32 *min_cwnd,
                                           __u32 *max_cwnd,
                                           __u32 *md_percent,
                                           __u32 *ai_pkts_per_rtt)
{
    *init_cwnd = cfg_or_default(cfg->init_cwnd_pkts,
                                DEFAULT_INIT_CWND_PKTS);

    *min_cwnd = cfg_or_default(cfg->min_cwnd_pkts,
                               DEFAULT_MIN_CWND_PKTS);

    *max_cwnd = cfg_or_default(cfg->max_cwnd_pkts,
                               DEFAULT_MAX_CWND_PKTS);

    *md_percent = cfg_or_default(cfg->md_percent,
                                 DEFAULT_MD_PERCENT);

    *ai_pkts_per_rtt = cfg_or_default(cfg->ai_pkts_per_rtt,
                                      DEFAULT_AI_PKTS_PER_RTT);

    /*
     * 强制总窗口最小 100 packets。
     */
    if (*min_cwnd < DEFAULT_MIN_CWND_PKTS)
        *min_cwnd = DEFAULT_MIN_CWND_PKTS;

    if (*max_cwnd < *min_cwnd)
        *max_cwnd = *min_cwnd;

    if (*init_cwnd < *min_cwnd)
        *init_cwnd = *min_cwnd;

    if (*init_cwnd > *max_cwnd)
        *init_cwnd = *max_cwnd;

    if (*md_percent >= 100)
        *md_percent = 99;

    if (*ai_pkts_per_rtt == 0)
        *ai_pkts_per_rtt = 1;
}

static __always_inline void init_cwnd_ssthresh_if_needed(struct cm_state *st,
                                                         __u32 init_cwnd,
                                                         __u32 max_cwnd)
{
    /*
     * 如果 shared_cwnd_pkts 还是 0，就初始化。
     */
    __sync_val_compare_and_swap(&st->shared_cwnd_pkts,
                                0,
                                (__u64)init_cwnd);

    /*
     * 初始 ssthresh 设为 max_cwnd，等价于初始不人为限制 slow start。
     * 第一次 loss 后，ssthresh 会被更新为乘性下降后的窗口。
     */
    __sync_val_compare_and_swap(&st->shared_ssthresh_pkts,
                                0,
                                (__u64)max_cwnd);
}

static __always_inline void update_srtt_atomic(struct cm_state *st,
                                               long rtt_us)
{
    __u64 old_srtt;
    __u64 new_srtt;
    __u64 old_val;
    int i;

    if (rtt_us <= 1000)
        return;

    __sync_fetch_and_add(&st->rtt_sum_ms, (__u64)(rtt_us / 1000));
    __sync_fetch_and_add(&st->rtt_cnt, 1);

    /*
     * SRTT EWMA:
     * srtt = 7/8 * old + 1/8 * sample
     */
#pragma unroll
    for (i = 0; i < 4; i++) {
        old_srtt = st->srtt_us;

        if (old_srtt == 0)
            new_srtt = (__u64)rtt_us;
        else
            new_srtt = (old_srtt * 7 + (__u64)rtt_us) / 8;

        old_val = __sync_val_compare_and_swap(&st->srtt_us,
                                              old_srtt,
                                              new_srtt);

        if (old_val == old_srtt)
            break;
    }
}

static __always_inline void safe_sub_ack_accum(struct cm_state *st,
                                               __u64 sub_val)
{
    __u64 old_acc;
    __u64 new_acc;
    __u64 old_val;
    int i;

#pragma unroll
    for (i = 0; i < 4; i++) {
        old_acc = st->ack_accum_scaled;

        if (old_acc >= sub_val)
            new_acc = old_acc - sub_val;
        else
            new_acc = 0;

        old_val = __sync_val_compare_and_swap(&st->ack_accum_scaled,
                                              old_acc,
                                              new_acc);

        if (old_val == old_acc)
            break;
    }
}

/*
 * ACK/loss 粒度更新共享窗口。
 *
 * 所有 TCP 流共用一个 shared_cwnd：
 *   ACK 且 shared_cwnd < shared_ssthresh -> slow start
 *   ACK 且 shared_cwnd >= shared_ssthresh -> additive increase
 *   loss -> multiplicative decrease，并更新 shared_ssthresh
 */
static __always_inline void cm_update_on_ack_loss_per_ack(__u32 acked_pkts,
                                                          __u32 lost_pkts,
                                                          long rtt_us)
{
    struct config *cfg;
    struct cm_state *st;

    __u32 init_cwnd;
    __u32 min_cwnd;
    __u32 max_cwnd;
    __u32 md_percent;
    __u32 ai_pkts_per_rtt;

    __u64 now_ns;
    __u64 old_cwnd;
    __u64 base_cwnd;
    __u64 old_ssthresh;
    __u64 new_ssthresh;
    __u64 new_cwnd;
    __u64 old_val;

    __u64 old_acc;
    __u64 new_acc;
    __u64 threshold;
    __u64 inc;
    __u64 add_scaled;

    __u64 last_loss_ns;
    __u64 loss_interval_ns;

    int i;

    cfg = get_config();
    st = get_cm_state();

    if (!cfg || !st)
        return;

    load_cm_params(cfg,
                   &init_cwnd,
                   &min_cwnd,
                   &max_cwnd,
                   &md_percent,
                   &ai_pkts_per_rtt);

    init_cwnd_ssthresh_if_needed(st, init_cwnd, max_cwnd);

    now_ns = bpf_ktime_get_ns();

    if (acked_pkts > 0)
        __sync_fetch_and_add(&st->total_acked_pkts, acked_pkts);

    if (lost_pkts > 0)
        __sync_fetch_and_add(&st->total_lost_pkts, lost_pkts);

    update_srtt_atomic(st, rtt_us);

    /*
     * =========================================================
     * Loss 分支：更新 ssthresh + 乘性下降 cwnd
     * =========================================================
     *
     * 逻辑：
     *   ssthresh = max(cwnd * (100 - md_percent) / 100, min_cwnd)
     *   cwnd     = ssthresh
     *
     * 这和经典 TCP 的思想一致：loss 后把 ssthresh 设置为下降后的窗口，
     * 后续 ACK 会从 slow start / congestion avoidance 分界处继续增长。
     */
    if (lost_pkts > 0) {
        __sync_fetch_and_add(&st->loss_events, 1);

        if (st->srtt_us > 0)
            loss_interval_ns = st->srtt_us * 1000;
        else
            loss_interval_ns = DEFAULT_LOSS_INTERVAL_NS;

        last_loss_ns = st->last_loss_ns;

        /*
         * 一个 SRTT 内已经做过乘性下降，就不再重复下降。
         */
        if (last_loss_ns != 0 &&
            now_ns > last_loss_ns &&
            now_ns - last_loss_ns < loss_interval_ns) {
            st->last_update_ns = now_ns;
            return;
        }

#pragma unroll
        for (i = 0; i < 4; i++) {
            old_cwnd = st->shared_cwnd_pkts;

            if (old_cwnd < min_cwnd)
                base_cwnd = min_cwnd;
            else
                base_cwnd = old_cwnd;

            if (base_cwnd > max_cwnd)
                base_cwnd = max_cwnd;

            new_ssthresh = base_cwnd * (100 - md_percent) / 100;

            if (new_ssthresh < min_cwnd)
                new_ssthresh = min_cwnd;

            if (new_ssthresh > max_cwnd)
                new_ssthresh = max_cwnd;

            new_cwnd = new_ssthresh;

            old_val = __sync_val_compare_and_swap(&st->shared_cwnd_pkts,
                                                  old_cwnd,
                                                  new_cwnd);

            if (old_val == old_cwnd) {
                /*
                 * loss 后设置 ssthresh，并清空 ACK 累积器。
                 */
                st->shared_ssthresh_pkts = new_ssthresh;
                st->ack_accum_scaled = 0;
                st->last_loss_ns = now_ns;
                __sync_fetch_and_add(&st->loss_reduce_events, 1);
                break;
            }
        }

        st->last_update_ns = now_ns;
        return;
    }

    /*
     * =========================================================
     * ACK 分支：slow start / congestion avoidance
     * =========================================================
     */
    if (acked_pkts > 0) {
        old_cwnd = st->shared_cwnd_pkts;

        if (old_cwnd < min_cwnd)
            base_cwnd = min_cwnd;
        else
            base_cwnd = old_cwnd;

        if (base_cwnd > max_cwnd)
            base_cwnd = max_cwnd;

        old_ssthresh = st->shared_ssthresh_pkts;

        if (old_ssthresh < min_cwnd)
            old_ssthresh = min_cwnd;

        if (old_ssthresh > max_cwnd)
            old_ssthresh = max_cwnd;

        /*
         * -----------------------------------------------------
         * Slow start:
         *   shared_cwnd += acked_pkts
         *
         * 为了避免 tcp_rate_gen 一次 delivered 很大导致暴涨，
         * 单次最多增加 MAX_INC_PKTS_PER_UPDATE。
         * 并且最多增长到 ssthresh。
         * -----------------------------------------------------
         */
        if (base_cwnd < old_ssthresh) {
            inc = acked_pkts;

            if (inc > MAX_INC_PKTS_PER_UPDATE)
                inc = MAX_INC_PKTS_PER_UPDATE;

            if (base_cwnd + inc > old_ssthresh)
                inc = old_ssthresh - base_cwnd;

            if (inc == 0)
                return;

#pragma unroll
            for (i = 0; i < 4; i++) {
                old_cwnd = st->shared_cwnd_pkts;

                if (old_cwnd < min_cwnd)
                    base_cwnd = min_cwnd;
                else
                    base_cwnd = old_cwnd;

                if (base_cwnd > max_cwnd)
                    base_cwnd = max_cwnd;

                old_ssthresh = st->shared_ssthresh_pkts;

                if (old_ssthresh < min_cwnd)
                    old_ssthresh = min_cwnd;

                if (old_ssthresh > max_cwnd)
                    old_ssthresh = max_cwnd;

                if (base_cwnd >= old_ssthresh)
                    return;

                new_cwnd = base_cwnd + inc;

                if (new_cwnd > old_ssthresh)
                    new_cwnd = old_ssthresh;

                if (new_cwnd > max_cwnd)
                    new_cwnd = max_cwnd;

                old_val = __sync_val_compare_and_swap(&st->shared_cwnd_pkts,
                                                      old_cwnd,
                                                      new_cwnd);

                if (old_val == old_cwnd)
                    break;
            }

            st->last_update_ns = now_ns;
            return;
        }

        /*
         * -----------------------------------------------------
         * Congestion avoidance:
         *
         * 目标：每个 RTT 大约增长 ai_pkts_per_rtt 个 packet。
         *
         * 实现：
         *   ack_accum_scaled += acked_pkts * ai * AI_SCALE
         *   threshold = shared_cwnd * AI_SCALE
         *   accum >= threshold 时 shared_cwnd += inc
         * -----------------------------------------------------
         */
        add_scaled = (__u64)acked_pkts *
                     (__u64)ai_pkts_per_rtt *
                     AI_SCALE;

        old_acc = __sync_fetch_and_add(&st->ack_accum_scaled,
                                       add_scaled);

        new_acc = old_acc + add_scaled;
        threshold = base_cwnd * AI_SCALE;

        if (threshold == 0)
            return;

        inc = new_acc / threshold;

        if (inc == 0)
            return;

        if (inc > MAX_INC_PKTS_PER_UPDATE)
            inc = MAX_INC_PKTS_PER_UPDATE;

#pragma unroll
        for (i = 0; i < 4; i++) {
            old_cwnd = st->shared_cwnd_pkts;

            if (old_cwnd < min_cwnd)
                base_cwnd = min_cwnd;
            else
                base_cwnd = old_cwnd;

            if (base_cwnd > max_cwnd)
                base_cwnd = max_cwnd;

            new_cwnd = base_cwnd + inc;

            if (new_cwnd < min_cwnd)
                new_cwnd = min_cwnd;

            if (new_cwnd > max_cwnd)
                new_cwnd = max_cwnd;

            old_val = __sync_val_compare_and_swap(&st->shared_cwnd_pkts,
                                                  old_cwnd,
                                                  new_cwnd);

            if (old_val == old_cwnd) {
                safe_sub_ack_accum(st, inc * threshold);
                break;
            }
        }
    }

    st->last_update_ns = now_ns;
}

/*
 * 发送侧统计。
 */
SEC("kprobe/__tcp_transmit_skb")
int BPF_KPROBE(handle_tcp_send, struct sock *sk, struct sk_buff *skb)
{
    struct metrics *m;
    struct tcp_sock *tp;
    struct tcp_skb_cb tcb = {};

    __u32 skb_len = 0;
    __u32 end_seq = 0;
    __u32 snd_nxt = 0;

    if (!sk || !skb)
        return 0;

    if (!match_port(sk))
        return 0;

    m = get_metrics();
    if (!m)
        return 0;

    skb_len = BPF_CORE_READ(skb, len);

    /*
     * skb->cb 是 sk_buff 里的 char 数组。
     */
    bpf_probe_read_kernel(&tcb, sizeof(tcb), skb->cb);
    end_seq = tcb.end_seq;

    tp = (struct tcp_sock *)sk;
    snd_nxt = BPF_CORE_READ(tp, snd_nxt);

    if (before_seq(end_seq, snd_nxt)) {
        m->total_retrans_bytes += skb_len;
        m->retrans_packet += 1;
    }

    m->total_send_bytes += skb_len;
    m->send_packet += 1;

    return 0;
}

/*
 * ACK / loss 侧。
 *
 * 常见 Linux 5.x:
 * tcp_rate_gen(struct sock *sk, u32 delivered, u32 lost,
 *              bool is_sack_reneg, struct rate_sample *rs)
 */
SEC("kprobe/tcp_rate_gen")
int BPF_KPROBE(handle_tcp_rate_gen,
               struct sock *sk,
               __u32 delivered,
               __u32 lost,
               int is_sack_reneg,
               struct rate_sample *rs)
{
    struct metrics *m;
    long rtt_us = 0;

    if (!sk)
        return 0;

    if (!match_port(sk))
        return 0;

    m = get_metrics();
    if (!m)
        return 0;

    /*
     * delivered / lost 是 packet 口径。
     */
    m->total_acked_pkts += delivered;
    m->total_lost_pkts += lost;

    if (rs) {
        rtt_us = BPF_CORE_READ(rs, rtt_us);

        if (rtt_us > 1000) {
            m->rtt_sum_ms += (__u64)(rtt_us / 1000);
            m->rtt_cnt += 1;
        }
    }

    /*
     * 核心：每次 ACK/loss 触发时，在 eBPF 中更新共享总窗口。
     */
    cm_update_on_ack_loss_per_ack(delivered, lost, rtt_us);

    return 0;
}