# -*- coding: utf-8 -*-
"""翻译引擎配置的读写，以及 API Key 的加密存储。

密钥用 Windows DPAPI（CryptProtectData）加密后落盘，密文与当前 Windows
用户绑定：配置文件被拷到别的电脑或别的账户都解不开，避免拿走配置就盗刷额度。
DPAPI 通过 ctypes 直接调用 crypt32，不引入额外依赖。
"""

import base64
import ctypes
import json
import os
from ctypes import wintypes

import config as cfg
import paths

SETTINGS_FILE = "settings.json"

# 常见服务商预设。都走 OpenAI 兼容协议，差别只在 base_url 与模型名。
# models 只是常用候选，方便直接选；各家模型更新很快，以设置里「获取模型列表」
# 按钮拉到的在线清单为准，拉不到也可以手填。
PRESETS = {
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "qwen": {
        "name": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "models": ["qwen-plus", "qwen-turbo", "qwen-max", "qwen2.5-72b-instruct"],
    },
    "kimi": {
        "name": "Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k",
                   "kimi-latest"],
    },
    "zhipu": {
        "name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-air", "glm-4-plus", "glm-4-long"],
    },
    "silicon": {
        "name": "硅基流动",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "models": ["Qwen/Qwen2.5-7B-Instruct", "Qwen/Qwen2.5-14B-Instruct",
                   "deepseek-ai/DeepSeek-V3", "THUDM/glm-4-9b-chat"],
    },
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
    },
    "ollama_v1": {
        "name": "本机 Ollama（OpenAI 兼容）",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "models": ["qwen2.5:7b", "qwen2.5:3b"],
    },
    "custom": {
        "name": "自定义",
        "base_url": "",
        "model": "",
        "models": [],
    },
}

# 本地引擎的标识，不是预设项
LOCAL = "local"


def default_settings() -> dict:
    """返回一份默认配置（本地引擎）。"""
    return {
        "provider": LOCAL,
        "base_url": "",
        "model": "",
        "api_key_enc": "",
        "fallback_local": True,
        # 本地引擎用哪个模型，留空表示用 config.py 里的默认值
        "local_model": "",
        # 界面参数：-1 / 0 / 空串 表示还没设置过，启动时回落到 config.py 默认值
        "ui_opacity": -1,
        "ui_max_speech_sec": 0,
        "ui_min_segment_sec": 0,
        # 字幕区固定高度（像素），0 表示没设置过，取 config 里的默认值
        "ui_subtitle_height": 0,
        "ui_lang": "",
        "ui_device": "",
        # 声音来源：WASAPI 环回设备名（对应扬声器/耳机等输出设备），空表示跟随默认输出
        "ui_audio_device": "",
        # 术语表：{原文: 固定译文}，翻译时作为硬性约束注入提示词
        "terms": {},
    }


_UI_KEYS = {
    "opacity": "ui_opacity",
    "max_speech_sec": "ui_max_speech_sec",
    "min_segment_sec": "ui_min_segment_sec",
    "subtitle_height": "ui_subtitle_height",
    "lang": "ui_lang",
    "device": "ui_device",
    "audio_device": "ui_audio_device",
}


def ui_state() -> dict:
    """界面参数的当前值，没保存过的项补成 config.py 里的默认值。

    这里统一做范围校验：配置文件被手改坏、或旧版本留下来的异常值时，
    界面不会拿到越界的初值。
    """
    data = load()
    try:
        opacity = int(data.get("ui_opacity", -1))
    except (TypeError, ValueError):
        opacity = -1
    if not 0 <= opacity <= 100:
        opacity = int(round(cfg.WINDOW_OPACITY * 100))

    try:
        seconds = int(data.get("ui_max_speech_sec", 0))
    except (TypeError, ValueError):
        seconds = 0
    if not cfg.MAX_SPEECH_SEC_MIN <= seconds <= cfg.MAX_SPEECH_SEC_MAX:
        seconds = int(round(cfg.MAX_SPEECH_MS / 1000))

    try:
        min_sec = int(data.get("ui_min_segment_sec", 0))
    except (TypeError, ValueError):
        min_sec = 0
    if not cfg.MIN_SEGMENT_SEC_MIN <= min_sec <= cfg.MIN_SEGMENT_SEC_MAX:
        min_sec = int(round(cfg.MIN_SEGMENT_MS / 1000))

    try:
        area_h = int(data.get("ui_subtitle_height", 0))
    except (TypeError, ValueError):
        area_h = 0
    if not cfg.SUBTITLE_HEIGHT_MIN <= area_h <= cfg.SUBTITLE_HEIGHT_MAX:
        area_h = cfg.SUBTITLE_AREA_HEIGHT

    lang = (data.get("ui_lang") or "").strip()
    if lang not in cfg.LANG_MODELS:
        lang = cfg.SOURCE_LANG

    return {
        "opacity": opacity,
        "max_speech_sec": seconds,
        "min_segment_sec": min_sec,
        "subtitle_height": area_h,
        "lang": lang,
        # 设备是否真的可用由 devices 检测结果决定，这里只管记住用户的选择
        "device": (data.get("ui_device") or "").strip(),
        "audio_device": (data.get("ui_audio_device") or "").strip(),
    }


def save_ui(**kwargs) -> None:
    """只更新界面参数，其余配置（含加密后的密钥）原样保留。

    写盘失败不抛异常：界面参数丢一次不影响使用，不值得为它弹窗。
    """
    data = load()
    changed = False
    for name, value in kwargs.items():
        key = _UI_KEYS.get(name)
        if key is None or data.get(key) == value:
            continue
        data[key] = value
        changed = True
    if not changed:
        return
    try:
        save(data)
    except OSError:
        pass


def settings_path() -> str:
    return os.path.join(paths.user_data_dir(), SETTINGS_FILE)


# ---------------- DPAPI ----------------

class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _to_blob(data: bytes) -> _DataBlob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _take_blob(blob: _DataBlob) -> bytes:
    """读出 blob 内容并释放系统分配的内存。"""
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def _crypt32():
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    lib.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    lib.CryptProtectData.restype = wintypes.BOOL
    lib.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    lib.CryptUnprotectData.restype = wintypes.BOOL
    return lib


def encrypt_key(plain: str) -> str:
    """把明文密钥加密成 Base64 密文；空串原样返回。"""
    if not plain:
        return ""
    blob_in = _to_blob(plain.encode("utf-8"))
    blob_out = _DataBlob()
    ok = _crypt32().CryptProtectData(
        ctypes.byref(blob_in), "看剧字幕 翻译密钥", None, None, None, 0,
        ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI 加密失败，错误码 {}".format(ctypes.get_last_error()))
    return base64.b64encode(_take_blob(blob_out)).decode("ascii")


def decrypt_key(token: str) -> str:
    """把 Base64 密文还原成明文；失败时返回空串。"""
    if not token:
        return ""
    try:
        blob_in = _to_blob(base64.b64decode(token))
        blob_out = _DataBlob()
        ok = _crypt32().CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
        if not ok:
            return ""
        return _take_blob(blob_out).decode("utf-8")
    except Exception:
        return ""


# ---------------- 读写 ----------------

def load() -> dict:
    """读取配置；文件缺失或损坏时返回默认值。"""
    data = default_settings()
    path = settings_path()
    if not os.path.isfile(path):
        return data
    try:
        with open(path, "r", encoding="utf-8") as fp:
            saved = json.load(fp)
    except (OSError, ValueError):
        return data
    if isinstance(saved, dict):
        for key in data:
            if key in saved:
                data[key] = saved[key]
    if data["provider"] != LOCAL and data["provider"] not in PRESETS:
        data["provider"] = LOCAL
    return data


def save(data: dict) -> None:
    """写回配置，密钥在落盘前加密。"""
    payload = default_settings()
    payload.update({k: v for k, v in data.items() if k in payload})
    path = settings_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def resolved(data: dict) -> dict:
    """把配置补全成可直接用的四项：provider/base_url/model/api_key。

    选了预设但没有单独改过地址时，用预设里的值兜底。
    """
    provider = data.get("provider", LOCAL)
    out = {
        "provider": provider,
        "base_url": data.get("base_url", "").strip(),
        "model": data.get("model", "").strip(),
        "api_key": decrypt_key(data.get("api_key_enc", "")),
        "fallback_local": bool(data.get("fallback_local", True)),
        "is_local": provider == LOCAL,
        # 本地引擎用的模型：用户选过就用他选的，没选过回落到 config 默认值
        "local_model": (data.get("local_model") or "").strip() or cfg.OLLAMA_MODEL,
    }
    preset = PRESETS.get(provider)
    if preset:
        if not out["base_url"]:
            out["base_url"] = preset["base_url"]
        if not out["model"]:
            out["model"] = preset["model"]
        out["preset_name"] = preset["name"]
    if not out["is_local"]:
        # 自定义项允许留空 Key：本机 /v1 这类服务不需要鉴权
        out["base_url"] = out["base_url"].rstrip("/")
    return out


def describe(data: dict) -> str:
    """给界面用的一句话说明。"""
    r = resolved(data)
    if r["is_local"]:
        return "本地 " + r["local_model"]
    name = r.get("preset_name") or r["provider"]
    return "{} · {}".format(name, r["model"])


def model_options(provider: str) -> list:
    """预设里内置的模型候选，供下拉框直接选。"""
    return list((PRESETS.get(provider) or {}).get("models", []))
