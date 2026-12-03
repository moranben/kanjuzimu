# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：onedir 模式，产出不含模型的程序目录。

模型不进入 exe，由安装程序单独安装到 {app}\\models 下，
这样打包产物只有几百 MB，避免每次构建都复制数 GB 权重。
"""

import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

# spec 由 PyInstaller exec 执行，没有 __file__ 也没有可靠的 SPECPATH，
# 因此用环境变量注入，未设置时回落到本项目的固定路径。
PROJ = os.environ.get("KJZ_PROJ", r"D:\WorkBuddy\2026-12-02-11-06-19\audio-translator")
SPEC_DIR = os.path.join(PROJ, "packaging")

APP_NAME = "KanJuZimu"

# 第三方二进制库：ctranslate2 的推理引擎、av 的解码库、pyaudiowpatch 的 PortAudio
binaries = []
for pkg in ("ctranslate2", "av", "pyaudiowpatch"):
    binaries += collect_dynamic_libs(pkg)

# faster-whisper 自带的 VAD 模型等资源文件
datas = collect_data_files("faster_whisper")

# 动态导入的模块，静态分析抓不到
hiddenimports = [
    "faster_whisper",
    "ctranslate2",
    "tokenizers",
    "huggingface_hub",
    "av",
    "pyaudiowpatch",
    # 设置与模型管理对话框在点击时才 import，显式声明避免漏收
    "settings",
    "settings_dialog",
    "ollama_catalog",
    "model_dialog",
    # 模型体积的本地缓存，由 model_dialog 使用
    "model_cache",
    # 进程清理与单实例：只用 ctypes 调 Win32 API，显式声明避免被裁掉
    "win_job",
    "single_instance",
]

analysis = Analysis(
    [os.path.join(PROJ, "main.py")],
    pathex=[PROJ],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "pandas",
        "scipy",
        "IPython",
        "pytest",
        "PyQt6.QtWebEngineCore",
        "PyQt6.QtWebEngineWidgets",
        "PyQt6.Qt3DCore",
        "PyQt6.QtMultimedia",
        "PyQt6.QtQuick",
        "PyQt6.QtQml",
    ],
    noarchive=False,
)

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(SPEC_DIR, "app.ico"),
    version=os.path.join(SPEC_DIR, "version_info.txt"),
)

coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)
