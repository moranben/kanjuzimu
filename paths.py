# -*- coding: utf-8 -*-
"""运行路径统一管理：区分源码运行与安装版运行两种形态。"""

import os
import sys


def is_frozen() -> bool:
    """是否为 PyInstaller 打包后的运行环境。"""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> str:
    """程序根目录：安装版取 exe 所在目录，源码版取本文件所在目录。"""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def models_dir() -> str:
    """随安装包一起分发的本地模型目录。"""
    return os.path.join(app_dir(), "models")


def whisper_model_path(folder: str) -> str:
    """某个 whisper 模型子目录的绝对路径。"""
    return os.path.join(models_dir(), folder)


def ollama_models_dir() -> str:
    """随包的 Ollama 模型目录，与用户自己的 Ollama 完全隔离。"""
    return os.path.join(app_dir(), "ollama-models")


def whisper_model_exists(folder: str) -> bool:
    """判断本地 whisper 模型是否完整（至少要有一个 model.bin 权重文件）。"""
    d = whisper_model_path(folder)
    if not os.path.isdir(d):
        return False
    for name in os.listdir(d):
        if name.endswith(".bin"):
            return True
    return False


def user_data_dir() -> str:
    """用户数据目录，用于存放日志与崩溃记录。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "KanJuZimu")
    os.makedirs(d, exist_ok=True)
    return d


def log_dir() -> str:
    """日志目录。"""
    d = os.path.join(user_data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return d
