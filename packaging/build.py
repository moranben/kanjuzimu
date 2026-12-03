# -*- coding: utf-8 -*-
"""一键构建「看剧字幕」安装包。

流程：图标 -> PyInstaller 打包 -> 提取 CUDA 运行库 -> Inno Setup 编译。
模型文件不打进 exe，由安装脚本从 build\\stage 与指定目录复制。

用法：python packaging/build.py [--skip-cuda]
"""

import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
BUILD = os.path.join(PROJ, "build")

ISCC_CANDIDATES = (
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
)


def run(cmd):
    print("\n>>> {}".format(" ".join(cmd)))
    subprocess.check_call(cmd, cwd=PROJ)


def find_iscc():
    for path in ISCC_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def check_versions():
    """构建前三处版本号必须一致，防止改了代码却忘了升版本。

    version_info.txt 用四段式（1.1.0.0），比较时去掉末尾的 .0。
    """
    sources = (
        ("config.py", os.path.join(PROJ, "config.py"), r'^APP_VERSION\s*=\s*"([^"]+)"'),
        ("installer.iss", os.path.join(HERE, "installer.iss"),
         r'#define MyAppVersion\s+"([^"]+)"'),
        ("version_info.txt", os.path.join(HERE, "version_info.txt"),
         r"StringStruct\('FileVersion', '([^']+)'\)"),
    )
    found = {}
    for name, path, pattern in sources:
        with open(path, "r", encoding="utf-8-sig") as fp:
            match = re.search(pattern, fp.read(), re.MULTILINE)
        found[name] = match.group(1) if match else ""
    version = found["version_info.txt"]
    if version.count(".") == 3 and version.endswith(".0"):
        version = version.rsplit(".", 1)[0]
        found["version_info.txt"] = version

    if not all(found.values()) or len(set(found.values())) != 1:
        print("[错误] 版本号不一致：{}".format(found))
        print("请同时更新 config.py、packaging/installer.iss、packaging/version_info.txt")
        return False
    print("版本号一致：{}".format(version))
    return True


def main():
    if not check_versions():
        return 1
    skip_cuda = "--skip-cuda" in sys.argv
    python = sys.executable

    # 1. 图标
    icon = os.path.join(HERE, "app.ico")
    if not os.path.isfile(icon):
        run([python, os.path.join(HERE, "make_icon.py"), icon])
    else:
        print("图标已存在，跳过生成")

    # 2. 主程序
    run([
        python, "-m", "PyInstaller", os.path.join(HERE, "app.spec"),
        "--noconfirm",
        "--distpath", os.path.join(BUILD, "dist"),
        "--workpath", os.path.join(BUILD, "work"),
    ])

    # 3. CUDA 运行库
    wheels = os.path.join(BUILD, "wheels")
    has_wheels = os.path.isdir(wheels) and any(
        f.endswith(".whl") for f in os.listdir(wheels))
    if skip_cuda:
        print("按参数跳过 CUDA 运行库")
    elif has_wheels:
        run([python, os.path.join(HERE, "extract_cuda.py")])
    else:
        print("[警告] 未找到 wheel，跳过 CUDA 运行库，N 卡用户只能用 CPU 识别")

    # 4. 安装包
    iscc = find_iscc()
    if not iscc:
        print("[错误] 未找到 Inno Setup 的 ISCC.exe，请先安装 Inno Setup 6")
        return 1
    run([iscc, os.path.join(HERE, "installer.iss")])

    print("\n构建完成，安装包位于: {}".format(os.path.join(BUILD, "installer")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
