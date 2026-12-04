# -*- coding: utf-8 -*-
"""全局参数配置：按实际情况调整这里的数值。"""

import paths

# ---------- 音频捕获 ----------
# 采样率固定 16000，Whisper 按此采样率处理
SAMPLE_RATE = 16000
# 每次从声卡读取的帧数；实际时长 = 帧数 / 设备采样率，
# 代码会按真实采样率换算毫秒，因此无需随设备采样率改动此值
FRAMES_PER_BUFFER = 1600
# 单声道
CHANNELS = 1

# ---------- 人声检测（切句依据） ----------
# "silero"：神经网络判断每块是不是人声，能区分对白与配乐（推荐）
# "energy"：只看音量，有背景音乐时会把音乐当成人声，静音判句失效
VAD_MODE = "silero"
# Silero 判定为人声的概率阈值，调低更灵敏（不漏句）但更容易被音效骗
VAD_SILERO_THRESHOLD = 0.5
# 加载 Silero 失败时自动回退到下面的能量判断
# 音量均方根低于该值视为静音，背景音大的剧集可适当调高，如 0.02
RMS_THRESHOLD = 0.012
# 连续静音超过该毫秒数认为一句话结束。
# 实测 600ms 时整段讲述几乎从不触发，句子全靠句长上限硬切、常常切在半个词上；
# 400ms 能落在句间停顿处，一段就是一句完整的话（本机实测 44 段全部有完整句尾）
SILENCE_MS = 400
# 一句话最短时长（毫秒），低于此值丢弃，避免噪声
MIN_SPEECH_MS = 250
# 一句话最长时长（毫秒），超过后强制切句。
# 本机 CPU 实测：60 秒段识别 26 秒 + 翻译 43 秒，字幕比声音慢 70 秒，越看越落；
# 20 秒段识别 8~14 秒 + 翻译 12~17 秒，延迟约 25 秒且不积压，故默认取 20 秒。
MAX_SPEECH_MS = 20000
# 界面上「句长」输入框的取值范围（秒）。
# Whisper 单窗口是 30 秒，超过后 faster-whisper 会自动开新窗口续跑，所以更长的段
# 也能识别，只是识别耗时随长度上升（实测 30 秒 8.0 秒、60 秒 13.4 秒）。
# 上限设 60 是权衡：再长的话观众要等「凑满段 + 识别 + 翻译」才看到字幕。
MAX_SPEECH_SEC_MIN = 2
MAX_SPEECH_SEC_MAX = 60

# 一句话最短时长（毫秒）：即使检测到静音，也要凑够这么长才切句。
# 目的是让 Whisper 看到更完整的上下文，减少专有名词幻觉；
# 超过 MAX_SPEECH_MS 时仍按上限强制切句。界面可调。
MIN_SEGMENT_MS = 5000
MIN_SEGMENT_SEC_MIN = 2
MIN_SEGMENT_SEC_MAX = 30

# ---------- 字幕区高度 ----------
# 字幕区固定高度（像素）：窗口高度不再跟着内容变，新字幕始终从底部往上推。
# 360 大约放 3~4 条短句，或 1~2 条长句。界面可调，范围见下。
SUBTITLE_AREA_HEIGHT = 360
SUBTITLE_HEIGHT_MIN = 200
SUBTITLE_HEIGHT_MAX = 600

# ---------- 语言切换 ----------
# 启动时的初始语言："en" 英译中 / "ja" 日译中
SOURCE_LANG = "en"
# 各语言对应的本地转录模型目录名，位于安装目录的 models 子目录下
LANG_MODELS = {
    "en": "whisper-small.en",
    "ja": "whisper-small",
}
# 随包目录缺失时回落到在线下载，必须换成 faster-whisper 认识的官方模型名，
# 直接拿上面的目录名去传会被判为 Invalid model size
LANG_MODEL_SIZES = {
    "en": "small.en",
    "ja": "small",
}
# 源码运行时允许在模型缺失时联网下载；安装版一律只用随包的本地模型
ALLOW_MODEL_DOWNLOAD = not paths.is_frozen()

# ---------- 识别纠错（幻觉抑制）----------
# 术语表的原文侧会作为 Whisper hotwords 传入，提升 Zheng Qinwen / Elena Rybakina
# 这类专有名词的识别率。上限 30 条：热词与跨段上下文共用 Whisper 的提示长度
# （约 224 token），条数太多会把上下文挤掉，反而两头不讨好。
ASR_HOTWORD_LIMIT = 30
# 幻觉抑制需要词级时间戳；开启后 CPU 解码会略慢，但能跳过静音段里的凭空字幕
ASR_WORD_TIMESTAMPS = True
ASR_HALLUCINATION_SILENCE_THRESHOLD = 1.0
# 低于该对数概率的整段直接丢弃（默认 -1.0，收紧一点过滤最不可信的句子）
ASR_LOG_PROB_THRESHOLD = -0.9
# 跨段上下文：把上一段结尾这么多字符作为下一段的 initial_prompt。
# 设 0 关闭。给太多会让模型倾向照抄上一段，100~240 之间比较稳。
ASR_CONTEXT_CHARS = 200

# ---------- 转录 ----------
# 本机为 Intel 核显、无 N 卡，使用 cpu；有 N 卡时可改回 cuda
WHISPER_DEVICE = "cpu"
# CPU 必须用 int8；改用 cuda 时自动切换为 float16
WHISPER_COMPUTE_TYPE = "int8"

# ---------- 翻译 ----------
OLLAMA_MODEL = "qwen2.5:7b"
# 安装版独占 11435 端口，避免与用户机器上已有的 Ollama 服务（11434）抢占或串用模型
OLLAMA_PORT = 11435 if paths.is_frozen() else 11434
OLLAMA_HOST = "http://127.0.0.1:{}".format(OLLAMA_PORT)
# 等待翻译服务就绪的最长秒数
OLLAMA_START_TIMEOUT = 90
# Ollama 模型目录：安装版用程序目录下的独立副本，源码调试用自定义目录
MODELS_DIR = paths.ollama_models_dir() if paths.is_frozen() else r"D:\ollama_models"
# 翻译时携带的历史句数，保证人名等专有名词前后一致
CONTEXT_SENTENCES = 2
# 云端翻译单次请求的超时秒数。云端通常 1 秒内返回，设短一点才能在断网时
# 尽快回落到本地；本地模型首次加载慢，仍用单独的长超时
CLOUD_TIMEOUT = 20
# 本地翻译的超时秒数（CPU 上首次请求可能较慢）
LOCAL_TIMEOUT = 120

# ---------- 悬浮窗 ----------
WINDOW_WIDTH = 980
# 窗口高度的下限（只影响布局初值）。字幕区高度固定，见 SUBTITLE_AREA_HEIGHT
WINDOW_HEIGHT = 96
# 旧版「字幕最多撑到这么高」的上限，已由可调的字幕区高度（SUBTITLE_AREA_HEIGHT）取代，
# 仅作历史参考，代码不再引用
WINDOW_MAX_HEIGHT = 520
# 启动时的底色不透明度（0.0 ~ 1.0），只作用于背景，文字与控件始终实色
# 运行中可用界面上的滑块实时调整
WINDOW_OPACITY = 0.88
# 滑块下限，0 表示底色完全透明，只剩文字浮在画面上
WINDOW_OPACITY_MIN = 0.0
# 底色与边框色，实际透明度由运行时的滑块值决定
WINDOW_BG_COLOR = "#141414"
WINDOW_BORDER_COLOR = "#3a3a3a"
EN_FONT_SIZE = 15
ZH_FONT_SIZE = 18
# 字幕历史保留条数，滚轮可往回翻；超出后丢弃最旧的
HISTORY_LIMIT = 50
# 字幕区最多同时显示几条（英文+中文算一条），超出后滚动查看
HISTORY_VISIBLE = 4
# 滚轮一格滚动多少像素，约等于半条字幕
HISTORY_SCROLL_STEP = 48

# ---------- 版本与更新 ----------
# 改版本号时这三处要一致：这里、packaging/version_info.txt、packaging/installer.iss
APP_VERSION = "1.5.0"
GITHUB_REPO = "moranben/kanjuzimu"
# 查最新发布；GitHub 匿名接口每小时限 60 次，只在启动时查一次
UPDATE_API = "https://api.github.com/repos/{}/releases/latest".format(GITHUB_REPO)
UPDATE_PAGE = "https://github.com/{}/releases/latest".format(GITHUB_REPO)
