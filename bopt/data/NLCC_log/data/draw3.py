import pandas as pd
import matplotlib.pyplot as plt
import numpy as np
from pathlib import Path

# =========================
# 1. 输出目录
# =========================
out_dir = Path("figures")
out_dir.mkdir(exist_ok=True)

# =========================
# 2. 示例数据：吞吐量 Mbps
# =========================
throughput = pd.DataFrame({
    "flows": [100, 200, 300, 500, 1000],
    "0.90":   [36.6819,57.1550,71.6958,84.0455,82.0136],
    "0.95": [36.7064,59.1575,75.7846,87.0959,86.8944],
    "0.98": [36.9500,59.1510,75.8858,90.4328,89.2900],
    "1.0": [38.5352,58.7813,76.4655,90.4436,90.2336],
})

# =========================
# 3. 示例数据：排队延迟 ms
# =========================
queue_delay = pd.DataFrame({
    "flows": [100, 200, 300, 500, 1000],
    "0.90":  [32.4624,40.9312,48.3133,44.6189,38.7556],
    "0.95": [33.6731,58.0582,61.5084,49.4002,45.2861],
    "0.98": [35.3931,62.2359,67.8918,53.2857,49.4408],
    "1.0": [104.2360,86.8868,70.9490,54.7777,52.2430],
})

# =========================
# 4. 示例数据：丢包率 %
# =========================
loss_rate = pd.DataFrame({
    "flows": [100, 200, 300, 500, 1000],
    "0.90":  [0.2596,1.8700,9.9914,13.5486,15.6061],
    "0.95": [0.3036,8.9055,15.7970,20.8576,24.8649],
    "0.98": [0.2965,8.9840,18.4699,30.7813,29.2319],
    "1.0": [15.7015,17.2392,18.2522,31.2504,32.5903],
})

# =========================
# 5. 论文风格参数
# =========================
plt.rcParams.update({
    "font.family": "serif",
    "font.size": 8,
    "axes.labelsize": 8,
    "axes.titlesize": 8,
    "legend.fontsize": 8,
    "xtick.labelsize": 7,
    "ytick.labelsize": 7,
    "axes.linewidth": 0.8,
    "figure.dpi": 300,
    "savefig.dpi": 600,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

algorithms = ["0.90", "0.95", "0.98", "1.0"]

# 彩色 + pattern，论文里区分度更好
colors = [
    "#4C72B0",
    "#55A868",
    "#C44E52",
    "#8172B2",
]

hatches = ["//", "xx", "\\\\", "--"]

# =========================
# 6. 单个子图绘制函数
# =========================
def draw_grouped_bar(ax, df, ylabel, title):
    flows = df["flows"].astype(str).tolist()

    # 压缩不同 flow 组之间的距离，让柱子更粗
    x = np.arange(len(flows)) 

    num_algorithms = len(algorithms)
    total_width = 0.8
    bar_width = total_width / num_algorithms

    for i, alg in enumerate(algorithms):
        offset = (i - num_algorithms / 2) * bar_width + bar_width / 2

        ax.bar(
            x + offset,
            df[alg],
            width=bar_width,
            label=alg,
            color=colors[i],
            edgecolor="black",
            linewidth=0.35,
            hatch=hatches[i],
            alpha=0.9
        )

    ax.set_xticks(x)
    ax.set_xticklabels(flows)

    ax.set_ylabel(ylabel)
    # ax.set_title(title, pad=4)

    ax.grid(axis="y", linestyle="--", linewidth=0.4, alpha=0.55)
    ax.set_axisbelow(True)

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    ax.annotate(
        "",
        xy=(1.05, 0), xytext=(0, 0),
        xycoords="axes fraction",
        arrowprops=dict(
            arrowstyle="->",
            lw=0.9,
            color="black",
            mutation_scale=10
        ),
        clip_on=False
    )

    ax.annotate(
        "",
        xy=(0, 1.05), xytext=(0, 0),
        xycoords="axes fraction",
        arrowprops=dict(
            arrowstyle="->",
            lw=0.9,
            color="black",
            mutation_scale=10
        ),
        clip_on=False
    )

# =========================
# 7. 三张图放一行
# =========================
fig, axes = plt.subplots(
    1, 3,
    figsize=(7.2, 2.15),   # 双栏论文一行比较合适
    sharex=False
)

draw_grouped_bar(
    axes[0],
    throughput,
    ylabel="Throughput (Mbps)",
    title="Throughput"
)

draw_grouped_bar(
    axes[1],
    queue_delay,
    ylabel="Queueing Delay (ms)",
    title="Queueing Delay"
)

draw_grouped_bar(
    axes[2],
    loss_rate,
    ylabel="Packet Loss Ratio (%)",
    title="Packet Loss"
)

# =========================
# 8. 统一 legend，放在整张图上方
# =========================
handles, labels = axes[0].get_legend_handles_labels()

fig.legend(
    handles,
    labels,
    loc="upper center",
    ncol=7,
    frameon=False,
    bbox_to_anchor=(0.5, 0.95),
    columnspacing=2,
    handlelength=1.4,
    handletextpad=0.35
)


fig.supxlabel(
    "Number of Concurrent Flows",
    y=0.06,
    fontsize=8
)
# 统一 x 轴标签，避免每个子图重复写
# fig.supxlabel("Number of concurrent flows", y=0.03, fontsize=8)

# =========================
# 9. 布局调整
# =========================
fig.subplots_adjust(
    left=0.075,
    right=0.995,
    top=0.75,
    bottom=0.25,
    wspace=0.32
)

# =========================
# 10. 保存
# =========================
fig.savefig(out_dir / "refig3.pdf", bbox_inches="tight")
fig.savefig(out_dir / "refig3.png", bbox_inches="tight")

plt.close(fig)

print("Figures saved to:", out_dir.resolve())