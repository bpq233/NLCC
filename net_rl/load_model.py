import gym
import net_env

from stable_baselines3 import SAC

env = gym.make('Network-v0')

model = SAC.load("./models/2025-12-01_07-43/sac_model_60000.zip")

obs = env.reset()
while True:
    action, _states = model.predict(obs, deterministic=False)
    print(action)
    obs, reward, terminated, info = env.step(action)
    
    if terminated:
        obs = env.reset()