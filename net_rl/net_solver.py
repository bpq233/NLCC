import os
import sys
import inspect
import net_env

import gym

from datetime import datetime
from stable_baselines3 import PPO
from stable_baselines3 import SAC
from stable_baselines3 import DQN
from utils.simple_arg_parse import arg_or_default

import warnings
warnings.filterwarnings("ignore", category=UserWarning)

env = gym.make('Network-v0')

# save_dir = "./models/"
today_date = datetime.now().strftime("%Y-%m-%d_%H-%M")
log_dir = f"./log/{today_date}/"
os.makedirs(log_dir, exist_ok=True)

model = SAC("MlpPolicy", env, verbose=1, tensorboard_log=log_dir, device="cpu")
total_timesteps = 1000000
save_interval = 1000  # 每10000步保存一次模型

# 生成保存路径
save_dir = f"./models/{today_date}/"

# 如果文件夹不存在，创建它
os.makedirs(save_dir, exist_ok=True)

print(f"Model will be saved to: {save_dir}")

for i in range(total_timesteps // save_interval):
    # 假设你的 model 是已经初始化的模型
    model.learn(total_timesteps=save_interval, reset_num_timesteps=False)
    
    # 保存模型
    model.save(os.path.join(save_dir, f"sac_model_{i * save_interval}"))
    print(f"Model saved at step {i * save_interval}")