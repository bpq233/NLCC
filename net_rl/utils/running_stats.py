import math

class RunningStats:
    def __init__(self, num_params, beta=0.99):
        """
        初始化基类，num_params是需要跟踪的参数的数量
        """
        self.beta = beta
        self.num_params = num_params
        self.means = [0.0] * num_params  # 每个参数的均值
        self.vars = [0.0] * num_params   # 每个参数的方差
        self.count = 0  # 数据点的数量

    def update(self, new_values):
        """
        更新均值和方差，new_values是包含新数据的列表，长度应该等于num_params
        """
        if len(new_values) != self.num_params:
            raise ValueError(f"Expected {self.num_params} values, but got {len(new_values)}.")
        
        self.count += 1
        
        for i in range(self.num_params):
            new_value = new_values[i]
            # 更新均值
            new_mean = self.beta * self.means[i] + (1 - self.beta) * new_value
            # 更新方差
            new_var = self.beta *  self.vars[i] + (1 - self.beta) * (new_value - self.means[i]) ** 2
            
            # 保存更新后的均值和方差
            self.means[i] = new_mean
            self.vars[i] = new_var

    def get_means(self):
        """返回当前所有参数的均值"""
        corrected_means = []
        for i in range(self.num_params):
            if self.count == 0:
                corrected_means.append(0.0)
            else:
                # 偏差修正：均值除以 (1 - beta^t)
                corrected_mean = self.means[i] / (1 - self.beta ** self.count) 
                corrected_means.append(corrected_mean)
        return corrected_means

    def get_std_devs(self):
        """返回当前所有参数的标准差"""
        std_devs = []
        for i in range(self.num_params):
            corrected_var = self.vars[i] / (1 - self.beta ** self.count)
            if self.count > 1:
                std_devs.append(math.sqrt(corrected_var))
            else:
                std_devs.append(0.0)  # 只有一个数据点时，标准差为0
        return std_devs

    def normalize(self, values):
        """根据当前均值和标准差进行 Z-score 归一化"""
        means = self.get_means()
        std_devs = self.get_std_devs()
        normalized_values = []
        
        for i in range(self.num_params):
            if std_devs[i] != 0:
                normalized_value = (values[i] - means[i]) / std_devs[i]
            else:
                normalized_value = 0  # 如果标准差为0，直接将数据置为0
            normalized_values.append(normalized_value)
        
        return normalized_values