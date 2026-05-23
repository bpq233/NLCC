// tcp_metrics.bpf.c
#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_endian.h>

char LICENSE[] SEC("license") = "GPL";

struct config {
    __u16 port;   // 0 表示统计所有 TCP 端口；8060 表示只统计 8060
};

struct metrics {
    __u64 total_send;
    __u64 total_acked;
    __u64 total_retrans;
    __u64 rtt_sum_ms;
    __u64 rtt_cnt;
    __u64 send_packet;
    __u64 loss_packet;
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

static __always_inline struct metrics *get_metrics(void)
{
    __u32 key = 0;
    return bpf_map_lookup_elem(&metrics_map, &key);
}

static __always_inline int match_port(struct sock *sk)
{
    __u32 key = 0;
    struct config *cfg;
    __u16 sport = 0;
    __u16 dport = 0;

    if (!sk)
        return 0;

    cfg = bpf_map_lookup_elem(&config_map, &key);
    if (!cfg)
        return 0;

    /*
     * port = 0 表示不过滤端口
     */
    if (cfg->port == 0)
        return 1;

    /*
     * 注意：
     * skc_num   = 本地端口，host byte order
     * skc_dport = 对端端口，network byte order
     *
     * 对服务端发送数据来说：
     *   skc_num 通常是 8060
     *   skc_dport 是客户端临时端口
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

/*
 * 对应你原来的 tcp_send_handler()
 *
 * 原 kprobe 点：
 *   __tcp_transmit_skb(struct sock *sk, struct sk_buff *skb, ...)
 *
 * 采集：
 *   total_send
 *   send_packet
 *   total_retrans
 *   loss_packet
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
     * skb->cb 是 sk_buff 里的 char 数组，不是指针。
     * 所以这里直接把 skb->cb 里的内容拷贝到本地 tcp_skb_cb。
     */
    bpf_probe_read_kernel(&tcb, sizeof(tcb), skb->cb);
    end_seq = tcb.end_seq;

    tp = (struct tcp_sock *)sk;
    snd_nxt = BPF_CORE_READ(tp, snd_nxt);

    if (before_seq(end_seq, snd_nxt)) {
        m->total_retrans += skb_len;
        m->loss_packet += 1;
    }

    m->total_send += skb_len;
    m->send_packet += 1;

    return 0;
}

/*
 * 对应你原来的 tcp_rate_gen_handler()
 *
 * 常见 Linux 5.x 中 tcp_rate_gen 大致参数为：
 *   tcp_rate_gen(struct sock *sk, u32 delivered, u32 lost,
 *                bool is_sack_reneg, struct rate_sample *rs)
 *
 * 你原代码用 regs->si 作为 total_acked，用 regs->r8 作为 rate_sample。
 * 这里用 BPF_KPROBE 直接取参数。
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
     * 保持和你原始代码一致：原来 total_acked += regs->si。
     * 注意：不同内核版本里 delivered 可能表示 delivered packets，
     * 不一定是精确 bytes。论文里如果写 throughput，最好在实验里说明口径。
     */
    m->total_acked += delivered;

    if (rs) {
        rtt_us = BPF_CORE_READ(rs, rtt_us);

        if (rtt_us > 1000) {
            m->rtt_sum_ms += (__u64)(rtt_us / 1000);
            m->rtt_cnt += 1;
        }
    }

    return 0;
}