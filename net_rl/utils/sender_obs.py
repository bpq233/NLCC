import numpy as np
from gym import spaces

class SenderMonitorInterval():
    FEATURE_MIN_MAX = {
        "p1": (0.0, 1e12),
        "p2": (0.0, 1e12),
        "p3": (0.0, 1e12),
        "p4": (0.0, 1e12),
        "p5": (0.0, 1e12),
        "p6": (0.0, 1e12)
        # "p7": (0.0, 1e12),
        # "p8": (0.0, 1e12),
        # "p9": (0.0, 1e12),
        # "p10": (0.0, 1e12)
    }

    def __init__(self,
                 p1=0.0,
                 p2=0.0,
                 p3=0.0,
                 p4=0.0,
                 p5=0.0,
                 p6=0.0
                #  p7=0.0,
                #  p8=0.0,
                #  p9=0.0,
                #  p10=0.0
                 ):
        self.p1 = p1
        self.p2 = p2
        self.p3 = p3
        self.p4 = p4
        self.p5 = p5
        self.p6 = p6
        # self.p7 = p7
        # self.p8 = p8
        # self.p9 = p9
        # self.p10 = p10
        

    # Convert the observation parts of the monitor interval into a numpy array
    def as_array(self):
        return np.array([self.p1,
                         self.p2,
                         self.p3,
                         self.p4,
                         self.p5,
                         self.p6
                        #  self.p7,
                        #  self.p8,
                        #  self.p9,
                        #  self.p10
                         ])
        


class SenderHistory():
    def __init__(self, length):
        self.values = []
        for i in range(0, length):
            self.values.append(SenderMonitorInterval())

    def step(self, new_mi):
        self.values.pop(0)
        self.values.append(new_mi)

    def as_array(self):
        arrays = []
        for mi in self.values:
            arrays.append(mi.as_array())
        arrays = np.array(arrays).flatten()
        return arrays


def get_min_obs_vector():
    min_values = np.array([v[0] for v in SenderMonitorInterval.FEATURE_MIN_MAX.values()])
    return min_values

def get_max_obs_vector():
    max_values = np.array([v[1] for v in SenderMonitorInterval.FEATURE_MIN_MAX.values()])
    return max_values