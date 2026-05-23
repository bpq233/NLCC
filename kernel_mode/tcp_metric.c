#include <linux/module.h>          // 核心模块声明
#include <linux/inet.h>           // TCP/IP 协议栈
#include <linux/netdevice.h>      // 网络设备
#include <linux/timer.h>         // 定时器
#include <linux/string.h>         // 字符串操作
#include <linux/skbuff.h>         // sk_buff 定义（关键缺失）
#include <linux/tcp.h>
#include <net/sock.h>
#include <linux/in.h>    // 定义 AF_INET 和 IPPROTO_TCP 等宏
#include <linux/kprobes.h>
#include <net/tcp.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>

MODULE_LICENSE("GPL");
MODULE_AUTHOR("BPQ");
MODULE_DESCRIPTION("TCP Metric Probe");

static unsigned long total_send = 0;
static unsigned long total_acked = 0;
static unsigned long total_retrans = 0;
static unsigned long rtt_sum = 0;
static unsigned long rtt_cnt = 0;
static unsigned long send_packet = 0;
static unsigned long loss_packet = 0;

static struct proc_dir_entry *proc_entry;


static int tcp_rate_gen_handler(struct kprobe *ri, struct pt_regs *regs) {
    struct sock *sk = (struct sock*)(regs->di);
    struct rate_sample *rs = (struct rate_sample *)(regs->r8);
    struct inet_sock *inet;
    u16 sport, dport;

    inet = inet_sk(sk);
    sport = ntohs(inet->inet_sport);
    dport = ntohs(inet->inet_dport);

    if (sk->sk_protocol != IPPROTO_TCP)
        return 0;

    if (sport != 8060 && dport != 8060)
        return 0;

    total_acked += regs->si;
    //测量rtt
    if(rs->rtt_us > 0 && (rs->rtt_us / 1000) > 0) {
        rtt_sum += (rs->rtt_us / 1000);
        rtt_cnt++;
    }
    return 0;
}

static int tcp_send_handler(struct kprobe *ri, struct pt_regs *regs) {
    struct sk_buff *skb = (struct sk_buff *)regs->si;
    struct sock *sk = (struct sock*)(regs->di);
    struct tcp_sock *tp = tcp_sk(sk);
    u32 seq = TCP_SKB_CB(skb)->end_seq;
    u32 max_seq = tp->snd_nxt;
    struct inet_sock *inet;
    u16 sport, dport;

    inet = inet_sk(sk);
    sport = ntohs(inet->inet_sport);
    dport = ntohs(inet->inet_dport);

    if (sk->sk_protocol != IPPROTO_TCP)
        return 0;

    if (sport != 8060 && dport != 8060)
        return 0;

    if (!skb)
        return 0;

    if (seq < max_seq) {
        total_retrans += skb->len;
        loss_packet += 1;
    }

    total_send += skb->len;
    send_packet += 1;

    return 0;
}

static int tcp_metrics_show(struct seq_file *m, void *v) {

    unsigned long rtt_avg = (rtt_cnt) ? rtt_sum / rtt_cnt : 0;

    seq_printf(m,"{\"send\":%lu,\"send_packet\":%lu,\"throughput\":%lu,\"avg_delay\":%lu,\"retrans\":%lu,\"loss_packet\":%lu}", total_send, send_packet, total_acked, rtt_avg, total_retrans, loss_packet);

    total_send = 0;
    total_acked = 0;
    total_retrans = 0;
    rtt_sum = 0;
    rtt_cnt = 0;
    send_packet = 0;
    loss_packet = 0;
    return 0;
}

static int tcp_metrics_open(struct inode *inode, struct file *file) {
    return single_open(file, tcp_metrics_show, NULL);
}

static const struct proc_ops tcp_metrics_proc_ops = {
    .proc_open = tcp_metrics_open,
    .proc_read = seq_read,
    .proc_lseek = seq_lseek,
    .proc_release = single_release,
};

// 注册kretprobe
static struct kprobe tcp_rate_gen_kprobe = {
        .symbol_name = "tcp_rate_gen",
        .pre_handler = tcp_rate_gen_handler
};

static struct kprobe tcp_send_kprobe = {
        .symbol_name = "__tcp_transmit_skb",
        .pre_handler = tcp_send_handler
};

// 模块加载函数
static int __init metric_probe_init(void) {
    if (register_kprobe(&tcp_send_kprobe) < 0) {
        printk(KERN_ERR "Failed to register send probe\n");
        return -1;
    }

    if (register_kprobe(&tcp_rate_gen_kprobe) < 0) {
        printk(KERN_ERR "Failed to register rate probe\n");
        return -1;
    }

    proc_entry = proc_create("tcp_metrics", 0, NULL, &tcp_metrics_proc_ops);
    if (!proc_entry) {
        printk(KERN_ERR "Failed to create /proc/tcp_metrics\n");
        unregister_kprobe(&tcp_rate_gen_kprobe);
        return -ENOMEM;
    }
    return 0;
}

// 模块卸载函数
static void __exit metric_probe_exit(void) {
    // 移除定时器
    unregister_kprobe(&tcp_send_kprobe);
    unregister_kprobe(&tcp_rate_gen_kprobe);
    remove_proc_entry("tcp_metrics", NULL);

}

module_init(metric_probe_init);
module_exit(metric_probe_exit);