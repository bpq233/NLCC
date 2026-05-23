import csv
import glob
import sys
import math

prefixes = [100, 200, 300, 500, 1000]

if len(sys.argv) < 3:
    print("Usage: python3 avg_afterN.py <name> <skip_lines>")
    print("Example: python3 avg_afterN.py bbr-r 20")
    sys.exit(1)

name = sys.argv[1]
skip_lines = int(sys.argv[2])

files = []

for p in prefixes:
    pattern = f"{p}-{name}.csv"
    matched = glob.glob(pattern)

    if len(matched) == 0:
        raise FileNotFoundError(f"No file matched: {pattern}")

    if len(matched) > 1:
        raise RuntimeError(f"Multiple files matched {pattern}: {matched}")

    files.append(matched[0])

print("Matched files:")
for f in files:
    print(" ", f)

all_means = []

for fn in files:
    sums = {}
    counts = {}
    data_line_no = 0

    with open(fn, "r", newline="") as f:
        reader = csv.reader(f)

        for row in reader:
            if not row:
                continue

            # 自动跳过表头
            if row[0].strip() == "iter":
                continue

            data_line_no += 1

            # 跳过前 N 行数据
            if data_line_no <= skip_lines:
                continue

            for i, x in enumerate(row):
                # 跳过 params 列，也就是 "[52, 530, ...]"
                if i == 1:
                    continue

                x = x.strip()
                if not x:
                    continue

                try:
                    v = float(x)
                except ValueError:
                    continue

                if i not in sums:
                    sums[i] = 0.0
                    counts[i] = 0

                sums[i] += v
                counts[i] += 1

    if not sums:
        raise RuntimeError(f"No valid numeric data after skipping {skip_lines} data lines in file: {fn}")

    means = {}
    for i in sorted(sums.keys()):
        means[i] = sums[i] / counts[i] if counts[i] > 0 else math.nan

    all_means.append(means)

print(f"\nColumn means after skipping {skip_lines} data lines:")
print("Order: [100, 200, 300, 500, 1000]")

# 取所有文件中出现过的列
all_cols = sorted(set().union(*[set(m.keys()) for m in all_means]))

for col in all_cols:
    values = []

    for means in all_means:
        values.append(means.get(col, math.nan))

    values_str = ",".join(
        "nan" if math.isnan(v) else f"{v:.4f}"
        for v in values
    )

    # col 从 1 开始显示，和 CSV 原始列号一致
    print(f"col{col + 1}: [{values_str}]")