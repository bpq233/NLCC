import numpy as np
from scipy import special

def _std_normal_cdf(z):
    return 0.5 * (1.0 + special.erf(z / np.sqrt(2.0)))

def _std_normal_pdf(z):
    return np.exp(-0.5 * z * z) / np.sqrt(2.0 * np.pi)

def constrained_ei_1d(
    x_candidates,
    gp_model,
    t_threshold: float,
    best_obj: float,
    min_pfeas: float = 0.0,
    clip_to_unit: bool = True,
    acq_switch_threshold: float = 1e-3,
    ucb_beta: float = 2.0,
):
    mu_t, std_t, mu_obj, std_obj = gp_model.predict(x_candidates)

    mu_t = np.asarray(mu_t).reshape(-1)
    std_t = np.asarray(std_t).reshape(-1)
    mu_obj = np.asarray(mu_obj).reshape(-1)
    std_obj = np.asarray(std_obj).reshape(-1)

    if clip_to_unit:
        mu_t = np.clip(mu_t, 0.0, 1.0)
        mu_obj = np.clip(mu_obj, 0.0, 1.0)

    # 可行概率 P(t >= t_threshold)
    z_feas = np.zeros_like(mu_t)
    nz = std_t > 1e-12
    z_feas[nz] = (mu_t[nz] - t_threshold) / std_t[nz]

    p_feas = np.where(
        nz,
        _std_normal_cdf(z_feas),
        (mu_t >= t_threshold).astype(float)
    )

    # EI_obj
    improve = mu_obj - best_obj
    ei = np.zeros_like(mu_obj)

    nz2 = std_obj > 1e-12
    z = np.zeros_like(mu_obj)
    z[nz2] = improve[nz2] / std_obj[nz2]

    ei[nz2] = (
        improve[nz2] * _std_normal_cdf(z[nz2])
        + std_obj[nz2] * _std_normal_pdf(z[nz2])
    )

    ei[~nz2] = np.maximum(0.0, improve[~nz2])

    # 原始约束 EI
    acq = p_feas * ei

    using_ucb = False

    # =========================
    # 关键修改：显式处理没有可行点
    # =========================
    if min_pfeas > 0.0:
        feasible_mask = p_feas >= min_pfeas

        if np.any(feasible_mask):
            acq_masked = np.where(feasible_mask, acq, -np.inf)
            if np.max(acq_masked) < acq_switch_threshold:
                using_ucb = True
                ucb = mu_obj + ucb_beta * std_obj
                acq = ucb * p_feas
            acq_masked = np.where(feasible_mask, acq, -np.inf)
            idx = int(np.argmax(acq_masked))
        else:

            fallback_score = p_feas
            idx = int(np.argmax(fallback_score))

            print(
                f"[WARN] No candidate satisfies min_pfeas={min_pfeas:.3f}. "
                f"Fallback to max p_feas candidate: p_feas={p_feas[idx]:.3f}, "
                f"EI={ei[idx]:.6f}, ACQ={acq[idx]:.6f}"
            )
    else:
        # 不启用硬可行概率过滤，直接选 acq 最大的
        idx = int(np.argmax(acq))

    metric_val = (
        mu_obj[idx] + ucb_beta * std_obj[idx]
        if using_ucb
        else ei[idx]
    )

    return (
        x_candidates[idx],
        float(acq[idx]),
        float(p_feas[idx]),
        float(metric_val)
    )
