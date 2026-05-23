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
    "Reno":  [36.7878, 57.7624, 73.6098, 84.2627, 83.7748],
    "Vegas": [37.1300, 56.7855, 70.6061, 84.3954, 83.3679],
    "Cubic": [37.5866, 57.5193, 70.5051, 85.1048, 84.3011],
    "BBR":   [36.9363, 58.4274, 72.6278, 87.9901, 87.1720],
    "CMSW":  [37.8954, 55.3948, 68.9553, 82.1570, 82.8489],
    "BBR-A": [36.7064, 59.1575, 75.7846, 87.0959, 86.8944],
    "BBR-R": [38.1461, 59.0589, 75.7679, 90.9085, 91.7258],
    "BBR-N": [37.3433, 59.7978, 75.4371, 88.8169, 88.6369],
})

# =========================
# 3. 示例数据：排队延迟 ms
# =========================
queue_delay = pd.DataFrame({
    "flows": [100, 200, 300, 500, 1000],
    "Reno":  [56.0567, 46.5296, 39.9648, 41.3605, 42.3435],
    "Vegas": [50.6509, 39.2679, 39.7705, 39.2309, 41.1003],
    "Cubic": [65.0323, 47.1597, 48.3184, 46.3325, 46.5590],
    "BBR":   [99.1513, 80.3415, 70.5546, 65.2823, 61.6277],
    "CMSW":  [52.1665, 37.8802, 35.9941, 33.5193, 30.0502],
    "BBR-A": [33.6731, 58.0582, 61.5084, 49.4002, 45.2861],
    "BBR-R": [94.7339, 68.7232, 57.3235, 53.8835, 53.9761],
    "BBR-N": [33.8481, 54.1624, 55.8331, 41.8914, 41.6390],
})

# =========================
# 4. 示例数据：丢包率 %
# =========================
loss_rate = pd.DataFrame({
    "flows": [100, 200, 300, 500, 1000],
    "Reno":  [6.3713, 6.7233, 6.6005, 9.3725, 10.5523],
    "Vegas": [5.2990, 5.6007, 5.7950, 8.7901, 9.9377],
    "Cubic": [4.2734, 4.7805, 5.1235, 8.4695, 10.5031],
    "BBR":   [13.7589, 14.5867, 17.2952, 28.1312, 29.7403],
    "CMSW":  [7.2433, 5.0694, 3.8995, 3.4113, 2.0985],
    "BBR-A": [0.3036, 8.9055, 15.7970, 20.8576, 24.8649],
    "BBR-R": [13.5576, 8.5834, 7.8873, 4.4112, 5.3658],
    "BBR-N": [0.2362, 3.1823, 4.7468, 3.1350, 3.4755],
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

# =========================
# 6. 算法顺序
# =========================
algorithms = [
    "Reno",
    "Vegas",
    "Cubic",
    "BBR",
    "CMSW",
    "BBR-A",
    "BBR-R",
    "BBR-N",
]

# =========================
# 7. 颜色和 pattern
# =========================
# BBR-A / BBR-R / BBR-N 使用橙色系 + 相近斜线 pattern
colors = [
    "#4C72B0",  # Reno
    "#55A868",  # Vegas
    "#C44E52",  # Cubic
    "#8172B2",  # BBR
    "#937860",  # CMSW

    "#E78AC3",  # BBR-A
    "#C77CBB",  # BBR-R
    "#A857A8",  # BBR-N
]

hatches = [
    "",        # Reno
    "//",      # Vegas
    "\\\\",    # Cubic
    "xx",      # BBR
    "**",      # CMSW

    "///",     # BBR-A
    "////",    # BBR-R
    "/////",   # BBR-N
]

# =========================
# 8. 单个子图绘制函数
# =========================
def draw_grouped_bar(ax, df, ylabel):
    flows = df["flows"].astype(str).tolist()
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

    ax.grid(axis="y", linestyle="--", linewidth=0.4, alpha=0.55)
    ax.set_axisbelow(True)

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # x 轴箭头
    ax.annotate(
        "",
        xy=(1.05, 0),
        xytext=(0, 0),
        xycoords="axes fraction",
        arrowprops=dict(
            arrowstyle="->",
            lw=0.9,
            color="black",
            mutation_scale=10
        ),
        clip_on=False
    )

    # y 轴箭头
    ax.annotate(
        "",
        xy=(0, 1.05),
        xytext=(0, 0),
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
# 9. 三张图放一行
# =========================
fig, axes = plt.subplots(
    1, 3,
    figsize=(7.2, 2.25),
    sharex=False
)

draw_grouped_bar(
    axes[0],
    throughput,
    ylabel="Throughput (Mbps)"
)

draw_grouped_bar(
    axes[1],
    queue_delay,
    ylabel="Queueing Delay (ms)"
)

draw_grouped_bar(
    axes[2],
    loss_rate,
    ylabel="Packet Loss Ratio (%)"
)

# =========================
# 10. 统一 legend
# =========================
handles, labels = axes[0].get_legend_handles_labels()

fig.legend(
    handles,
    labels,
    loc="upper center",
    ncol=8,
    frameon=False,
    bbox_to_anchor=(0.5, 0.95),
    columnspacing=1.1,
    handlelength=1.2,
    handletextpad=0.3
)

# =========================
# 11. 统一 x 轴标签
# =========================
fig.supxlabel(
    "Number of Concurrent Flows",
    y=0.1,
    fontsize=8
)

# =========================
# 12. 布局调整
# =========================
fig.subplots_adjust(
    left=0.075,
    right=0.995,
    top=0.75,
    bottom=0.28,
    wspace=0.32
)

# =========================
# 13. 保存
# =========================
fig.savefig(out_dir / "refig1.pdf", bbox_inches="tight")
fig.savefig(out_dir / "refig1.png", bbox_inches="tight")

plt.close(fig)

print("Figures saved to:", out_dir.resolve())