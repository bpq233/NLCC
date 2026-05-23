import os
import csv
import numpy as np
import warnings
import argparse

from utils import (
    normalize_x_raw,
    denormalize_x,
    lhs_sampling,
)
from scipy.special import erf
from evaluate import evaluate, init_standard_params, PARAM_NAMES as ALL_PARAM_NAMES, set_active_param_names
from gp_model import MultiOutputGP
from acq import constrained_ei_1d

warnings.filterwarnings("ignore", category=UserWarning)

th_cc=0.95
min_pfeas_default = 0.01
final_pfeas = 0.8

# ---------------------------
# 原始（全量）配置：保留不变，用于从中抽取子集
# ---------------------------
# 注意：顺序需与 evaluate.PARAM_NAMES 一致
ALL_BOUNDS_LIST = [
    (4, 100),                                 # init_cwnd_m
    (int(1.25 * 256), int(2.885 * 256 + 1)),   # high_gain_m
    (int(1.05 * 256), int(1.25 * 256)),        # pacing_gain_m
    (int(0.35 * 256), int(0.75 * 256)),          # 
    (int(0.5 * 256), int(1.0 * 256)),          # 
    (int(0.25 * 256), int(1.0 * 256)),          # 
]
ALL_STANDARD_PARAMS = np.array([
    10,
    int(2.885 * 256 + 1),
    int(1.25 * 256),
    int(0.35 * 256),
    int(0.75 * 256),
    int(0.25 * 256),
])

# 其他参数：保持与原逻辑一致
N_INITIAL = 1
N_ITER = 20
LOG_FILE = "./log.csv"

evaluated_x: list[list[float]] = []       # 原始参数（未归一化，仅“活动参数”的子向量）
evaluated_y_raw: list[list[float]] = []   # 原始指标：[throughput, retrans_rate]


def normalize_targets(Y_raw: np.ndarray):
    """
    对目标做逐维 min-max 归一化到 [0,1]；
    维度含义：
      0: throughput (↑)
      1: retrans_rate (↓)
      2: delay (↓)
    将第 1、2 维反向，统一成“越大越好”。
    返回：Y_norm (已反向后的 0~1)、以及 (y_min, y_max)。
    """
    eps = 1e-8
    y_min = Y_raw.min(axis=0)
    y_max = Y_raw.max(axis=0)
    scale = np.maximum(y_max - y_min, eps)
    Y01 = (Y_raw - y_min) / scale

    # === 修改：重传率和时延都反向 ===
    Y01[:, 1] = 1.0 - Y01[:, 1]  # retrans_rate ↓
    Y01[:, 2] = 1.0 - Y01[:, 2]  # delay ↓

    return Y01.astype(np.float64), y_min, y_max


def _ensure_log_header(path: str):
    need_header = True
    if os.path.exists(path):
        try:
            need_header = os.path.getsize(path) == 0
        except Exception:
            need_header = True
    mode = "a"
    f = open(path, mode, newline="")
    writer = csv.writer(f)
    if need_header:
        writer.writerow([
            "iter",
            "params",
            "throughput_raw",
            "retrans_rate_raw",
            "delay_raw",          # === 新增：时延原始值 ===
            "ACQ_constrEI",
            "p_feas",
            "ei_best",
        ])
        f.flush()
    return f, writer

def build_candidate_points(
    X_norm,
    center_score,
    action_dim,
    total_candidates=1000000,
    random_ratio=0.7,
    local_top_k=10,
    local_sigma=0.05
):
    """
    生成候选点：
    - 80% 全局随机探索
    - 20% 在历史较好点附近局部扰动
    """
    n_random = int(total_candidates * random_ratio)
    n_local = total_candidates - n_random

    X_random = np.random.rand(n_random, action_dim)

    if len(X_norm) < local_top_k or n_local <= 0:
        return X_random

    best_indices = np.argsort(center_score)[-local_top_k:]

    local_list = []
    each_local = max(1, n_local // local_top_k)

    for idx in best_indices:
        center = X_norm[idx]

        noise = np.random.normal(
            loc=0.0,
            scale=local_sigma,
            size=(each_local, action_dim)
        )

        local_points = np.clip(center + noise, 0.0, 1.0)
        local_list.append(local_points)

    X_local = np.vstack(local_list)

    X_cand_norm = np.vstack([X_random, X_local])

    if len(X_cand_norm) > total_candidates:
        X_cand_norm = X_cand_norm[:total_candidates]

    return X_cand_norm


def _parse_active_params_from_cli(parser: argparse.ArgumentParser | None = None) -> tuple[list[str], argparse.Namespace]:
    if parser is None:
        parser = argparse.ArgumentParser()
    parser.add_argument(
        "--params",
        type=str,
        default="",
        help="逗号分隔的参数名子集（留空表示使用全部）：init_cwnd_m,high_gain_m,pacing_gain_m,bbr_cwnd_gain_m",
    )
    # 最终选择阶段的可选超参
    parser.add_argument(
        "--final_pfeas_min",
        type=float,
        default=final_pfeas,
        help="最终基于模型挑选时的最小可行概率阈值（吞吐量约束",
    )
    parser.add_argument(
        "--final_candidates",
        type=int,
        default=10000000,
        help="最终挑选阶段的随机候选点数量",
    )

    args = parser.parse_args()
    if not args.params.strip():
        return list(ALL_PARAM_NAMES), args
    # 解析并校验名称
    names = [p.strip() for p in args.params.split(",") if p.strip()]
    # 按 ALL_PARAM_NAMES 的顺序进行稳定化排序（并校验存在性）
    name_set = set(names)
    for n in names:
        if n not in ALL_PARAM_NAMES:
            raise ValueError(f"未知参数名: {n}. 允许值: {ALL_PARAM_NAMES}")
    ordered = [n for n in ALL_PARAM_NAMES if n in name_set]
    return ordered, args


def select_and_apply_final_params(
    gp: MultiOutputGP,
    bounds_list: list[tuple[float, float]],
    X_raw_hist,
    Y_raw_hist: np.ndarray,
    y_min: np.ndarray,
    y_max: np.ndarray,
    active_param_names: list[str],
    final_candidates: int = 10000000,
    random_ratio: float = 0.8,
    local_top_k: int = 100,
    local_sigma: float = 0.05,
    threshold_scale: float = 1.0,
    log_writer=None,
    log_f=None,
):
    """


    其中：
    - p_feas：吞吐量满足约束的概率 P(t >= t_threshold)
    - mu_obj：延迟和重传的综合目标，越大越好

    候选点生成：
    - 一部分全局随机采样
    - 一部分在历史较好点附近局部扰动

    不使用 top-k，只选择 final_score 最大的一个点并 evaluate 一次。
    """

    ACTION_DIM = len(bounds_list)
    eps = 1e-8

    Y_raw_hist = np.asarray(Y_raw_hist, dtype=np.float64)

    # =========================
    # 1. 设置吞吐量阈值
    # =========================
    # 用历史吞吐量的 90 分位数作为参考，比 max 更稳
    t_ref = np.percentile(Y_raw_hist[:, 0], th_cc * 100)
    t_threshold_raw = threshold_scale * t_ref

    # 映射到 GP 使用的 0~1 归一化空间
    t_threshold_norm = (t_threshold_raw - y_min[0]) / max(y_max[0] - y_min[0], eps)
    t_threshold_norm = float(np.clip(t_threshold_norm, 0.0, 1.0))

    # =========================
    # 2. 构造历史 obj，用于选择局部采样中心
    # =========================
    # retrans 越小越好，所以转成 r_inv，越大越好
    r_norm_hist = (Y_raw_hist[:, 1] - y_min[1]) / max(y_max[1] - y_min[1], eps)
    r_inv_hist = 1.0 - np.clip(r_norm_hist, 0.0, 1.0)

    # delay 越小越好，所以转成 d_inv，越大越好
    d_norm_hist = (Y_raw_hist[:, 2] - y_min[2]) / max(y_max[2] - y_min[2], eps)
    d_inv_hist = 1.0 - np.clip(d_norm_hist, 0.0, 1.0)

    # 重传 + 延迟综合目标
    obj_hist = 0.95 * r_inv_hist + 0.05 * d_inv_hist

    # =========================
    # 4. 用于局部采样中心的分数
    #    吞吐量权重大，重传/延迟权重小
    # =========================
    t_score_hist = np.clip(
        Y_raw_hist[:, 0] / max(t_threshold_raw, 1e-8),
        0.0,
        1.0
    )
    center_score = threshold_scale * t_score_hist + (1-threshold_scale) * obj_hist

    X_norm_hist = np.array(
        [normalize_x_raw(x, bounds_list) for x in X_raw_hist],
        dtype=np.float64
    )

    # =========================
    # 4. 复用 build_candidate_points 生成候选点
    # =========================
    X_cand_norm = build_candidate_points(
        X_norm=X_norm_hist,
        center_score=center_score,
        action_dim=ACTION_DIM,
        total_candidates=final_candidates,
        random_ratio=random_ratio,
        local_top_k=local_top_k,
        local_sigma=local_sigma
    )

    mu_t, std_t, mu_obj, std_obj = gp.predict(X_cand_norm)

    mu_t = np.asarray(mu_t).reshape(-1)
    std_t = np.asarray(std_t).reshape(-1)
    mu_obj = np.asarray(mu_obj).reshape(-1)
    mu_t = np.clip(mu_t, 0.0, 1.0)

    z = (mu_t - t_threshold_norm) / (std_t + eps)
    p_feas = 0.5 * (1.0 + erf(z / np.sqrt(2)))

    feasible_mask = p_feas >= final_pfeas
    if np.any(feasible_mask):
        score = mu_obj.copy() * p_feas
        score[~feasible_mask] = -np.inf

        idx = int(np.argmax(score))
    else:
        score = threshold_scale * mu_t + (1-threshold_scale) * mu_obj
        idx = int(np.argmax(score))

    x_next_norm = X_cand_norm[idx]
    x_best = denormalize_x(x_next_norm, bounds_list)
    

    # =========================
    # 10. evaluate 一次，也就是实际应用该参数
    # =========================
    y1, y2, y3, x_int, y4, y5, y6, y7 = evaluate(x_best)

    actual_feasible = y1 >= t_threshold_raw

    # =========================
    # 11. 记录日志
    # =========================
    if log_writer is not None:
        log_writer.writerow([
            "FINAL",
            x_int.tolist(),
            float(y1),
            float(y2),
            float(y3),
            float(y4),
            float(y5),
            float(y6),
            float(y7),
        ])


def dynamic_min_pfeas(it, n_iter, start=0.0, end=min_pfeas_default, power=2.0):
    if it > n_iter:
        return min_pfeas_default
    ratio = it / max(1, n_iter - 1)
    ratio = ratio ** power
    return start + ratio * (end - start)

MAX_RETRY = 5

def safe_evaluate(x):
    for attempt in range(1, MAX_RETRY + 1):
        y1, y2, y3, x_int = evaluate(x)

        # 检查是否有 None
        if any(v is None for v in [y1, y2, y3]):
            print(f"[WARN] evaluate(x) 返回 None，重试第 {attempt}/{MAX_RETRY} 次...")
            continue

        return y1, y2, y3, x_int

    # 直到 MAX_RETRY 都失败
    raise RuntimeError(f"evaluate(x) 连续 {MAX_RETRY} 次返回 None，放弃。")


def main():
    # 解析参数名子集（若为空则使用全部），并拿到最终选择的 CLI 超参
    active_param_names, cli_args = _parse_active_params_from_cli()
    active_indices = [ALL_PARAM_NAMES.index(n) for n in active_param_names]
    # 根据子集构造边界与标准参数
    bounds_list = [ALL_BOUNDS_LIST[i] for i in active_indices]
    STANDARD_PARAMS = ALL_STANDARD_PARAMS[active_indices]
    ACTION_DIM = len(bounds_list)

    # 将活动参数名通知 evaluate 模块（写 sysfs 和测量时仅操作这些参数）
    set_active_param_names(active_param_names)

    # 初始化日志
    log_f, log_writer = _ensure_log_header(LOG_FILE)

    # 初始化系统标准参数（仅对子集）
    #init_standard_params(STANDARD_PARAMS)

    # LHS 初始样本（真实评测）——仅对子集维度
    init_samples = lhs_sampling(bounds_list, N_INITIAL)
    for x in init_samples:
        y1, y2, y3, x_int, y4, y5, y6, y7 = evaluate(x)  # === 修改：拿到 y3 ===
        evaluated_x.append(x)
        evaluated_y_raw.append([y1, y2, y3])   # === 修改：存三维 ===
        log_writer.writerow([0, x_int.tolist(), float(y1), float(y2), float(y3), ""])
        log_f.flush()

    # 创建 GP（对“归一化后的目标”拟合）
    gp = MultiOutputGP(ACTION_DIM)

    for it in range(N_ITER):
        # 归一化输入 X（仅对子集）
        X_norm = np.array([normalize_x_raw(x, bounds_list) for x in evaluated_x], dtype=np.float64)

        # 归一化输出 Y（并将重传率反向）
        Y_raw = np.array(evaluated_y_raw, dtype=np.float64)
        Y_norm, y_min, y_max = normalize_targets(Y_raw)

        # 拟合 GP（目标已是 0~1 且同向）
        gp.fit(X_norm, Y_norm)

        t_max = np.percentile(Y_raw[:, 0], 100)
        t_threshold_raw = th_cc * t_max

        # 把 raw 的阈值映射到 0~1 空间： y01 = (y - y_min) / (y_max - y_min)
        eps = 1e-8
        t_threshold_norm = (t_threshold_raw - y_min[0]) / max(y_max[0] - y_min[0], eps)
        t_threshold_norm = float(np.clip(t_threshold_norm, 0.0, 1.0))


        r_inv_hist = Y_norm[:, 1]      # 1 - norm(retrans)
        d_inv_hist = Y_norm[:, 2]      # 1 - norm(delay)
        obj_hist = 0.95 * r_inv_hist + 0.05 * d_inv_hist   # 这里权重你可以改

        best_obj = float(np.nanpercentile(obj_hist, 100))

        # =========================
        # 4. 用于局部采样中心的分数
        #    吞吐量权重大，重传/延迟权重小
        # =========================
        t_score_hist = np.clip(
            Y_raw[:, 0] / max(t_threshold_raw, 1e-8),
            0.0,
            1.0
        )

        center_score = 0.95 * t_score_hist + 0.05 * obj_hist

        # =========================
        # 5. 动态 min_pfeas
        # =========================
        min_pfeas = dynamic_min_pfeas(
            it=it,
            n_iter=N_ITER,
            start=0.0,
            end=min_pfeas_default,
            power=2.0,
        )

        # =========================
        # 6. 生成候选点
        # =========================
        X_cand_norm = build_candidate_points(
            X_norm=X_norm,
            center_score=center_score,
            action_dim=ACTION_DIM,
            total_candidates=1000000,
            random_ratio=0.8,
            local_top_k=10,
            local_sigma=0.05
        )

        x_next_norm, acq_val, p_feas_best, ei_best = constrained_ei_1d(
            X_cand_norm, gp,
            t_threshold=t_threshold_norm,
            best_obj=best_obj,
            min_pfeas=min_pfeas_default,
            clip_to_unit=True
        )

        # 反归一化到原始参数空间并真实评测（仅对子集维度）
        x_next = denormalize_x(x_next_norm, bounds_list)
        y1, y2, y3, x_int, y4, y5, y6, y7 = evaluate(x_next)

        evaluated_x.append(x_next)
        evaluated_y_raw.append([y1, y2, y3])  # === 修改：存三维 ===

        log_writer.writerow([
            it + 1,
            x_int.tolist(),
            float(y1),
            float(y2),
            float(y3),         # === 新增：delay_raw ===
            float(y4),
            float(y5),
            float(y6),
            float(y7),
            float(acq_val),
            float(p_feas_best),
            float(ei_best),
        ])

        print(f"[Iter {it + 1}] names={active_param_names}, x={x_int}, "
              f"throughput={y1:.4f}, retrans_rate={y2:.6f}, "
              f"ACQ_constrEI={acq_val:.6f}, p_feas~={p_feas_best:.3f}, EI_rinv={ei_best:.6f}")

    # ---------------------------
    # 优化完成后：基于模型选择并“应用”最终参数
    # ---------------------------
    Y_raw_all = np.array(evaluated_y_raw, dtype=np.float64)
    Y_norm_all, y_min_all, y_max_all = normalize_targets(Y_raw_all)
    # final_result = select_and_apply_final_params(
    #     gp=gp,
    #     bounds_list=bounds_list,
    #     X_raw_hist=evaluated_x,
    #     Y_raw_hist=Y_raw_all,
    #     y_min=y_min,
    #     y_max=y_max,
    #     active_param_names=active_param_names,
    #     threshold_scale=0.9,
    #     log_writer=log_writer,
    #     log_f=log_f,
    # )
    # final_result = select_and_apply_final_params(
    #     gp=gp,
    #     bounds_list=bounds_list,
    #     X_raw_hist=evaluated_x,
    #     Y_raw_hist=Y_raw_all,
    #     y_min=y_min,
    #     y_max=y_max,
    #     active_param_names=active_param_names,
    #     threshold_scale=0.95,
    #     log_writer=log_writer,
    #     log_f=log_f,
    # )
    # final_result = select_and_apply_final_params(
    #     gp=gp,
    #     bounds_list=bounds_list,
    #     X_raw_hist=evaluated_x,
    #     Y_raw_hist=Y_raw_all,
    #     y_min=y_min,
    #     y_max=y_max,
    #     active_param_names=active_param_names,
    #     threshold_scale=0.98,
    #     log_writer=log_writer,
    #     log_f=log_f,
    # )
    # final_result = select_and_apply_final_params(
    #     gp=gp,
    #     bounds_list=bounds_list,
    #     X_raw_hist=evaluated_x,
    #     Y_raw_hist=Y_raw_all,
    #     y_min=y_min,
    #     y_max=y_max,
    #     active_param_names=active_param_names,
    #     threshold_scale=1.0,
    #     log_writer=log_writer,
    #     log_f=log_f,
    # )



if __name__ == "__main__":
    main()
