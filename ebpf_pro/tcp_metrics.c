// tcp_metrics.c
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <unistd.h>
#include <errno.h>
#include <signal.h>
#include <string.h>
#include <getopt.h>
#include <stdarg.h>
#include <sys/resource.h>

#include <bpf/libbpf.h>
#include <bpf/bpf.h>

#include "tcp_metrics.skel.h"

struct config {
    uint16_t port;
};

struct metrics {
    uint64_t total_send;
    uint64_t total_acked;
    uint64_t total_retrans;
    uint64_t rtt_sum_ms;
    uint64_t rtt_cnt;
    uint64_t send_packet;
    uint64_t loss_packet;
};

static volatile sig_atomic_t exiting = 0;

static void sig_handler(int signo)
{
    exiting = 1;
}

static int libbpf_print_fn(enum libbpf_print_level level,
                           const char *format,
                           va_list args)
{
    if (level == LIBBPF_DEBUG)
        return 0;

    return vfprintf(stderr, format, args);
}

static void usage(const char *prog)
{
    fprintf(stderr,
        "Usage: sudo %s [options]\n"
        "\n"
        "Options:\n"
        "  -p <port>        TCP port to monitor, default 8060. Use 0 for all TCP ports.\n"
        "  -i <ms>          sampling interval in ms, default 1000.\n"
        "  -n <count>       number of samples. 0 means infinite, default 0.\n"
        "  -f <file>        write latest JSON to file, e.g., /tmp/tcp_metrics.json.\n"
        "  -h               show help.\n"
        "\n"
        "Examples:\n"
        "  sudo %s -p 8060 -i 1000\n"
        "  sudo %s -p 8060 -i 1000 -f /tmp/tcp_metrics.json\n"
        "  sudo %s -p 0 -i 500 -n 10\n",
        prog, prog, prog, prog);
}

static size_t round_up_8(size_t x)
{
    return (x + 7) & ~7UL;
}

static int read_and_reset_metrics(int map_fd, struct metrics *out)
{
    int nr_cpus;
    uint32_t key = 0;
    size_t stride;
    void *values = NULL;
    void *zeros = NULL;
    int err = 0;

    memset(out, 0, sizeof(*out));

    nr_cpus = libbpf_num_possible_cpus();
    if (nr_cpus <= 0) {
        fprintf(stderr, "failed to get possible cpus\n");
        return -1;
    }

    stride = round_up_8(sizeof(struct metrics));

    values = calloc(nr_cpus, stride);
    zeros = calloc(nr_cpus, stride);
    if (!values || !zeros) {
        fprintf(stderr, "calloc failed\n");
        err = -1;
        goto out;
    }

    err = bpf_map_lookup_elem(map_fd, &key, values);
    if (err) {
        fprintf(stderr, "bpf_map_lookup_elem failed: %s\n", strerror(errno));
        err = -1;
        goto out;
    }

    for (int i = 0; i < nr_cpus; i++) {
        struct metrics *m = (struct metrics *)((char *)values + i * stride);

        out->total_send += m->total_send;
        out->total_acked += m->total_acked;
        out->total_retrans += m->total_retrans;
        out->rtt_sum_ms += m->rtt_sum_ms;
        out->rtt_cnt += m->rtt_cnt;
        out->send_packet += m->send_packet;
        out->loss_packet += m->loss_packet;
    }

    /*
     * 读取后清零，保持和你原来 cat /proc/tcp_metrics 后清零类似。
     */
    err = bpf_map_update_elem(map_fd, &key, zeros, BPF_ANY);
    if (err) {
        fprintf(stderr, "bpf_map_update_elem reset failed: %s\n", strerror(errno));
        err = -1;
        goto out;
    }

out:
    free(values);
    free(zeros);
    return err;
}

static int write_json(const char *file, const struct metrics *m)
{
    FILE *fp = NULL;
    uint64_t avg_delay = 0;

    if (m->rtt_cnt > 0)
        avg_delay = m->rtt_sum_ms / m->rtt_cnt;

    if (file) {
        fp = fopen(file, "w");
        if (!fp) {
            fprintf(stderr, "failed to open %s: %s\n", file, strerror(errno));
            return -1;
        }
    } else {
        fp = stdout;
    }

    /*
     * 字段名保持和你原来 /proc/tcp_metrics 一致：
     * send, send_packet, throughput, avg_delay, retrans, loss_packet
     */
    fprintf(fp,
        "{\"send\":%llu,\"send_packet\":%llu,"
        "\"throughput\":%llu,\"avg_delay\":%llu,"
        "\"retrans\":%llu,\"loss_packet\":%llu}\n",
        (unsigned long long)m->total_send,
        (unsigned long long)m->send_packet,
        (unsigned long long)m->total_acked,
        (unsigned long long)avg_delay,
        (unsigned long long)m->total_retrans,
        (unsigned long long)m->loss_packet);

    if (file)
        fclose(fp);
    else
        fflush(stdout);

    return 0;
}

int main(int argc, char **argv)
{
    struct tcp_metrics_bpf *skel = NULL;
    struct rlimit rlim = {
        .rlim_cur = RLIM_INFINITY,
        .rlim_max = RLIM_INFINITY,
    };

    int opt;
    int err;
    int metrics_fd;
    int config_fd;
    uint32_t key = 0;

    uint16_t port = 8060;
    int interval_ms = 1000;
    int sample_count = 0;   // 0 表示一直运行
    const char *json_file = NULL;

    while ((opt = getopt(argc, argv, "p:i:n:f:h")) != -1) {
        switch (opt) {
        case 'p':
            port = (uint16_t)atoi(optarg);
            break;
        case 'i':
            interval_ms = atoi(optarg);
            if (interval_ms <= 0)
                interval_ms = 1000;
            break;
        case 'n':
            sample_count = atoi(optarg);
            if (sample_count < 0)
                sample_count = 0;
            break;
        case 'f':
            json_file = optarg;
            break;
        case 'h':
        default:
            usage(argv[0]);
            return 0;
        }
    }

    libbpf_set_print(libbpf_print_fn);

    err = setrlimit(RLIMIT_MEMLOCK, &rlim);
    if (err) {
        fprintf(stderr, "setrlimit(RLIMIT_MEMLOCK) failed: %s\n", strerror(errno));
        fprintf(stderr, "try running with sudo\n");
        return 1;
    }

    signal(SIGINT, sig_handler);
    signal(SIGTERM, sig_handler);

    skel = tcp_metrics_bpf__open();
    if (!skel) {
        fprintf(stderr, "failed to open BPF skeleton\n");
        return 1;
    }

    err = tcp_metrics_bpf__load(skel);
    if (err) {
        fprintf(stderr, "failed to load BPF skeleton: %d\n", err);
        goto cleanup;
    }

    config_fd = bpf_map__fd(skel->maps.config_map);
    metrics_fd = bpf_map__fd(skel->maps.metrics_map);

    struct config cfg = {
        .port = port,
    };

    err = bpf_map_update_elem(config_fd, &key, &cfg, BPF_ANY);
    if (err) {
        fprintf(stderr, "failed to set config map: %s\n", strerror(errno));
        goto cleanup;
    }

    err = tcp_metrics_bpf__attach(skel);
    if (err) {
        fprintf(stderr, "failed to attach BPF programs: %d\n", err);
        fprintf(stderr, "check whether __tcp_transmit_skb and tcp_rate_gen exist in /proc/kallsyms\n");
        goto cleanup;
    }

    fprintf(stderr,
        "tcp_metrics eBPF started. port=%u interval=%dms output=%s\n",
        port,
        interval_ms,
        json_file ? json_file : "stdout");

    int cnt = 0;

    while (!exiting) {
        struct metrics m;

        if (read_and_reset_metrics(metrics_fd, &m) == 0)
            write_json(json_file, &m);

        cnt++;

        if (sample_count > 0 && cnt >= sample_count)
            break;

        usleep((useconds_t)interval_ms * 1000);
    }

cleanup:
    tcp_metrics_bpf__destroy(skel);
    return err < 0 ? -err : err;
}