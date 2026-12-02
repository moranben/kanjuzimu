# -*- coding: utf-8 -*-
"""Ollama 官方模型库的清单抓取，以及本机模型的删除。

模型清单不写死在程序里，而是从 ollama.com 的库页面解析——官方上新模型后不用改代码
就能看到。断网或页面改版导致解析失败时，回落到内置的常用清单，功能不至于完全不可用。

页面结构（2026-12 实测）：
  - 库首页 /library 里每个模型是一个链接 href="/library/<名称>"
  - 模型详情页 /library/<名称> 里每个参数版本是 href="/library/<名称>:<标签>"，
    后面紧跟体积文本，如 1.9GB
"""

import json
import re
import urllib.request

import config as cfg

LIBRARY_URL = "https://ollama.com/library"
MODEL_URL = "https://ollama.com/library/{}"
# 不带 UA 会被挡
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KanJuZimu/1.0"

# 断网时的兜底清单：中文场景下比较常用的几个
FALLBACK_MODELS = [
    "qwen2.5", "qwen2.5-coder", "qwen3", "llama3.1", "llama3.2",
    "gemma2", "gemma3", "mistral", "phi4", "deepseek-r1", "glm4", "yi",
]

_NAME_RE = re.compile(r'href="/library/([A-Za-z0-9._-]+)"')
_DESC_RE = re.compile(r'<meta name="description" content="([^"]{0,400})')


def _fetch(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def parse_library(html: str):
    """从库首页解析出模型名列表（去重、保持页面顺序）。"""
    names = []
    seen = set()
    for name in _NAME_RE.findall(html):
        if name in seen or name in ("library", "search"):
            continue
        seen.add(name)
        names.append(name)
    return names


def fetch_library(timeout: float = 15.0):
    """返回 (模型名列表, 说明)。网络失败时用内置清单兜底。"""
    try:
        names = parse_library(_fetch(LIBRARY_URL, timeout))
        if names:
            return names, "在线清单：{} 个模型".format(len(names))
        raise ValueError("页面里没有解析到模型")
    except Exception as exc:
        return list(FALLBACK_MODELS), "离线清单（{}）".format(str(exc)[:60])


def parse_tags(html: str, name: str):
    """解析某个模型的所有参数版本，返回 [{'tag':..., 'size':...}]。

    每个标签在页面里出现两次（窄屏卡片与宽屏表格），取第一次即可；体积紧跟在
    卡片里的标签名后面，形如「4.7GB · 32K context window · Text」。
    """
    pattern = re.compile(r'href="/library/' + re.escape(name) + r':([A-Za-z0-9._-]+)"')
    out = []
    seen = set()
    for match in pattern.finditer(html):
        tag = match.group(1)
        if tag in seen:
            continue
        seen.add(tag)
        tail = html[match.end():match.end() + 600]
        size = re.search(r"(\d+(?:\.\d+)?\s?(?:GB|MB))", tail)
        out.append({"tag": tag, "size": size.group(1) if size else ""})
    return out


def fetch_model(name: str, timeout: float = 15.0):
    """返回 (tags, 描述)。抓不到就给一个 latest 兜底。"""
    try:
        html = _fetch(MODEL_URL.format(name), timeout)
    except Exception as exc:
        return [{"tag": "latest", "size": ""}], "无法获取详情：{}".format(str(exc)[:60])
    tags = parse_tags(html, name)
    if not tags:
        tags = [{"tag": "latest", "size": ""}]
    desc = ""
    match = _DESC_RE.search(html)
    if match:
        desc = match.group(1)
        for src, dst in (("&#39;", "'"), ("&quot;", '"'), ("&amp;", "&"),
                         ("&lt;", "<"), ("&gt;", ">")):
            desc = desc.replace(src, dst)
    return tags, desc.strip()


def pick_default_size(tags):
    """从版本列表里挑默认下载版本的体积：latest 优先，其次第一个带体积的版本。"""
    for info in tags:
        if info.get("tag") == "latest" and info.get("size"):
            return info["size"]
    for info in tags:
        if info.get("size"):
            return info["size"]
    return ""


def size_label(tags) -> str:
    """给界面用的体积文字；只有 cloud 标签的云端推理模型没有本地体积，返回「云端」。"""
    size = pick_default_size(tags)
    if size:
        return size
    if any((info.get("tag") or "").startswith("cloud") for info in tags):
        return "云端"
    return ""


def fetch_size_label(name: str, timeout: float = 10.0) -> str:
    """取某个模型默认版本的体积文字（如 4.7GB、云端）；拿不到返回空串。

    库首页不含体积，只有模型详情页才有，所以这里要单独抓一次详情页。
    """
    try:
        tags, _ = fetch_model(name, timeout)
    except Exception:
        return ""
    return size_label(tags)


def delete_model(name: str, host: str = None, timeout: float = 20.0):
    """删除本机已安装的模型，失败时抛异常。"""
    base = (host or cfg.OLLAMA_HOST).rstrip("/")
    payload = json.dumps({"model": name}).encode("utf-8")
    req = urllib.request.Request(
        base + "/api/delete",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="DELETE",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()
