# -*- coding: utf-8 -*-
"""查询 GitHub 上是否有新版本。

只在启动时查一次，任何异常都静默返回 None——本地模式要求断网也能正常使用，
检查更新失败绝不能变成弹窗或拖慢启动。
"""

import json
import re
import urllib.request

import config as cfg

_USER_AGENT = "KanJuZimu/{}".format(cfg.APP_VERSION)


def parse_version(text: str):
    """把 v1.2.3 解析成 (1, 2, 3)；没有数字时返回空元组。"""
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:3]) if nums else ()


def is_newer(latest: str, current: str) -> bool:
    """latest 是否比 current 新。任何一边解析不出数字都视为不更新。"""
    a, b = parse_version(latest), parse_version(current)
    if not a or not b:
        return False
    # 补齐位数，避免 1.2 和 1.2.0 被误判
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


def _request_latest(timeout: float):
    """请求 GitHub；网络或格式异常直接抛出，供两种调用方分别处理。"""
    req = urllib.request.Request(
        cfg.UPDATE_API,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    if not isinstance(data, dict):
        raise ValueError("返回格式异常")
    return data


def _pack(data: dict):
    """把 GitHub 的发布数据压成界面需要的字段。"""
    tag = (data.get("tag_name") or "").strip()
    if not tag:
        return None
    return {
        "tag": tag,
        "name": (data.get("name") or "").strip(),
        "url": data.get("html_url") or cfg.UPDATE_PAGE,
        "notes": (data.get("body") or "").strip(),
    }


def fetch_latest(timeout: float = 6.0):
    """取最新发布信息，返回 {'tag','name','url','notes'}；失败返回 None。"""
    try:
        return _pack(_request_latest(timeout))
    except Exception:
        return None


def check(current: str = None):
    """有新版本时返回发布信息，否则返回 None（启动时的静默检查用）。"""
    info = fetch_latest()
    if not info:
        return None
    return info if is_newer(info["tag"], current or cfg.APP_VERSION) else None


def check_detailed(current: str = None, timeout: float = 6.0):
    """返回 (info, error)，供用户主动点按钮时区分「已是最新」和「网络失败」。"""
    try:
        data = _request_latest(timeout)
    except Exception as exc:
        return None, str(exc)
    info = _pack(data)
    if not info or not is_newer(info["tag"], current or cfg.APP_VERSION):
        return None, ""
    return info, ""
