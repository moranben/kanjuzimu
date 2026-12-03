# -*- coding: utf-8 -*-
"""把子进程绑进 Windows 作业对象，父进程消失时连带清理。

程序会拉起 ollama serve 作为翻译服务。正常退出时 stop_spawned() 会关掉它，但如果
主程序被强制结束（安装程序关闭旧版本、任务管理器结束进程、崩溃），清理代码来不及
执行，ollama 就成了孤儿进程，一直占着模型文件直到用户自己发现。

这里给作业对象设置 JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE：只要作业句柄被关闭，成员
进程全部由系统终止。句柄随主进程退出而释放，所以主程序以任何方式消失，子进程都会
被一起带走，不依赖 finally 有没有跑到。
"""

import ctypes
import ctypes.wintypes as wt
import sys

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateJobObjectW.restype = wt.HANDLE
_kernel32.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
_kernel32.SetInformationJobObject.restype = wt.BOOL
_kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
_kernel32.AssignProcessToJobObject.restype = wt.BOOL
_kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
_kernel32.CloseHandle.argtypes = [wt.HANDLE]

# 全程持有，不能关闭：一关就等于立刻杀掉所有成员
_job = None
_warned = False


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _ensure_job():
    """建一次作业对象并设好「句柄关闭即杀成员」，失败返回 None。"""
    global _job, _warned
    if _job is not None:
        return _job
    try:
        handle = _kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW 失败")
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _kernel32.SetInformationJobObject(
                handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info), ctypes.sizeof(info)):
            _kernel32.CloseHandle(handle)
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject 失败")
        _job = handle
        return _job
    except Exception as exc:
        if not _warned:
            _warned = True
            print("[进程] 作业对象不可用，子进程不会自动清理: {}".format(exc))
        return None


def attach(proc) -> bool:
    """把 Popen 拉起的进程加入作业对象；成功返回 True。

    绑定后该进程及其后续派生的子进程都归作业管，主程序一退出全部终止。
    系统限制（例如已处于不支持嵌套的旧作业里）导致失败时返回 False，
    调用方继续按原方式在退出时手动停止即可。
    """
    if sys.platform != "win32" or proc is None:
        return False
    job = _ensure_job()
    if not job:
        return False
    handle = getattr(proc, "_handle", None)
    if not handle:
        return False
    try:
        return bool(_kernel32.AssignProcessToJobObject(job, wt.HANDLE(int(handle))))
    except Exception:
        return False
