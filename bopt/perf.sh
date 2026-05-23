#!/bin/bash

OUT_FILE="perf_results.csv"
INTERVAL=60

# 读取 CPU 总时间和空闲时间
read_cpu_stat() {
    awk '/^cpu / {
        user=$2
        nicev=$3
        sys=$4
        idle=$5
        iowait=$6
        irq=$7
        softirq=$8
        steal=$9

        idle_all = idle + iowait
        total = user + nicev + sys + idle + iowait + irq + softirq + steal

        print total, idle_all
    }' /proc/stat
}

# 计算内存占用率
read_mem_usage() {
    awk '
    /^MemTotal:/ {total=$2}
    /^MemAvailable:/ {available=$2}
    END {
        used = total - available
        used_mb = used / 1024
        total_mb = total / 1024
        usage = used * 100 / total

        printf "%.2f %.2f %.2f", usage, used_mb, total_mb
    }' /proc/meminfo
}

# 如果文件不存在，写入表头
if [ ! -f "$OUT_FILE" ]; then
    echo "timestamp,cpu_usage_percent,mem_usage_percent,mem_used_mb,mem_total_mb,cycles,instructions,context_switches,ipc" > "$OUT_FILE"
fi

echo "Start perf loop..."
echo "Output file: $OUT_FILE"
echo "Interval: ${INTERVAL}s"
echo "Press Ctrl+C to stop."

while true; do
    TS=$(date "+%Y-%m-%d %H:%M:%S")
    TMP_FILE=$(mktemp)

    # 统计 perf 前的 CPU 时间
    read CPU_TOTAL_BEFORE CPU_IDLE_BEFORE < <(read_cpu_stat)

    sudo perf stat -x ';' --no-big-num -a \
        -e cycles,instructions,context-switches \
        -- sleep "$INTERVAL" 2> "$TMP_FILE"

    # 统计 perf 后的 CPU 时间
    read CPU_TOTAL_AFTER CPU_IDLE_AFTER < <(read_cpu_stat)

    # 计算 CPU 使用率
    CPU_USAGE=$(awk \
        -v total_before="$CPU_TOTAL_BEFORE" \
        -v idle_before="$CPU_IDLE_BEFORE" \
        -v total_after="$CPU_TOTAL_AFTER" \
        -v idle_after="$CPU_IDLE_AFTER" \
        'BEGIN {
            total_delta = total_after - total_before
            idle_delta = idle_after - idle_before

            if (total_delta > 0) {
                usage = (total_delta - idle_delta) * 100 / total_delta
                printf "%.2f", usage
            } else {
                printf "0.00"
            }
        }')

    # 读取内存占用率
    read MEM_USAGE MEM_USED_MB MEM_TOTAL_MB < <(read_mem_usage)

    CYCLES=$(awk -F';' '$3=="cycles" {print $1}' "$TMP_FILE")
    INSTRUCTIONS=$(awk -F';' '$3=="instructions" {print $1}' "$TMP_FILE")
    CS=$(awk -F';' '$3=="context-switches" {print $1}' "$TMP_FILE")

    # 防止空值
    CYCLES=${CYCLES:-0}
    INSTRUCTIONS=${INSTRUCTIONS:-0}
    CS=${CS:-0}

    # 计算 IPC = instructions / cycles
    IPC=$(awk -v ins="$INSTRUCTIONS" -v cyc="$CYCLES" 'BEGIN {
        if (cyc > 0) printf "%.4f", ins / cyc;
        else printf "0";
    }')

    echo "$TS,$CPU_USAGE,$MEM_USAGE,$MEM_USED_MB,$MEM_TOTAL_MB,$CYCLES,$INSTRUCTIONS,$CS,$IPC" >> "$OUT_FILE"

    echo "[$TS] cpu=${CPU_USAGE}% mem=${MEM_USAGE}% cycles=$CYCLES instructions=$INSTRUCTIONS context_switches=$CS ipc=$IPC"

    rm -f "$TMP_FILE"
    sleep 1
done