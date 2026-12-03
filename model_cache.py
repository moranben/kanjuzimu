# -*- coding: utf-8 -*-
"""模型体积的本地缓存。

官方库首页不含体积，每个模型的体积都要单独请求一次详情页；库里有两百多个模型，
每次打开对话框都从头抓一遍既慢又浪费。所以第一次查到后落盘，下次先用缓存显示，
再由界面在后台按需刷新。

缓存放在用户数据目录（%LOCALAPPDATA%\\KanJuZimu），与程序安装位置无关；删掉这个
文件只会让体积重新抓一次，不影响其他配置。
"""

import json
import os
import threading
import time

import paths

CACHE_NAME = "model_sizes.json"
MAX_ENTRIES = 2000
# 「4.7GB」「274MB」「云端」这类短文本，超长的视为脏数据
MAX_LEN = 16

_lock = threading.Lock()


def cache_path() -> str:
    """缓存文件绝对路径。"""
    return os.path.join(paths.user_data_dir(), CACHE_NAME)


def load() -> dict:
    """读出缓存，返回 {模型名: 体积文本}。

    文件缺失、损坏、字段类型不对时一律返回空字典——缓存只是加速手段，
    任何异常都不该影响模型列表本身。
    """
    try:
        with open(cache_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    sizes = data.get("sizes")
    if not isinstance(sizes, dict):
        return {}
    out = {}
    for name, size in sizes.items():
        if not isinstance(name, str) or not isinstance(size, str):
            continue
        name, size = name.strip(), size.strip()
        if not name or len(name) > 100 or not size or len(size) > MAX_LEN:
            continue
        out[name] = size
        if len(out) >= MAX_ENTRIES:
            break
    return out


def load_updated() -> str:
    """缓存最后一次写入的时间文本，读不到返回空串。"""
    try:
        with open(cache_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    stamp = data.get("updated")
    return stamp if isinstance(stamp, str) else ""


def save(sizes: dict) -> bool:
    """整份写回；失败返回 False，不抛异常。

    先写临时文件再 os.replace，避免写到一半被中断留下半个坏文件。
    """
    payload = {
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        # 与 load 用同一套过滤条件，脏值不写进文件
        "sizes": {k: v for k, v in sizes.items()
                  if isinstance(k, str) and isinstance(v, str)
                  and k.strip() and v.strip() and len(v.strip()) <= MAX_LEN},
    }
    path = cache_path()
    tmp = path + ".tmp"
    try:
        with _lock:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
