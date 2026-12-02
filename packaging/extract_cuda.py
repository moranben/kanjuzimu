# -*- coding: utf-8 -*-
"""从 NVIDIA 的 wheel 包里提取 CUDA 运行库 dll。

CTranslate2 在 N 卡上跑推理需要 cuBLAS 与 cuDNN，这些 dll 不能靠 pip 安装到系统，
必须随程序分发并在启动时注册到 dll 搜索路径。

用法：python packaging/extract_cuda.py
"""

import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
WHEEL_DIR = os.path.join(PROJ, "build", "wheels")
OUT_DIR = os.path.join(PROJ, "build", "stage", "runtime-dll")


def main():
    if not os.path.isdir(WHEEL_DIR):
        print("未找到 wheel 目录: {}".format(WHEEL_DIR))
        return 1

    wheels = [f for f in os.listdir(WHEEL_DIR) if f.endswith(".whl")]
    if not wheels:
        print("wheel 目录为空，请先执行 pip download")
        return 1

    os.makedirs(OUT_DIR, exist_ok=True)
    total = 0
    for name in sorted(wheels):
        path = os.path.join(WHEEL_DIR, name)
        count = 0
        with zipfile.ZipFile(path) as zf:
            for member in zf.namelist():
                low = member.lower()
                # NVIDIA wheel 把运行库放在 nvidia/<组件>/bin 下
                if "/bin/" not in low or not low.endswith(".dll"):
                    continue
                target = os.path.join(OUT_DIR, os.path.basename(member))
                with zf.open(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                count += 1
                total += 1
        print("{}: 提取 {} 个 dll".format(name, count))

    size = sum(os.path.getsize(os.path.join(OUT_DIR, f)) for f in os.listdir(OUT_DIR))
    print("共 {} 个 dll，合计 {:.0f} MB -> {}".format(total, size / 1048576.0, OUT_DIR))
    return 0


if __name__ == "__main__":
    sys.exit(main())
