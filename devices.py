# -*- coding: utf-8 -*-
"""计算设备检测：判断是否有 NVIDIA 独显及 CUDA/cuDNN 是否可用。"""

import shutil
import subprocess


def find_nvidia_gpu():
    """返回 NVIDIA 独显名称，没有则返回 None。"""
    smi = shutil.which("nvidia-smi")
    if not smi:
        # 常见安装路径兜底
        candidates = [
            r"C:\Windows\System32\nvidia-smi.exe",
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ]
        for path in candidates:
            if __import__("os").path.exists(path):
                smi = path
                break
    if not smi:
        return None

    try:
        output = subprocess.check_output(
            [smi, "--query-gpu=name,memory.total", "--format=csv,noheader"],
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).decode("utf-8", errors="ignore").strip()
        if not output:
            return None
        return output.splitlines()[0].strip()
    except Exception:
        return None


def check_cuda_ready():
    """检查 ctranslate2 是否具备 GPU 运行所需的 CUDA 12 + cuDNN 9。"""
    try:
        import ctranslate2
    except ImportError:
        return False, "ctranslate2 未安装"

    devices = ctranslate2.get_supported_compute_types("cuda")
    if devices:
        return True, "CUDA 就绪，支持: " + ", ".join(sorted(devices))
    return False, "缺少 CUDA 12 / cuDNN 9，请参考 faster-whisper 文档安装"


def available_devices():
    """返回前端可选设备列表与状态说明。

    返回: (列表 [(代码, 显示名)], 提示信息)
    """
    gpu = find_nvidia_gpu()
    devices = [("cpu", "处理器")]

    if gpu:
        ready, detail = check_cuda_ready()
        if ready:
            devices.append(("cuda", "显卡"))
            return devices, "检测到独显: {}；{}".format(gpu, detail)
        return devices, "检测到独显: {}；但{}".format(gpu, detail)

    return devices, "未检测到 NVIDIA 独显，仅支持用处理器运算"


if __name__ == "__main__":
    devices, info = available_devices()
    print("[设备检测]", info)
    print("[可选设备]", devices)
