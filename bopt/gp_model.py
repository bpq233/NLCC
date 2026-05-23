import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import Matern, WhiteKernel, ConstantKernel as C

class MultiOutputGP:
    def __init__(self, action_dim):
        self.action_dim = action_dim
        kernel = C(1.0,(1e-3,1e3)) * Matern(length_scale=np.ones(action_dim), nu=2.5) + WhiteKernel(1e-5)
        self.gp_thr = GaussianProcessRegressor(kernel=kernel, alpha=1e-3, normalize_y=True, n_restarts_optimizer=5)
        
        # === 修改 1：第二个 GP 改名为 gp_obj，用来拟合“综合目标”（重传+时延） ===
        self.gp_obj = GaussianProcessRegressor(kernel=kernel, alpha=1e-3, normalize_y=True, n_restarts_optimizer=5)

    def fit(self, X, Y):
        """
        Y 需为“归一化 + 同向（越大越好）”后的目标：
          - Y[:, 0] 为 throughput 的 [0,1] 缩放
          - Y[:, 1] 为 (1 - norm(retrans_rate)) 的 [0,1] 缩放
          - Y[:, 2] 为 (1 - norm(delay)) 的 [0,1] 缩放

        本类内部构造综合目标：
          obj = 0.5 * Y[:, 1] + 0.5 * Y[:, 2]
        然后分别对：
          - 吞吐量 Y[:, 0]
          - 综合目标 obj
        拟合两个独立的 GP。
        """
        # === 修改 2：拆出三维，并构造综合目标 obj ===
        y_thr = Y[:, 0]
        r_inv = Y[:, 1]
        d_inv = Y[:, 2]
        obj = 0.5 * r_inv + 0.5 * d_inv   # 想调权重就在这里改

        # === 修改 3：分别拟合吞吐量和综合目标 ===
        self.gp_thr.fit(X, y_thr)
        self.gp_obj.fit(X, obj)

    def predict(self, X):
        # === 修改 4：第二个 GP 返回的是“综合目标”的预测 ===
        mu_thr, sigma_thr = self.gp_thr.predict(X, return_std=True)
        mu_obj, sigma_obj = self.gp_obj.predict(X, return_std=True)

        # 返回顺序要和 constrained_ei_1d 里一致：
        # mu_t, std_t, mu_obj, std_obj
        return mu_thr, sigma_thr, mu_obj, sigma_obj
