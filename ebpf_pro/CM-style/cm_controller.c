// cm_controller.c
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <unistd.h>
#include <signal.h>
#include <errno.h>
#include <string.h>
#include <sys/wait.h>

#include <bpf/libbpf.h>
#include <bpf/bpf.h>

#include "tcp_cm.skel.h"

static volatile sig_atomic_t exiting = 0;

static void sig_handler(int sig)
{
    exiting = 1;
}

struct config_user {
    uint16_t port;

    uint32_t init_cwnd_pkts;
    uint32_t min_cwnd_pkts;
    uint32_t max_cwnd_pkts;

    uint32_t md_percent;
    uint32_t ai_pkts_per_rtt;
};

struct metrics_user {
    uint64_t total_send_bytes;
    uint64_t total_retrans_bytes;

    uint64_t send_packet;
    uint64_t retrans_packet;

    uint64_t total_acked_pkts;
    uint64_t total_lost_pkts;

    uint64_t rtt_sum_ms;
    uint64_t rtt_cnt;
};

struct cm_state_user {
    uint64_t shared_cwnd_pkts;

    /*
     * 新增字段：必须和 eBPF 侧 struct cm_state 顺序一致。
     * eBPF 侧顺序应为：
     *   shared_cwnd_pkts
     *   shared_ssthresh_pkts
     *   ack_accum_scaled
     */
    uint64_t shared_ssthresh_pkts;

    uint64_t ack_accum_scaled;

    uint64_t total_acked_pkts;
    uint64_t total_lost_pkts;
    uint64_t loss_events;
    uint64_t loss_reduce_events;

    uint64_t srtt_us;

    uint64_t rtt_sum_ms;
    uint64_t rtt_cnt;

    uint64_t last_loss_ns;
    uint64_t last_update_ns;
};

struct options {
    char dev[128];

    uint16_t port;

    uint32_t init_cwnd_pkts;
    uint32_t min_cwnd_pkts;
    uint32_t max_cwnd_pkts;

    uint32_t md_percent;
    uint32_t ai_pkts_per_rtt;

    uint32_t mss_bytes;

    double gain;
    double min_rate_mbit;
    double max_rate_mbit;
    double smooth_alpha;

    int interval_ms;
    int dry_run;
};

static void usage(const char *prog)
{
    fprintf(stderr,
        "Usage:\n"
        "  sudo %s --dev DEV [options]\n"
        "\n"
        "Required:\n"
        "  --dev DEV                 network device, e.g., eth0, enp97s0f1\n"
        "\n"
        "Options:\n"
        "  --port PORT               TCP port filter, 0 means all TCP ports, default 8060\n"
        "  --init-cwnd N             initial shared cwnd in packets, default 1000\n"
        "  --min-cwnd N              minimum shared cwnd in packets, forced >= 100, default 100\n"
        "  --max-cwnd N              maximum shared cwnd in packets, default 1000000\n"
        "  --md-percent N            multiplicative decrease percent, default 10\n"
        "  --ai N                    additive increase packets per RTT, default 10\n"
        "  --mss BYTES               MSS bytes, default 1448\n"
        "  --gain G                  rate gain, default 1.25\n"
        "  --min-rate MBIT           minimum tc rate, default 1\n"
        "  --max-rate MBIT           maximum tc rate, default 10000\n"
        "  --alpha A                 rate smoothing alpha for increase, default 0.3\n"
        "  --interval-ms MS          tc update interval in ms, default 1000\n"
        "  --dry-run                 print tc command, do not execute it\n"
        "\n"
        "Example:\n"
        "  sudo %s --dev enp97s0f1 --port 8060 --gain 1.0\n",
        prog, prog);
}

static int parse_args(int argc, char **argv, struct options *opt)
{
    int i;

    memset(opt, 0, sizeof(*opt));

    opt->port = 8060;

    opt->init_cwnd_pkts = 1000;
    opt->min_cwnd_pkts = 100;
    opt->max_cwnd_pkts = 1000000;

    opt->md_percent = 20;
    opt->ai_pkts_per_rtt = 100;

    opt->mss_bytes = 1448;

    opt->gain = 1.25;
    opt->min_rate_mbit = 1.0;
    opt->max_rate_mbit = 10000.0;
    opt->smooth_alpha = 0.3;

    opt->interval_ms = 1000;
    opt->dry_run = 0;

    for (i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--dev") && i + 1 < argc) {
            snprintf(opt->dev, sizeof(opt->dev), "%s", argv[++i]);
        } else if (!strcmp(argv[i], "--port") && i + 1 < argc) {
            opt->port = (uint16_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--init-cwnd") && i + 1 < argc) {
            opt->init_cwnd_pkts = (uint32_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--min-cwnd") && i + 1 < argc) {
            opt->min_cwnd_pkts = (uint32_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--max-cwnd") && i + 1 < argc) {
            opt->max_cwnd_pkts = (uint32_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--md-percent") && i + 1 < argc) {
            opt->md_percent = (uint32_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--ai") && i + 1 < argc) {
            opt->ai_pkts_per_rtt = (uint32_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--mss") && i + 1 < argc) {
            opt->mss_bytes = (uint32_t)atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--gain") && i + 1 < argc) {
            opt->gain = atof(argv[++i]);
        } else if (!strcmp(argv[i], "--min-rate") && i + 1 < argc) {
            opt->min_rate_mbit = atof(argv[++i]);
        } else if (!strcmp(argv[i], "--max-rate") && i + 1 < argc) {
            opt->max_rate_mbit = atof(argv[++i]);
        } else if (!strcmp(argv[i], "--alpha") && i + 1 < argc) {
            opt->smooth_alpha = atof(argv[++i]);
        } else if (!strcmp(argv[i], "--interval-ms") && i + 1 < argc) {
            opt->interval_ms = atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--dry-run")) {
            opt->dry_run = 1;
        } else if (!strcmp(argv[i], "--help") || !strcmp(argv[i], "-h")) {
            return -1;
        } else {
            fprintf(stderr, "Unknown or incomplete argument: %s\n", argv[i]);
            return -1;
        }
    }

    if (opt->dev[0] == '\0') {
        fprintf(stderr, "Error: --dev is required.\n");
        return -1;
    }

    /*
     * 强制总窗口最小 100 packets。
     */
    if (opt->min_cwnd_pkts < 100)
        opt->min_cwnd_pkts = 100;

    if (opt->init_cwnd_pkts < opt->min_cwnd_pkts)
        opt->init_cwnd_pkts = opt->min_cwnd_pkts;

    if (opt->max_cwnd_pkts < opt->min_cwnd_pkts)
        opt->max_cwnd_pkts = opt->min_cwnd_pkts;

    if (opt->md_percent >= 100)
        opt->md_percent = 99;

    if (opt->ai_pkts_per_rtt == 0)
        opt->ai_pkts_per_rtt = 1;

    if (opt->mss_bytes == 0)
        opt->mss_bytes = 1448;

    if (opt->gain <= 0)
        opt->gain = 1.0;

    if (opt->min_rate_mbit <= 0)
        opt->min_rate_mbit = 1.0;

    if (opt->max_rate_mbit < opt->min_rate_mbit)
        opt->max_rate_mbit = opt->min_rate_mbit;

    if (opt->smooth_alpha <= 0 || opt->smooth_alpha > 1)
        opt->smooth_alpha = 0.3;

    if (opt->interval_ms <= 0)
        opt->interval_ms = 1000;

    return 0;
}

static double clamp_double(double v, double lo, double hi)
{
    if (v < lo)
        return lo;
    if (v > hi)
        return hi;
    return v;
}

static int run_cmd(const char *cmd)
{
    int ret;

    ret = system(cmd);

    if (ret == -1)
        return -1;

    if (WIFEXITED(ret))
        return WEXITSTATUS(ret);

    return -1;
}

static int apply_tc_rate(const char *dev, double rate_mbit, int dry_run)
{
    char cmd[512];
    int ret;

    /*
     * replace 同时兼容 add/change：
     * - qdisc 不存在：创建
     * - qdisc 已存在：替换
     */
    snprintf(cmd, sizeof(cmd),
             "tc qdisc replace dev %s root handle 1:0 "
             "netem delay 0ms rate %.3fMbit limit 10000000 loss 0%%",
             dev, rate_mbit);

    if (dry_run) {
        printf("[dry-run] %s\n", cmd);
        return 0;
    }

    ret = run_cmd(cmd);
    if (ret != 0) {
        fprintf(stderr, "[tc error] command failed, ret=%d\n", ret);
        fprintf(stderr, "[tc cmd] %s\n", cmd);
        return -1;
    }

    return 0;
}

static double calc_rate_mbit(uint64_t cwnd_pkts,
                             uint64_t srtt_us,
                             uint32_t mss_bytes,
                             double gain)
{
    double srtt_sec;
    double rate_bps;

    if (cwnd_pkts == 0 || srtt_us == 0)
        return 0.0;

    /*
     * eBPF 侧 st->srtt_us 单位是 us。
     * 这里转为 second。
     */
    srtt_sec = (double)srtt_us / 1000000.0;

    /*
     * 这里等价于 effective_srtt <= 100ms。
     * 如果实际 RTT 大于 100ms，按 100ms 计算 rate，避免 rate 过低。
     */
    if (srtt_sec > 0.1)
        srtt_sec = 0.1;

    /*
     * rate = gain * cwnd * MSS * 8 / SRTT
     */
    rate_bps = gain *
               (double)cwnd_pkts *
               (double)mss_bytes *
               8.0 /
               srtt_sec;

    return rate_bps / 1000000.0;
}

static int read_cm_state(int cm_state_fd, struct cm_state_user *st)
{
    uint32_t key = 0;

    memset(st, 0, sizeof(*st));

    if (bpf_map_lookup_elem(cm_state_fd, &key, st) != 0) {
        fprintf(stderr, "failed to lookup cm_state_map: %s\n",
                strerror(errno));
        return -1;
    }

    return 0;
}

static int read_total_metrics(int metrics_fd, struct metrics_user *total)
{
    int nr_cpus;
    int i;
    uint32_t key = 0;
    struct metrics_user *values;

    memset(total, 0, sizeof(*total));

    nr_cpus = libbpf_num_possible_cpus();
    if (nr_cpus <= 0) {
        fprintf(stderr, "failed to get possible cpus\n");
        return -1;
    }

    values = calloc(nr_cpus, sizeof(*values));
    if (!values) {
        fprintf(stderr, "failed to allocate percpu values\n");
        return -1;
    }

    if (bpf_map_lookup_elem(metrics_fd, &key, values) != 0) {
        fprintf(stderr, "failed to lookup metrics_map: %s\n",
                strerror(errno));
        free(values);
        return -1;
    }

    for (i = 0; i < nr_cpus; i++) {
        total->total_send_bytes    += values[i].total_send_bytes;
        total->total_retrans_bytes += values[i].total_retrans_bytes;
        total->send_packet         += values[i].send_packet;
        total->retrans_packet      += values[i].retrans_packet;
        total->total_acked_pkts    += values[i].total_acked_pkts;
        total->total_lost_pkts     += values[i].total_lost_pkts;
        total->rtt_sum_ms          += values[i].rtt_sum_ms;
        total->rtt_cnt             += values[i].rtt_cnt;
    }

    free(values);
    return 0;
}

static uint64_t safe_delta_u64(uint64_t now, uint64_t prev)
{
    if (now >= prev)
        return now - prev;

    return now;
}

int main(int argc, char **argv)
{
    struct options opt;

    struct tcp_cm_bpf *skel = NULL;
    struct config_user cfg;

    struct cm_state_user st;
    struct metrics_user cur_metrics;
    struct metrics_user prev_metrics;

    uint32_t key = 0;

    int err = 0;
    int config_fd;
    int cm_state_fd;
    int metrics_fd;

    int has_prev_metrics = 0;
    int has_rate = 0;

    uint64_t delta_acked;
    uint64_t delta_lost;

    double target_rate_mbit;
    double smooth_rate_mbit = 0.0;
    double tc_rate_mbit;

    if (parse_args(argc, argv, &opt) != 0) {
        usage(argv[0]);
        return 1;
    }

    signal(SIGINT, sig_handler);
    signal(SIGTERM, sig_handler);

    libbpf_set_strict_mode(LIBBPF_STRICT_ALL);

    skel = tcp_cm_bpf__open();
    if (!skel) {
        fprintf(stderr, "failed to open BPF skeleton\n");
        return 1;
    }

    err = tcp_cm_bpf__load(skel);
    if (err) {
        fprintf(stderr, "failed to load BPF skeleton: %d\n", err);
        goto cleanup;
    }

    err = tcp_cm_bpf__attach(skel);
    if (err) {
        fprintf(stderr, "failed to attach BPF programs: %d\n", err);
        goto cleanup;
    }

    config_fd = bpf_map__fd(skel->maps.config_map);
    cm_state_fd = bpf_map__fd(skel->maps.cm_state_map);
    metrics_fd = bpf_map__fd(skel->maps.metrics_map);

    memset(&cfg, 0, sizeof(cfg));
    cfg.port = opt.port;
    cfg.init_cwnd_pkts = opt.init_cwnd_pkts;
    cfg.min_cwnd_pkts = opt.min_cwnd_pkts;
    cfg.max_cwnd_pkts = opt.max_cwnd_pkts;
    cfg.md_percent = opt.md_percent;
    cfg.ai_pkts_per_rtt = opt.ai_pkts_per_rtt;

    err = bpf_map_update_elem(config_fd, &key, &cfg, BPF_ANY);
    if (err) {
        fprintf(stderr, "failed to update config_map: %s\n",
                strerror(errno));
        goto cleanup;
    }

    printf("CM-style per-ACK shared-window controller started.\n");
    printf("dev=%s, port=%u\n", opt.dev, opt.port);
    printf("init_cwnd=%u pkts, min_cwnd=%u pkts, max_cwnd=%u pkts\n",
           opt.init_cwnd_pkts,
           opt.min_cwnd_pkts,
           opt.max_cwnd_pkts);
    printf("md_percent=%u, ai=%u pkts/RTT\n",
           opt.md_percent,
           opt.ai_pkts_per_rtt);
    printf("mss=%u bytes, gain=%.3f, interval_ms=%d\n",
           opt.mss_bytes,
           opt.gain,
           opt.interval_ms);
    printf("rate range: %.3f - %.3f Mbit\n",
           opt.min_rate_mbit,
           opt.max_rate_mbit);
    printf("dry_run=%d\n", opt.dry_run);
    printf("Press Ctrl+C to stop.\n\n");

    memset(&prev_metrics, 0, sizeof(prev_metrics));

    while (!exiting) {
        err = read_cm_state(cm_state_fd, &st);
        if (err != 0) {
            usleep(opt.interval_ms * 1000);
            continue;
        }

        err = read_total_metrics(metrics_fd, &cur_metrics);
        if (err != 0) {
            usleep(opt.interval_ms * 1000);
            continue;
        }

        if (!has_prev_metrics) {
            prev_metrics = cur_metrics;
            has_prev_metrics = 1;
        }

        delta_acked = safe_delta_u64(cur_metrics.total_acked_pkts,
                                     prev_metrics.total_acked_pkts);

        delta_lost = safe_delta_u64(cur_metrics.total_lost_pkts,
                                    prev_metrics.total_lost_pkts);

        if (st.shared_cwnd_pkts == 0 || st.srtt_us == 0) {
            printf("waiting for TCP samples... "
                   "shared_cwnd=%llu pkts, ssthresh=%llu pkts, "
                   "srtt_us=%llu, "
                   "delta_acked=%llu, delta_lost=%llu\n",
                   (unsigned long long)st.shared_cwnd_pkts,
                   (unsigned long long)st.shared_ssthresh_pkts,
                   (unsigned long long)st.srtt_us,
                   (unsigned long long)delta_acked,
                   (unsigned long long)delta_lost);

            prev_metrics = cur_metrics;
            usleep(opt.interval_ms * 1000);
            continue;
        }

        target_rate_mbit = calc_rate_mbit(st.shared_cwnd_pkts,
                                          st.srtt_us,
                                          opt.mss_bytes,
                                          opt.gain);

        target_rate_mbit = clamp_double(target_rate_mbit,
                                        opt.min_rate_mbit,
                                        opt.max_rate_mbit);

        /*
         * 稳定性关键：
         *   降速立即生效；
         *   升速使用 EWMA 平滑。
         */
        if (!has_rate) {
            smooth_rate_mbit = target_rate_mbit;
            has_rate = 1;
        } else {
            if (target_rate_mbit < smooth_rate_mbit) {
                smooth_rate_mbit = target_rate_mbit;
            } else {
                smooth_rate_mbit =
                    opt.smooth_alpha * target_rate_mbit +
                    (1.0 - opt.smooth_alpha) * smooth_rate_mbit;
            }
        }

        tc_rate_mbit = clamp_double(smooth_rate_mbit,
                                    opt.min_rate_mbit,
                                    opt.max_rate_mbit);

        apply_tc_rate(opt.dev, tc_rate_mbit, opt.dry_run);

        printf("shared_cwnd=%llu pkts, ssthresh=%llu pkts, "
               "srtt=%.3f ms, "
               "target_rate=%.3f Mbit, tc_rate=%.3f Mbit, "
               "delta_acked=%llu, delta_lost=%llu, "
               "total_acked=%llu, total_lost=%llu, "
               "loss_events=%llu, loss_reduce_events=%llu, "
               "ack_accum=%llu, "
               "send_pkts=%llu, retrans_pkts=%llu\n",
               (unsigned long long)st.shared_cwnd_pkts,
               (unsigned long long)st.shared_ssthresh_pkts,
               (double)st.srtt_us / 1000.0,
               target_rate_mbit,
               tc_rate_mbit,
               (unsigned long long)delta_acked,
               (unsigned long long)delta_lost,
               (unsigned long long)st.total_acked_pkts,
               (unsigned long long)st.total_lost_pkts,
               (unsigned long long)st.loss_events,
               (unsigned long long)st.loss_reduce_events,
               (unsigned long long)st.ack_accum_scaled,
               (unsigned long long)cur_metrics.send_packet,
               (unsigned long long)cur_metrics.retrans_packet);

        prev_metrics = cur_metrics;
        usleep(opt.interval_ms * 1000);
    }

cleanup:
    tcp_cm_bpf__destroy(skel);
    return err != 0;
}