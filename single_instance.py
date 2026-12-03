# -*- coding: utf-8 -*-
"""单实例互斥量。

安装程序通过 AppMutex 检查这个互斥量是否已存在，从而知道「看剧字幕还开着」并
明确提示关闭；程序自己也能据此拒绝开第二个实例——两个实例同时抓同一个输出设备
会互相抢音频，字幕会来回跳。

互斥量名必须与 packaging/installer.iss 里的 AppMutex 完全一致。
"""

import ctypes
import ctypes.wintypes as wt
import sys

MUTEX_NAME = "KanJuZimu_SingleInstance_Mutex"
ERROR_ALREADY_EXISTS = 183

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.restype = wt.HANDLE
_kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
_user32 = ctypes.WinDLL("user32", use_last_error=True)

# 持有到进程结束，提前释放会让安装程序误判程序已关闭
_handle = None


def acquire(name: str = MUTEX_NAME) -> bool:
    """尝试成为唯一实例。

    返回 True 表示本次是第一个实例；False 表示已有实例在运行。
    创建失败（极端权限问题）时放行，不因为加锁失败把程序挡在门外。
    """
    global _handle
    if sys.platform != "win32":
        return True
    try:
        handle = _kernel32.CreateMutexW(None, False, name)
    except Exception:
        return True
    if not handle:
        return True
    _handle = handle
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def warn_already_running():
    """已有实例时给一个看得见的提示（安装版没有控制台，只能弹窗）。"""
    text = ("看剧字幕已经在运行了。\n\n"
            "请先关掉正在运行的那个窗口，再重新打开。\n"
            "同时开两个会抢同一个声音设备，字幕会来回跳。")
    if sys.platform == "win32":
        _user32.MessageBoxW(None, text, "看剧字幕", 0x00000040)
    else:
        print(text)
