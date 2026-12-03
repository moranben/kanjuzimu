# -*- coding: utf-8 -*-
"""Ollama 服务管理：检测已运行的服务，必要时拉起本机 ollama.exe，退出时清理。

安装版不要求用户手动启动 Ollama：程序启动时自动确保服务就绪，关闭时收掉自己拉起的进程。
若用户机器上已有 Ollama 托盘程序在跑，则直接复用，不动别人的进程。
"""

import json
import os
import shutil
import subprocess
import time
import urllib.request

import config as cfg
import paths
import win_job

# Windows 下隐藏控制台窗口
_CREATE_NO_WINDOW = 0x08000000
_SERVE_LOG = "ollama_serve.log"

# 记录由本程序拉起的服务进程，供退出时统一清理。
# 用列表而不是单个变量：服务可能被重新拉起多次，单变量会丢掉前面的句柄，
# 那几份就再也按 PID 收不掉了。
_spawned_procs = []


def find_exe():
    """依次从 PATH、官方默认安装目录查找 ollama.exe。"""
    found = shutil.which("ollama")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA") or ""
    pf = os.environ.get("ProgramFiles") or ""
    pfx86 = os.environ.get("ProgramFiles(x86)") or ""
    for cand in (
        os.path.join(local, "Programs", "Ollama", "ollama.exe"),
        os.path.join(pf, "Ollama", "ollama.exe"),
        os.path.join(pfx86, "Ollama", "ollama.exe"),
    ):
        if cand and os.path.isfile(cand):
            return cand
    return None


def _get_json(url: str, timeout: float):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def is_alive(timeout: float = 2.0) -> bool:
    """服务是否已在监听。"""
    try:
        _get_json(cfg.OLLAMA_HOST + "/api/tags", timeout)
        return True
    except Exception:
        return False


def list_models(timeout: float = 3.0):
    """列出服务当前可用的模型名。"""
    try:
        data = _get_json(cfg.OLLAMA_HOST + "/api/tags", timeout)
        return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return []


def has_model(name: str = None) -> bool:
    """指定翻译模型是否已就位，忽略 :latest 后缀差异。"""
    name = (name or cfg.OLLAMA_MODEL).strip()
    target = name if ":" in name else name + ":latest"
    for item in list_models():
        full = item if ":" in item else item + ":latest"
        if full == target:
            return True
    return False


def _tail(path: str, lines: int = 6) -> str:
    """取文件末尾若干行，用于把服务端错误反馈到界面。"""
    try:
        with open(path, "rb") as fp:
            data = fp.read()[-4096:]
        text = data.decode("utf-8", "ignore").strip().splitlines()
        return " / ".join(text[-lines:])
    except OSError:
        return ""


def ensure_ready(log=print, wait_seconds: int = 90):
    """确保翻译服务可用。

    返回 (是否可用, 本次启动的进程对象或 None, 说明)。
    进程对象非 None 表示由本程序拉起，程序退出时需要关闭。
    """
    if is_alive():
        return True, None, "复用已在运行的翻译服务"

    exe = find_exe()
    if not exe:
        return False, None, "未找到 Ollama，请重新运行安装程序"

    env = os.environ.copy()
    # 固定端口与模型目录，避免与用户自己安装的 Ollama 互相干扰
    env["OLLAMA_HOST"] = "127.0.0.1:{}".format(cfg.OLLAMA_PORT)
    if cfg.MODELS_DIR:
        env["OLLAMA_MODELS"] = cfg.MODELS_DIR

    log_path = os.path.join(paths.log_dir(), _SERVE_LOG)
    try:
        sink = open(log_path, "ab")
    except OSError:
        sink = subprocess.DEVNULL

    try:
        proc = subprocess.Popen(
            [exe, "serve"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            creationflags=_CREATE_NO_WINDOW,
        )
    except OSError as exc:
        return False, None, "启动翻译服务失败：{}".format(exc)
    finally:
        if sink is not subprocess.DEVNULL:
            sink.close()

    # 绑进作业对象：主程序被强制结束（安装程序关闭旧版本、任务管理器结束）时，
    # 这里的 finally 跑不到，靠作业对象让系统连带收掉 serve，避免留下孤儿进程
    # 一直占着模型文件，导致下次安装提示「文件正在使用」。
    if not win_job.attach(proc):
        log("[服务] 未能绑定进程组，退出时仍会尝试手动关闭")

    log("正在启动本地翻译服务，首次加载模型约需十几秒...")
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            # 进程退出：多半是端口已被另一个实例占用
            if is_alive():
                return True, None, "端口已有其他 Ollama 实例在服务"
            return False, None, "翻译服务异常退出：{}".format(_tail(log_path) or "见日志")
        if is_alive(timeout=1.0):
            _spawned_procs.append(proc)
            return True, proc, "已启动本地翻译服务"
        time.sleep(0.5)

    return False, proc, "等待翻译服务就绪超时，请检查日志"


def stop(proc):
    """关闭由本程序拉起的服务进程树，不影响用户自己启动的实例。"""
    if proc is None or proc.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
            timeout=10,
        )
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def stop_spawned():
    """关闭由本程序拉起的服务，程序退出时调用。

    只按 PID 收自己有句柄的进程，用户自己启动的 Ollama（桌面版、命令行）一律不碰。
    程序启动时若发现服务已在运行就直接复用，那种情况这里没有可收的进程，退出时
    那个服务继续跑着，属于预期行为。
    """
    global _spawned_procs
    procs, _spawned_procs = _spawned_procs, []
    for proc in procs:
        stop(proc)


def pull_model(name: str = None, on_progress=None, host: str = None):
    """拉取翻译模型，支持进度回调。

    on_progress(已完成字节, 总字节, 当前状态) 最多每秒回调一次，用于界面显示进度。
    返回 (是否成功, 说明)。
    """
    name = name or cfg.OLLAMA_MODEL
    base = (host or cfg.OLLAMA_HOST).rstrip("/")
    payload = json.dumps({"model": name, "stream": True}).encode("utf-8")
    req = urllib.request.Request(
        base + "/api/pull",
        data=payload,
        headers={"Content-Type": "application/json"},
    )

    layers = {}
    last = 0.0
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            for raw in resp:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    info = json.loads(raw.decode("utf-8"))
                except ValueError:
                    continue
                if info.get("error"):
                    return False, "下载失败：{}".format(info["error"])

                digest = info.get("digest")
                total = info.get("total")
                if digest and total:
                    layers[digest] = (info.get("completed") or 0, total)

                now = time.time()
                if on_progress and now - last >= 1.0:
                    done = sum(part for part, _ in layers.values())
                    overall = sum(size for _, size in layers.values())
                    on_progress(done, overall, info.get("status", ""))
                    last = now
    except Exception as exc:
        return False, "下载失败：{}".format(exc)

    return True, "翻译模型下载完成"
