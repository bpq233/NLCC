import pandas as pd
import matplotlib.pyplot as plt
import numpy as np
from pathlib import Path

# ============================================================
# 1. 输出目录
# ============================================================
out_dir = Path("figures")
out_dir.mkdir(exist_ok=True)

# ============================================================
# 2. 算法名称
# ============================================================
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

# ============================================================
# 3. 示例数据：按照你的表格格式填写
# ============================================================

# 出口链路丢包率，单位 %
egress_loss = pd.DataFrame({
    "flows": [10, 20, 30, 50, 100],
    "Reno":  [0.0000, 0.0202, 0.0312, 0.0781, 0.0899],
    "Vegas": [0.0000, 0.0179, 0.0219, 0.0734, 0.0842],
    "Cubic": [0.0000, 0.0195, 0.0274, 0.0733, 0.0928],
    "BBR":   [0.0056, 0.0749, 0.1221, 0.2637, 0.2795],
    "CMSW":  [0.0000, 0.0000, 0.0004, 0.0125, 0.0013],
    "BBR-A": [0.0000, 0.0772, 0.1473, 0.2052, 0.2478],
    "BBR-R": [0.0001, 0.0029, 0.0050, 0.0210, 0.0311],
    "BBR-N": [0.0000, 0.0064, 0.0081, 0.0301, 0.0334],
})

# 下游链路丢包率，单位 %
downstream_loss = pd.DataFrame({
    "flows": [10, 20, 30, 50, 100],
    "Reno":  [0.0637, 0.0480, 0.0359, 0.0169, 0.0172],
    "Vegas": [0.0530, 0.0387, 0.0369, 0.0156, 0.0165],
    "Cubic": [0.0427, 0.0288, 0.0245, 0.0123, 0.0135],
    "BBR":   [0.1327, 0.0761, 0.0578, 0.0239, 0.0247],
    "CMSW":  [0.0724,0.0507,0.0386,0.0218,0.0197],
    "BBR-A": [0.0030, 0.0175, 0.0242, 0.0042, 0.0011],
    "BBR-R": [0.1355, 0.0832, 0.0743, 0.0236, 0.0233],
    "BBR-N": [0.0024, 0.0256, 0.0396, 0.0013, 0.0014],
})

egress_loss.loc[:, egress_loss.columns != "flows"] *= 100
downstream_loss.loc[:, downstream_loss.columns != "flows"] *= 100

# 出口链路排队延迟，单位 ms
egress_queue_delay = pd.DataFrame({
    "flows": [10, 20, 30, 50, 90],
    "Reno":  [2.6801, 8.8223, 11.6567, 23.3648, 25.4201],
    "Vegas": [2.7272, 7.7590, 10.3242, 23.2443, 24.9110],
    "Cubic": [3.2486, 10.3815, 13.7267, 27.5522, 28.3950],
    "BBR":   [7.2443, 17.5139, 23.0138, 30.9499, 29.6423],
    "CMSW":  [1.0019,1.0300,1.6925,7.7993,1.7768],
    "BBR-A": [1.0560, 15.7407, 24.6316, 30.1485, 29.9094],
    "BBR-R": [1.6643, 5.8832, 7.3374, 22.5315, 22.6758],
    "BBR-N": [1.0324, 7.9224, 12.6903, 23.8071, 24.0905],
})

# 下游链路排队延迟，单位 ms
downstream_queue_delay = pd.DataFrame({
    "flows": [10, 20, 30, 50, 90],
    "Reno":  [53.3766, 37.7073, 28.3080, 17.9957, 16.9235],
    "Vegas": [47.9237, 31.5090, 29.4463, 15.9866, 16.1893],
    "Cubic": [61.7837, 36.7782, 34.5917, 18.7803, 18.1640],
    "BBR":   [91.9070, 62.8276, 47.5409, 34.3323, 31.9854],
    "CMSW":  [51.1646, 36.8502, 34.3016, 25.7201, 28.2735],
    "BBR-A": [32.6170, 42.3175, 36.8767, 19.2516, 15.3767],
    "BBR-R": [93.0713, 62.8391, 49.9859, 31.3526, 31.3006],
    "BBR-N": [32.8152, 46.2398, 43.1417, 18.0846, 17.5487],
})

# ============================================================
# 4. 论文风格参数
# ============================================================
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

# ============================================================
# 5. 颜色和 pattern
# ============================================================
# BBR-A / BBR-R / BBR-N 使用紫红色系 + 相近 pattern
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

# ============================================================
# 6. 单个子图绘制函数
# ============================================================
def draw_grouped_bar(ax, df, ylabel, title):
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

    # 不在每个子图单独写 x 轴标签，统一放在整张图底部
    ax.set_xlabel("")

    ax.set_ylabel(ylabel)
    ax.set_title(title, pad=4)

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


# ============================================================
# 7. 画 1 行 4 列
# ============================================================
fig, axes = plt.subplots(
    1, 4,
    figsize=(8.2, 2.25),
    sharex=False
)

draw_grouped_bar(
    axes[0],
    egress_loss,
    ylabel="Loss Ratio (%)",
    title="Egress Link"
)

draw_grouped_bar(
    axes[1],
    downstream_loss,
    ylabel="Loss Ratio (%)",
    title="Downstream Links"
)

draw_grouped_bar(
    axes[2],
    egress_queue_delay,
    ylabel="Queueing Delay (ms)",
    title="Egress Link"
)

draw_grouped_bar(
    axes[3],
    downstream_queue_delay,
    ylabel="Queueing Delay (ms)",
    title="Downstream Links"
)

# ============================================================
# 8. 统一图例，放在上方
# ============================================================
handles, labels = axes[0].get_legend_handles_labels()

fig.legend(
    handles,
    labels,
    loc="upper center",
    ncol=8,
    frameon=False,
    bbox_to_anchor=(0.5, 1.0),
    columnspacing=1.1,
    handlelength=1.2,
    handletextpad=0.3
)

# ============================================================
# 9. 统一 x 轴标签
# ============================================================
fig.supxlabel(
    "Number of Concurrent Flows",
    y=0.1,
    fontsize=8
)

# ============================================================
# 10. 布局调整
# ============================================================
fig.subplots_adjust(
    left=0.06,
    right=0.995,
    top=0.74,
    bottom=0.28,
    wspace=0.28
)

# ============================================================
# 11. 保存
# ============================================================
fig.savefig(out_dir / "refig2.pdf", bbox_inches="tight")
fig.savefig(out_dir / "refig2.png", bbox_inches="tight")

plt.close(fig)

print("Saved to:", out_dir.resolve())