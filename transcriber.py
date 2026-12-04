# -*- coding: utf-8 -*-
"""语音转录：faster-whisper 把音频片段转成源语言文本。

支持英语和日语，由 config.SOURCE_LANG 决定。
注意：Whisper 的 translate 任务只能译成英文，无法译成中文，
因此这里始终用 transcribe 转录原文，翻译交给独立的 Ollama 模型。
"""

import os

# 本机代理访问 huggingface.co 会返回 502，改用国内镜像下载模型。
# 必须在导入 faster_whisper 之前设置，否则下载仍走官方地址。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import numpy as np
from faster_whisper import WhisperModel

import config as cfg
import paths


class Transcriber:
    """源语言语音转录器。"""

    def __init__(self, lang=None, device=None, terms=None):
        # 不传参时沿用 config 的初始值；界面切换时由工作线程传入
        lang = lang or cfg.SOURCE_LANG
        self.hotwords = self._build_hotwords(terms)
        # 上一段识别结果，供下一段作上下文（见 _context_prompt）
        self._last_text = ""
        device = device or cfg.WHISPER_DEVICE
        folder = cfg.LANG_MODELS.get(lang)
        if not folder:
            raise ValueError("不支持的源语言: {}，请在 LANG_MODELS 中配置".format(lang))

        source, offline = self._resolve_model(
            folder, cfg.LANG_MODEL_SIZES.get(lang, folder))
        compute_type = "float16" if device == "cuda" else cfg.WHISPER_COMPUTE_TYPE

        self.language = lang
        self.device = device
        self.model_name = folder
        self.model = WhisperModel(
            source,
            device=device,
            compute_type=compute_type,
            local_files_only=offline,
        )
        print("[转录] 模型 {} 已加载（{}，{}，{}）".format(
            folder, lang, device,
            "随包本地目录" if offline else "HuggingFace 缓存"))

    @staticmethod
    def _build_hotwords(terms) -> str:
        """把术语表的原文侧拼成 Whisper 热词；术语表改动时可热更新，不必重载模型。"""
        if not isinstance(terms, dict):
            return ""
        words = []
        for key in terms:
            word = str(key).strip()
            if word and word not in words:
                words.append(word)
            if len(words) >= cfg.ASR_HOTWORD_LIMIT:
                break
        return ", ".join(words)

    def set_terms(self, terms) -> None:
        """用户改了术语表后热更新热词，避免重新加载 Whisper 模型。"""
        self.hotwords = self._build_hotwords(terms)

    def reset_context(self) -> None:
        """清空跨段上下文，换剧集或点了「清空」时调用。"""
        self._last_text = ""

    def _context_prompt(self) -> str:
        """把上一段结尾作为本段的 initial_prompt。

        段与段原本各认各的，指代和专名每段都得重新猜——"loved" 听成 "left"、
        "Zheng Qinwen" 听成 "Juneteenth" 多半源于此。带上上一段结尾后模型
        有上下文可依，衔接与专名都更稳。

        只取结尾一小段：给太多会让模型倾向照抄上一段，而字幕最忌讳重复整句。
        """
        chars = int(cfg.ASR_CONTEXT_CHARS)
        if chars <= 0:
            return ""
        text = (self._last_text or "").strip()
        if len(text) < 8:
            return ""
        snippet = text[-chars:]
        # 尽量从句边界起头，别把半句话喂给模型
        for sep in (". ", "? ", "! ", "。"):
            idx = snippet.find(sep)
            if 0 <= idx < len(snippet) // 2:
                snippet = snippet[idx + len(sep):]
                break
        return snippet.strip()

    @staticmethod
    def _resolve_model(folder: str, size: str):
        """返回 (模型来源, 是否强制离线)。

        安装版只用随包的本地目录；源码运行时若目录缺失，回落到 HuggingFace
        缓存（缺失时自动下载），此时必须用官方模型名 size，不能用目录名 folder。
        """
        if paths.whisper_model_exists(folder):
            return paths.whisper_model_path(folder), True
        if not cfg.ALLOW_MODEL_DOWNLOAD:
            raise FileNotFoundError(
                "缺少语音模型 {}，请重新运行安装程序修复".format(folder))
        print("[转录] 本地无随包模型，改用 HuggingFace 缓存（缺失时自动下载）：{}".format(size))
        return size, False

    def transcribe(self, audio: np.ndarray) -> str:
        """输入 16kHz 单声道 float32 数组，返回源语言文本。"""
        if audio is None or len(audio) == 0:
            return ""

        segments, _ = self.model.transcribe(
            audio,
            language=self.language,
            task="transcribe",
            beam_size=5,
            # 我们已有 Silero VAD 做切句，不再叠加 Whisper 自带 VAD
            vad_filter=False,
            # 段内不继承前文（避免整段照抄），跨段上下文改由 initial_prompt 精确控制：
            # 只喂上一段结尾，既补上衔接，又不会把整段前文塞进解码
            condition_on_previous_text=False,
            initial_prompt=self._context_prompt() or None,
            hotwords=self.hotwords or None,
            word_timestamps=cfg.ASR_WORD_TIMESTAMPS,
            hallucination_silence_threshold=cfg.ASR_HALLUCINATION_SILENCE_THRESHOLD,
            log_prob_threshold=cfg.ASR_LOG_PROB_THRESHOLD,
        )
        text = " ".join(seg.text.strip() for seg in segments)
        text = text.strip()
        # 只有真的识别出内容才更新上下文；空结果（被阈值过滤）不该污染下一句
        if text:
            self._last_text = text
        return text
