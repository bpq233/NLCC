# main_v4.py
# FastAPI 后端（无静态托管；tick 每秒必写历史）
# - A：整数；B/C/D：文件整数/256 显示，写回时 *256 取整
# - E/F/G：从 `cat ./metrics` 的 JSON 映射：E=throughput, F=avg_delay, G=retrans
# - 每秒 tick：无条件写入 A..G 历史 CSV（即使值不变也写一行）
# - 仅在 HIST_DIR 下创建 CSV，不会在 /sys 下创建文件
# 运行（root）：
#   cd /home/bpq/cmp
#   sudo -E HIST_DIR=/home/bpq/cmp \
#     python3 -m uvicorn main_v4:app --host 0.0.0.0 --port 8000

from __future__ import annotations
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Dict, List, Optional, Tuple
import os, csv, asyncio, subprocess, json, re
from datetime import datetime

PARAM_DIR = os.environ.get("PARAM_FILES_DIR", "/sys/module/bbr_adapt/parameters")
HIST_DIR  = os.environ.get("HIST_DIR", "/home/bpq/cmp/data")
OPT_CMD   = os.environ.get("OPT_CMD", "/usr/local/bin/optimize_params")

REAL_KEYS: Tuple[str, ...] = ("A", "B", "C", "D")
VIRTUAL_KEYS: Tuple[str, ...] = ("E", "F", "G")
PARAM_KEYS: Tuple[str, ...] = (*REAL_KEYS, *VIRTUAL_KEYS)

FILE_MAP = {
    "A": os.path.join(PARAM_DIR, "init_cwnd_m"),
    "B": os.path.join(PARAM_DIR, "high_gain_m"),
    "C": os.path.join(PARAM_DIR, "pacing_gain_m"),
    "D": os.path.join(PARAM_DIR, "bbr_cwnd_gain_m"),
}

PARAM_MAP = {
    "A": "init_cwnd_m",
    "B": "high_gain_m",
    "C": "pacing_gain_m",
    "D": "bbr_cwnd_gain_m",
}

HIST_MAP = {k: os.path.join(HIST_DIR, f"history_{k}.csv") for k in PARAM_KEYS}
auto_create_missing_files = True

METRICS_CAT_CMD = ["cat", "./metrics"]  # 必须使用 cat

class OptimizeReq(BaseModel):
    param: str
    strategy: Optional[str] = "default"

class OptimizeSomeReq(BaseModel):
    params: List[str] = Field(min_items=1, description="仅 A~D 生效，如 ['A','C']")
    strategy: Optional[str] = "default"

class ParamUpdate(BaseModel):
    A: Optional[float] = None
    B: Optional[float] = None
    C: Optional[float] = None
    D: Optional[float] = None
    # 防呆：如果前端误传 EFG，直接拒绝
    E: Optional[float] = None
    F: Optional[float] = None
    G: Optional[float] = None
    source: str = Field(default="manual")

class HistPoint(BaseModel):
    ts: str
    v: float

def _ensure_files_exist():
    os.makedirs(HIST_DIR, exist_ok=True)
    if auto_create_missing_files:
        for k in PARAM_KEYS:
            hp = HIST_MAP[k]
            if not os.path.exists(hp):
                with open(hp, "w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerow(["ts", "value"])

def _read_file_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        raise HTTPException(status_code=500, detail=f"参数文件缺失: {path}")
    except PermissionError:
        raise HTTPException(status_code=500, detail=f"无权限读取参数文件: {path}")

def _read_real_number(path: str) -> float:
    txt = _read_file_text(path)
    try:
        return float(txt)
    except ValueError:
        raise HTTPException(status_code=500, detail=f"参数文件格式错误(需为数字): {path}")

def _write_real_int(path: str, ival: int) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"{ival}\n")
    except PermissionError:
        raise HTTPException(status_code=500, detail=f"无写权限: {path}（需 root）")

def _from_file_value(k: str, raw: float) -> float:
    if k == "A":
        return float(int(round(raw)))
    elif k in ("B", "C", "D"):
        return round(float(raw) / 256.0, 2)
    return float(raw)

def _to_file_value(k: str, display_val: float) -> int:
    if k == "A":
        return int(round(float(display_val)))
    elif k in ("B", "C", "D"):
        return int(round(float(display_val) * 256.0))
    return int(round(float(display_val)))

def _read_metrics_json() -> dict:
    try:
        cp = subprocess.run(METRICS_CAT_CMD, check=True, capture_output=True, text=True, timeout=3)
    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"读取 ./metrics 失败: {e.stderr or e.stdout}")
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=500, detail="./metrics 读取超时")

    raw = (cp.stdout or "").strip()
    if not raw:
        raise HTTPException(status_code=500, detail="./metrics 为空")

    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        # 容错：从输出中提取最后一个 {...}
        candidates = re.findall(r"\{.*?\}", raw, flags=re.S)
        for chunk in reversed(candidates):
            try:
                obj = json.loads(chunk); break
            except Exception:
                continue
        else:
            raise HTTPException(status_code=500, detail=f"./metrics JSON 解析失败: {raw[:200]}")
    # 映射键必须存在
    for k in ("throughput", "avg_delay", "retrans"):
        if k not in obj: raise HTTPException(status_code=500, detail=f"./metrics 缺少键: {k}")
    return obj

def _read_virtual_values() -> Dict[str, float]:
    obj = _read_metrics_json()
    return {
        "E": float(obj["throughput"]),
        "F": float(obj["avg_delay"]),
        "G": float(obj["retrans"]),
    }

def load_params() -> Dict[str, float]:
    params: Dict[str, float] = {}
    for k in REAL_KEYS:
        raw = _read_real_number(FILE_MAP[k])
        params[k] = _from_file_value(k, raw)
    params.update(_read_virtual_values())
    return params

def save_params(params: Dict[str, float]) -> None:
    for k in REAL_KEYS:
        if k in params:
            _write_real_int(FILE_MAP[k], _to_file_value(k, params[k]))

def _append_hist(k: str, v: float) -> None:
    with open(HIST_MAP[k], "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([datetime.now().isoformat(), f"{v}"])

def _append_hist_many(keys: List[str], params: Dict[str, float], source: str = "manual") -> None:
    now_iso = datetime.now().isoformat()
    for k in keys:
        v = params[k]
        with open(HIST_MAP[k], "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([now_iso, f"{v}"])

def _init_hist_if_empty():
    virt_cache = None
    for k in PARAM_KEYS:
        hp = HIST_MAP[k]
        need_seed = True
        if os.path.exists(hp):
            try:
                with open(hp, "r", encoding="utf-8") as f:
                    need_seed = len(f.readlines()) <= 1
            except Exception:
                need_seed = True
        if need_seed:
            if k in REAL_KEYS:
                raw = _read_real_number(FILE_MAP[k]); v = _from_file_value(k, raw)
            else:
                if virt_cache is None: virt_cache = _read_virtual_values()
                v = virt_cache[k]
            _append_hist(k, v)

app = FastAPI(title="ABCD+EFG 参数后端 v5 (no static, tick=1s always)", version="5.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)

DEFAULTS: Dict[str, float] | None = None

@app.on_event("startup")
async def _startup():
    _ensure_files_exist()
    global DEFAULTS
    cur = load_params()
    DEFAULTS = {k: cur[k] for k in REAL_KEYS}
    _init_hist_if_empty()
    asyncio.create_task(_background_tick())

async def _background_tick():
    # 每秒无条件写入一行（A..G）
    while True:
        try:
            params = load_params()
            _append_hist_many(list(PARAM_KEYS), params, source="tick")
        except Exception as e:
            print("background tick error:", e)
        await asyncio.sleep(10)

@app.get("/api/params")
def get_params() -> Dict[str, float]:
    return load_params()

@app.put("/api/params")
def put_params(body: ParamUpdate) -> Dict[str, float]:
    if any(getattr(body, k, None) is not None for k in VIRTUAL_KEYS):
        raise HTTPException(status_code=400, detail="E/F/G 为只读指标，不能修改")
    params = load_params()
    changed: List[str] = []
    for k in REAL_KEYS:
        val = getattr(body, k, None)
        if val is not None:
            try:
                params[k] = float(val)
            except Exception:
                raise HTTPException(status_code=400, detail=f"{k} 需为数字")
            changed.append(k)
    if not changed:
        raise HTTPException(status_code=400, detail="未提供任何需要更新的参数（仅 A~D 可写）")
    save_params(params)
    _append_hist_many(changed, params, source=body.source or "manual")
    return load_params()

# 全局变量，保存上一次启动的进程
bopt_process: subprocess.Popen | None = None
@app.post("/api/optimize-all")
def post_optimize_all(strategy: Optional[str] = "default") -> Dict[str, float]:
    global bopt_process
    # print(list(REAL_KEYS), strategy)

    # 如果已有进程且还在运行，直接跳过
    if bopt_process is not None and bopt_process.poll() is None:
        print("bopt/main.py 正在运行，忽略本次启动")
    else:
        try:
            # 启动新进程
            bopt_process = subprocess.Popen(
                ["sudo", "python3", "bopt/main.py"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            print(f"已启动 bopt/main.py, PID={bopt_process.pid}")
        except Exception as e:
            print(f"启动 bopt/main.py 失败: {e}")

    # 不管脚本是否正在运行，都返回当前参数
    params = load_params()
    return params

@app.post("/api/optimize-some")
def post_optimize_some(body: OptimizeSomeReq) -> Dict[str, float]:
    # 收集要传递的参数名
    param_names = [PARAM_MAP[p] for p in body.params]
    print("即将传递的参数:", param_names)

    # 拼接成逗号分隔的字符串
    param_str = ",".join(param_names)

    global bopt_process

    if bopt_process is not None and bopt_process.poll() is None:
        print("bopt/main.py 正在运行，忽略本次启动")
    else:
        try:
            # 启动新进程，并把参数拼接上
            cmd = ["sudo", "python3", "bopt/main.py", "--params", param_str]
            bopt_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            print(f"已启动 bopt/main.py, PID={bopt_process.pid}, 参数={param_str}")
        except Exception as e:
            print(f"启动 bopt/main.py 失败: {e}")

    # 不管脚本是否正在运行，都返回当前参数
    params = load_params()
    return params

@app.post("/api/reset")
def post_reset() -> Dict[str, float]:
    if DEFAULTS is None:
        raise HTTPException(status_code=500, detail="默认值未初始化")
    save_params(DEFAULTS)
    for k in REAL_KEYS: _append_hist(k, DEFAULTS[k])
    return load_params()

@app.get("/api/history", response_model=List[HistPoint])
def get_history(
    param: str = Query(..., description="A-G"),
    limit: int | None = Query(None, ge=1, description="返回最近 N 条"),
):
    p = param.upper()
    if p not in PARAM_KEYS:
        raise HTTPException(status_code=400, detail=f"未知参数: {p}")
    path = HIST_MAP[p]
    if not os.path.exists(path):
        return []
    rows: List[HistPoint] = []
    with open(path, "r", encoding="utf-8") as f:
        rdr = csv.DictReader(f)
        for r in rdr:
            vtxt = r.get("value"); 
            if vtxt is None: continue
            try: v = float(vtxt)
            except Exception: continue
            rows.append(HistPoint(ts=r.get("ts", ""), v=v))
    if limit is not None and limit > 0:
        rows = rows[-limit:]
    return rows

# ===== 新增：查询是否在优化中 =====
@app.get("/api/optimize-status")
def get_optimize_status():
    global bopt_process
    running = (bopt_process is not None) and (bopt_process.poll() is None)
    pid = bopt_process.pid if running else None
    return {"running": running, "pid": pid}

# ===== 新增：终止优化进程 =====
@app.post("/api/optimize-stop")
def post_optimize_stop():
    import time, signal
    global bopt_process
    if bopt_process is None or bopt_process.poll() is not None:
        return {"stopped": False, "detail": "no running process"}

    try:
        # 先温和终止
        bopt_process.terminate()
        try:
            bopt_process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            # 再强杀
            bopt_process.kill()
            bopt_process.wait(timeout=2)
        finally:
            pass
        return {"stopped": True}
    except Exception as e:
        return {"stopped": False, "detail": str(e)}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main_v4:app", host="0.0.0.0", port=8000, reload=True)



