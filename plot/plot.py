import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

# 1) 读取数据
file_path = "../data/history_G.csv"
df = pd.read_csv(file_path, header=None, names=["timestamp", "value"], comment="#")
df["value"] = pd.to_numeric(df["value"], errors="coerce")
df = df.dropna(subset=["value"])
df["timestamp"] = pd.to_datetime(df["timestamp"], format="%Y-%m-%dT%H:%M:%S.%f", errors="coerce")
df = df.dropna(subset=["timestamp"])

# 2) 筛选时间区间
start_time = pd.Timestamp("2025-09-25T23:00:01")
end_time   = pd.Timestamp("2025-09-26T00:06:43")
df_filtered = df[(df["timestamp"] >= start_time) & (df["timestamp"] <= end_time)]

# 3) 计算移动平均值
df_filtered["smooth"] = df_filtered["value"].rolling(window=10, center=True).mean()

# 4) 计算竖线前后均值
switch_time = pd.Timestamp("2025-09-25T23:30:01")
mean_before = df_filtered[df_filtered["timestamp"] < switch_time]["value"].mean()
mean_after  = df_filtered[df_filtered["timestamp"] >= switch_time]["value"].mean()

print(f"Mean before switch: {mean_before:.4f}")
print(f"Mean after switch : {mean_after:.4f}")

# 5) 根据数据范围设置横轴
t_min, t_max = df_filtered["timestamp"].min(), df_filtered["timestamp"].max()

fig, ax = plt.subplots(figsize=(10, 5))
# 原始数据
ax.plot(df_filtered["timestamp"], df_filtered["value"],
        marker='o', linestyle='-', linewidth=1, alpha=0.1, label="Raw")
# 平滑曲线
ax.plot(df_filtered["timestamp"], df_filtered["smooth"],
        color='blue', linewidth=2, label="Smoothed (MA)")

# 竖线和标注
ax.axvline(x=switch_time, color='red', linestyle='--', linewidth=2)

y_min, y_max = df_filtered["value"].min(), df_filtered["value"].max()
y_pos = y_min + (y_max - y_min) * 0.75
ax.annotate("Parameter Optimization",
            xy=(switch_time, y_pos),
            xytext=(switch_time + pd.Timedelta(seconds=10),
                    y_pos + (y_max - y_min) * 0.15),
            textcoords="data",
            arrowprops=dict(facecolor='red', arrowstyle="->", lw=1.5, shrinkA=0, shrinkB=3),
            ha='left', va='center', color='red', fontsize=12, fontweight='bold')

# 阴影只画到实际数据的范围
left_end = min(switch_time, t_max)
right_start = max(switch_time, t_min)
ax.axvspan(t_min, left_end, color='blue', alpha=0.05)
ax.axvspan(right_start, t_max, color='orange', alpha=0.05)

# 设置x轴范围和美化
pad = (t_max - t_min) * 0.02
ax.set_xlim(t_min - pad, t_max + pad)
ax.set_title("Value over Time", fontsize=16)
ax.set_xlabel("Time", fontsize=14)
ax.set_ylabel("Value", fontsize=14)
ax.grid(linestyle="--", alpha=0.6)

locator = mdates.AutoDateLocator()
formatter = mdates.AutoDateFormatter(locator)
ax.xaxis.set_major_locator(locator)
ax.xaxis.set_major_formatter(formatter)
fig.autofmt_xdate()

plt.tight_layout()
plt.savefig("a.png")
plt.show()
