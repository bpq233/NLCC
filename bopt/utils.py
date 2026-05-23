import numpy as np

def normalize_x_raw(x_raw, bounds_list):
    return np.array([(x_raw[i]-lo)/(hi-lo) for i,(lo,hi) in enumerate(bounds_list)], dtype=np.float64)

def denormalize_x(x_norm, bounds_list):
    return np.array([x_norm[i]*(hi-lo)+lo for i,(lo,hi) in enumerate(bounds_list)], dtype=np.float64)

def postprocess_x_from_continuous(x):
    return np.array([int(round(v)) for v in x], dtype=int)

def lhs_sampling(bounds_list, n_samples):
    dim = len(bounds_list)
    mat = np.empty((n_samples, dim))
    for i, (lo, hi) in enumerate(bounds_list):
        pts = np.linspace(lo, hi, n_samples + 1)
        centers = (pts[:-1] + pts[1:]) / 2
        np.random.shuffle(centers)
        mat[:, i] = centers
    for i, (lo, hi) in enumerate(bounds_list):
        np.clip(mat[:, i], lo, hi, out=mat[:, i])
    return mat

