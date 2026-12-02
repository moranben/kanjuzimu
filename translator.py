# -*- coding: utf-8 -*-
"""字幕翻译层：本地 Ollama 与云端 OpenAI 兼容服务双引擎。

两个引擎共用同一套提示词，差异只在请求格式：
  - 本地 Ollama 走私有 /api/chat（不能用 ollama 客户端库，它会附加空的 tools
    字段，导致本机 0.40.19 的 llama-server 启动崩溃 exit status 5）
  - 云端走标准的 /v1/chat/completions，DeepSeek、通义千问、Kimi、智谱、
    硅基流动、OpenAI、Groq 以及本机 Ollama 的 /v1 端点都适用

Translator 负责按配置选引擎；云端出错时自动回落本地，并把状态置为降级，
避免每一句都要等一次云端超时。
"""

import json
import urllib.error
import urllib.request

import config as cfg
import settings


def build_messages(text: str, lang: str):
    """生成 (system, user) 两段提示词。"""
    if lang == "ja":
        system = (
            "你是日中字幕翻译助手。把用户给出的日文台词完整翻译成简体中文。"
            "严格要求：\n"
            "1. 必须译出原文中每一个词和短语，不得遗漏、不得省略、不得概括；\n"
            "2. 只输出中文译文，绝不能保留任何日文假名或汉字原文，不要解释，不要加引号或前缀；\n"
            "3. 人名、地名等专有名词音译即可，但不可直接跳过不译；\n"
            "4. 语气词、敬语也要译成自然的中文，不能照抄。"
        )
        user = "日文台词：" + text
    else:
        system = (
            "你是影视字幕翻译助手。把用户给出的英文台词完整翻译成简体中文。"
            "严格要求：\n"
            "1. 必须译出原文中每一个词和短语，不得遗漏、不得省略、不得概括；\n"
            "2. 只输出中文译文，绝不能保留任何英文单词，不要解释，不要加引号或前缀；\n"
            "3. 人名、地名等专有名词音译即可，但不可直接跳过不译；\n"
            "4. you know、you know what、I mean、well、like 这类口语填充词也要译成中文，不能照抄。"
        )
        user = "英文台词：" + text
    return system, user


def clean_reply(text: str) -> str:
    """去掉模型偶尔包上去的成对引号，避免字幕里出现多余符号。"""
    out = (text or "").strip()
    if len(out) >= 2 and out[0] == out[-1] and out[0] in "\"'“”‘’":
        out = out[1:-1].strip()
    return out


def list_models(base_url: str, api_key: str = "") -> list:
    """拉取服务商的模型清单（OpenAI 兼容的 /models），失败时抛异常。

    各家都实现了这个端点，用它比维护一份写死的模型名单可靠。
    """
    url = base_url.rstrip("/") + "/models"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=cfg.CLOUD_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        raise RuntimeError("HTTP {} {}".format(exc.code, detail).strip())
    except ValueError as exc:
        raise RuntimeError("返回内容不是合法 JSON：{}".format(exc))

    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise RuntimeError("返回格式异常: {}".format(str(data)[:200]))
    names = []
    for item in items:
        if isinstance(item, dict):
            mid = item.get("id") or item.get("name")
            if mid:
                names.append(str(mid))
        elif isinstance(item, str):
            names.append(item)
    return sorted(set(names))


class OllamaEngine:
    """本地 Ollama 引擎。"""

    def __init__(self, model: str = None):
        self.host = cfg.OLLAMA_HOST.rstrip("/")
        self.model = model or cfg.OLLAMA_MODEL
        self.history = []
        self._probe()

    def _probe(self):
        """启动时探一次，缺模型或服务没起来只提示不抛错。"""
        try:
            with urllib.request.urlopen(self.host + "/api/tags", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            names = [m.get("name", "") for m in data.get("models", [])]
            if any(n.startswith(self.model) for n in names):
                print("[翻译] 本地模型 {} 已就绪".format(self.model))
            else:
                print("[翻译] 警告: 未发现模型 {}, 请先执行 ollama pull {}".format(
                    self.model, self.model))
        except Exception as exc:
            print("[翻译] 警告: 无法连接 Ollama ({}), 请确认服务已启动".format(exc))

    def translate(self, text: str, lang: str) -> str:
        system, user = build_messages(text, lang)
        # 本机 CPU 模式必须指定 num_ctx=2048，默认 4096 会让 llama-server 崩溃。
        # 指令与台词并入单条 user 消息：带原文上下文会让模型误判成"延续模式"
        # 照抄原文，带中文上下文又会把上一句译文混进来。
        prompt = system + "\n\n" + user + "\n中文译文："
        payload = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {"num_ctx": 2048, "num_predict": 512},
        }).encode("utf-8")
        req = urllib.request.Request(
            self.host + "/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # 本机 CPU 后端偶发首次请求失败，重试一次
        last_error = None
        for _ in range(2):
            try:
                with urllib.request.urlopen(req, timeout=cfg.LOCAL_TIMEOUT) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as exc:
                last_error = exc
        else:
            raise RuntimeError("本地翻译失败（{}）".format(last_error))
        chinese = clean_reply(result["message"]["content"])
        self._remember(text, chinese)
        return chinese

    def _remember(self, src: str, dst: str):
        self.history.append((src, dst))
        if len(self.history) > 10:
            self.history = self.history[-10:]


class OpenAIEngine:
    """云端 OpenAI 兼容引擎。"""

    def __init__(self, conf: dict):
        self.base_url = conf["base_url"].rstrip("/")
        self.model = conf["model"]
        self.api_key = conf.get("api_key", "")
        if not self.base_url:
            raise ValueError("未填写服务地址")
        if not self.model:
            raise ValueError("未填写模型名称")
        print("[翻译] 云端引擎 {} · {}".format(self.base_url, self.model))

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        # 本机 /v1 这类服务不需要鉴权，留空就不带 Authorization
        if self.api_key:
            h["Authorization"] = "Bearer " + self.api_key
        return h

    def translate(self, text: str, lang: str) -> str:
        system, user = build_messages(text, lang)
        payload = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "temperature": 0.2,
            "max_tokens": 512,
        }).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=payload,
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=cfg.CLOUD_TIMEOUT) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "ignore")[:200]
            except Exception:
                pass
            raise RuntimeError("HTTP {} {}".format(exc.code, detail).strip())
        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("返回格式异常: {}".format(str(result)[:200]))
        return clean_reply(content)

    def probe(self) -> str:
        """连通性自检，成功返回一句模型回复，失败抛异常。"""
        return self.translate("Hello, reply with OK only.", "en")


class Translator:
    """按配置选择引擎；云端失败自动回落本地。"""

    def __init__(self, conf: dict = None):
        self.conf = conf or settings.resolved(settings.load())
        self.degraded = False
        self.last_error = ""
        self._fallback = None
        self._history = []
        self.engine = self._build_primary()

    def _build_primary(self):
        if self.conf["is_local"]:
            return OllamaEngine(self.conf.get("local_model"))
        return OpenAIEngine(self.conf)

    def translate(self, text: str, lang: str = None) -> str:
        if not text.strip():
            return ""
        lang = lang or cfg.SOURCE_LANG

        if not self.degraded:
            try:
                chinese = self.engine.translate(text, lang)
                self._remember(text, chinese)
                return chinese
            except Exception as exc:
                if self.conf["is_local"] or not self.conf["fallback_local"]:
                    raise
                self.degraded = True
                self.last_error = str(exc)
                print("[翻译] 云端不可用，已回落本地: {}".format(exc))

        if self._fallback is None:
            self._fallback = OllamaEngine(self.conf.get("local_model"))
        chinese = self._fallback.translate(text, lang)
        self._remember(text, chinese)
        return chinese

    def _remember(self, src: str, dst: str):
        self._history.append((src, dst))
        if len(self._history) > 10:
            self._history = self._history[-10:]

    def status_text(self) -> str:
        """给状态栏显示当前引擎。"""
        if self.conf["is_local"]:
            return "本地 " + self.conf.get("local_model", cfg.OLLAMA_MODEL)
        if self.degraded:
            return "云端失败，已回落本地"
        return settings.describe(dict(self.conf, provider=self.conf["provider"]))
