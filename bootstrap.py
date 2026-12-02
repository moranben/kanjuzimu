# -*- coding: utf-8 -*-
"""启动自检：检查并自动补全运行所需的全部依赖。

检查项：
1. Python 依赖包
2. Ollama 程序
3. Ollama 服务
4. qwen2.5 翻译模型
5. faster-whisper 转录模型（small.en 与 small）

用法：
    python bootstrap.py          # 执行自检与补全
    python bootstrap.py --check  # 只检查不安装
"""

import importlib.util
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import config as cfg

CHECK_ONLY = "--check" in sys.argv

# Python 依赖：导入名 -> pip 包名
PYTHON_PACKAGES = {
    "numpy": "numpy",
    "pyaudiowpatch": "pyaudiowpatch==0.2.12.9",
    "faster_whisper": "faster-whisper>=1.1.0",
    "PyQt6": "PyQt6>=6.6.0",
    "ollama": "ollama>=0.5.0",
}

OLLAMA_EXE = Path.home() / "AppData" / "Local" / "Programs" / "Ollama" / "ollama.exe"
HF_CACHE = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
WHISPER_MODELS = ["faster-whisper-small.en", "faster-whisper-small"]


def say(msg):
    print(msg, flush=True)


def check_python_packages():
    """检查 Python 依赖，缺失则 pip 安装。"""
    say("[1/5] 检查 Python 依赖...")
    missing = []
    for import_name, pip_name in PYTHON_PACKAGES.items():
        if importlib.util.find_spec(import_name) is None:
            missing.append(pip_name)

    if not missing:
        say("      Python 依赖齐全")
        return True

    if CHECK_ONLY:
        say("      缺少: " + ", ".join(missing))
        return False

    say("      缺少 {} 个依赖，正在安装...".format(len(missing)))
    for pip_name in missing:
        say("      安装 {}".format(pip_name))
        try:
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", "-i", "https://pypi.org/simple", pip_name]
            )
        except subprocess.CalledProcessError as exc:
            say("      [错误] 安装 {} 失败: {}".format(pip_name, exc))
            return False
    say("      Python 依赖安装完成")
    return True


def check_ollama_program():
    """检查 Ollama 程序是否已安装。"""
    say("[2/5] 检查 Ollama 程序...")
    if OLLAMA_EXE.exists():
        say("      Ollama 已安装: {}".format(OLLAMA_EXE))
        return True

    say("      未检测到 Ollama")
    if CHECK_ONLY:
        return False

    say("      请手动安装: https://ollama.com/download")
    say("      下载 Windows 安装包后双击安装，然后重新运行本程序")
    return False


def ollama_alive():
    """Ollama 服务是否在运行。"""
    try:
        with urllib.request.urlopen(cfg.OLLAMA_HOST + "/api/tags", timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def start_ollama():
    """后台启动 Ollama 服务。"""
    env = os.environ.copy()
    env["OLLAMA_MODELS"] = cfg.MODELS_DIR
    subprocess.Popen(
        [str(OLLAMA_EXE), "serve"],
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(20):
        time.sleep(0.5)
        if ollama_alive():
            return True
    return False


def check_ollama_service():
    """检查 Ollama 服务，未运行则启动。"""
    say("[3/5] 检查 Ollama 服务...")
    if ollama_alive():
        say("      Ollama 服务已在运行")
        return True

    if CHECK_ONLY:
        say("      服务未运行")
        return False

    say("      服务未运行，正在启动...")
    if start_ollama():
        say("      Ollama 服务已启动")
        return True
    say("      [错误] Ollama 服务启动失败")
    return False


def check_ollama_model():
    """检查 qwen2.5 翻译模型，缺失则拉取。"""
    say("[4/5] 检查翻译模型 {}...".format(cfg.OLLAMA_MODEL))
    if not ollama_alive():
        say("      [跳过] Ollama 服务未运行")
        return False

    try:
        with urllib.request.urlopen(cfg.OLLAMA_HOST + "/api/tags", timeout=5) as resp:
            import json
            data = json.loads(resp.read().decode("utf-8"))
        names = [m.get("name", "") for m in data.get("models", [])]
        if any(name.startswith(cfg.OLLAMA_MODEL) for name in names):
            say("      翻译模型已就绪")
            return True
    except Exception as exc:
        say("      [错误] 查询模型列表失败: {}".format(exc))
        return False

    say("      未发现模型 {}".format(cfg.OLLAMA_MODEL))
    if CHECK_ONLY:
        return False

    # C 盘空间不足时模型下载会损坏，先检查并提示改用 D 盘
    import shutil
    free_gb = shutil.disk_usage(cfg.MODELS_DIR).free / (1024 ** 3)
    if free_gb < 6:
        say("      [警告] 模型目录剩余空间 {:.1f}GB，不足 6GB，下载可能失败".format(free_gb))

    say("      正在拉取模型（首次约 4.7GB，请耐心等待）...")
    env = os.environ.copy()
    env["OLLAMA_MODELS"] = cfg.MODELS_DIR
    try:
        subprocess.check_call([str(OLLAMA_EXE), "pull", cfg.OLLAMA_MODEL], env=env)
        say("      翻译模型拉取完成")
        return True
    except subprocess.CalledProcessError as exc:
        say("      [错误] 模型拉取失败: {}".format(exc))
        return False


def check_whisper_models():
    """检查 faster-whisper 模型缓存，缺失则通过下载脚本触发。"""
    say("[5/5] 检查转录模型...")
    missing = []
    for name in WHISPER_MODELS:
        # 缓存目录名带 Systran-- 前缀
        cache_dir = HF_CACHE / ("models--Systran--" + name)
        if not cache_dir.exists():
            missing.append(name)

    if not missing:
        say("      转录模型齐全")
        return True

    say("      缺少: " + ", ".join(missing))
    if CHECK_ONLY:
        return False

    # faster-whisper 首次加载会自动下载，这里预热一次
    say("      正在下载转录模型...")
    env = os.environ.copy()
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    code = (
        "from faster_whisper import WhisperModel; "
        + "; ".join(
            "WhisperModel('{}', device='cpu', compute_type='int8')".format(
                n.replace("faster-whisper-", "")
            )
            for n in missing
        )
    )
    try:
        subprocess.check_call([sys.executable, "-c", code], env=env)
        say("      转录模型下载完成")
        return True
    except subprocess.CalledProcessError as exc:
        say("      [错误] 转录模型下载失败: {}".format(exc))
        say("      可手动执行: HF_ENDPOINT=https://hf-mirror.com python -c "
            "\"from faster_whisper import WhisperModel; WhisperModel('small')\"")
        return False


def main():
    say("=" * 50)
    say("运行环境自检" + ("（仅检查）" if CHECK_ONLY else "（自动补全）"))
    say("=" * 50)

    results = []
    results.append(check_python_packages())
    results.append(check_ollama_program())
    results.append(check_ollama_service())
    results.append(check_ollama_model())
    results.append(check_whisper_models())

    say("=" * 50)
    failed = results.count(False)
    if failed == 0:
        say("自检完成：全部就绪")
        return 0
    say("自检完成：{} 项未通过，请按提示处理".format(failed))
    return 1


if __name__ == "__main__":
    sys.exit(main())
