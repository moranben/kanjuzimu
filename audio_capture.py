# -*- coding: utf-8 -*-
"""系统音频环回捕获 + 能量 VAD 切句。

职责：抓取扬声器正在播放的声音，按静音间隔切成完整句子，
以 16kHz 单声道 float32 数组送入队列供转录线程消费。
"""

import queue
import threading
import time

import numpy as np
import pyaudiowpatch as pyaudio

import config as cfg


class SileroGate:
    """逐块判断「这一小段里有没有人声」。

    faster-whisper 自带的 Silero VAD 要求输入长度是 512 样本（32ms）的整数倍，
    而采集每块是 100ms，两者对不齐。这里把不足 512 的尾巴留到下一次拼接，
    调用方就能按任意块长喂进来。
    """

    FRAME = 512

    def __init__(self):
        from faster_whisper.vad import get_vad_model
        self._model = get_vad_model()
        self._pending = np.zeros(0, dtype=np.float32)

    def prob(self, chunk: np.ndarray):
        """返回这一块被判定为人声的最大概率；凑不满一帧时返回 None。"""
        self._pending = np.concatenate([self._pending, chunk])
        ready = (len(self._pending) // self.FRAME) * self.FRAME
        if ready == 0:
            return None
        part = self._pending[:ready]
        self._pending = self._pending[ready:]
        out = self._model(part)
        return float(np.max(out))


class AudioCapture:
    """WASAPI 环回采集器。"""

    def __init__(self, segment_queue: queue.Queue, device_name: str = "",
                 voice_cb=None):
        self.segment_queue = segment_queue
        self._stop_event = threading.Event()
        self._thread = None
        # 用户选中的环回设备名（对应某个输出设备）；空串表示跟随系统默认输出
        self._device_name = (device_name or "").strip()
        self.device_name = ""
        self._gate = None
        self._last_voiced = False
        # 检测到人声就回调一次，用于在界面上点亮「收音中」的提示。
        # 每句只触发一次（从「没人声」变成「有人声」时），不会随音频块刷屏。
        self._voice_cb = voice_cb

    def _build_gate(self):
        """按配置准备人声检测器，失败返回 None 由音量判断兜底。"""
        if cfg.VAD_MODE != "silero":
            return None
        try:
            gate = SileroGate()
            print("[采集] 人声检测：Silero VAD（可区分对白与配乐）")
            return gate
        except Exception as exc:
            print("[采集] Silero VAD 加载失败，回退音量判断: {}".format(exc))
            return None

    def _is_voiced(self, chunk: np.ndarray, rms: float) -> bool:
        """这一块是否有人声。"""
        if self._gate is None:
            return rms >= cfg.RMS_THRESHOLD
        prob = self._gate.prob(chunk)
        if prob is None:
            # 还凑不满一帧，沿用上一次的结论
            return self._last_voiced
        self._last_voiced = prob >= cfg.VAD_SILERO_THRESHOLD
        return self._last_voiced

    def _notify_voice(self):
        """通知界面刚检测到人声。回调出错不能影响采集线程。"""
        if self._voice_cb is None:
            return
        try:
            self._voice_cb()
        except Exception:
            pass

    @staticmethod
    def list_loopback_devices():
        """列出所有可用的环回设备，供用户确认。"""
        found = []
        with pyaudio.PyAudio() as pa:
            for device in pa.get_loopback_device_info_generator():
                found.append({
                    "index": device["index"],
                    "name": device["name"],
                    "channels": device["maxInputChannels"],
                    "rate": int(device["defaultSampleRate"]),
                })
        return found

    @staticmethod
    def _find_loopback(pa, name: str = ""):
        """按名字找用户选中的环回设备；没指定或找不到时用默认输出设备。"""
        if name:
            loopbacks = list(pa.get_loopback_device_info_generator())
            for item in loopbacks:
                if item["name"] == name:
                    return item
            # 驱动偶尔会在名字后面加/改后缀，做一次宽松匹配
            for item in loopbacks:
                if name in item["name"] or item["name"] in name:
                    return item
            print("[采集] 已保存的声音来源「{}」不可用，改用默认输出设备".format(name))

        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        default_output = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])

        if default_output.get("isLoopbackDevice", False):
            return default_output

        # 默认输出设备本身不是环回设备时，按名称匹配其环回版本
        for loopback in pa.get_loopback_device_info_generator():
            if default_output["name"] in loopback["name"]:
                return loopback

        # 兜底：取第一个环回设备
        for loopback in pa.get_loopback_device_info_generator():
            return loopback

        raise RuntimeError("未找到 WASAPI 环回设备，请检查声卡驱动或改用虚拟音频线方案")

    @staticmethod
    def _resample(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
        """把 audio 从 src_rate 重采样到 dst_rate，并在降采样时抗混叠。

        环回设备通常是 48kHz，直接丢采样或线性插值会把 8kHz 以上的内容
        折叠进语音频带：实测一段 10kHz 的配乐会变成 6kHz、幅度只比人声低
        2dB，等于给识别喂了一层噪声。这里先在频域砍掉目标奈奎斯特频率
        以上的分量，再变换到目标长度。
        """
        if src_rate == dst_rate:
            return audio.astype(np.float32)
        src_len = len(audio)
        dst_len = int(round(src_len * dst_rate / src_rate))
        if dst_len == 0:
            return np.zeros(0, dtype=np.float32)
        if src_len < 8:
            # 太短的块做 FFT 没有意义，退回线性插值
            return np.interp(
                np.linspace(0, src_len - 1, dst_len),
                np.arange(src_len), audio).astype(np.float32)
        spec = np.fft.rfft(audio)
        keep = dst_len // 2 + 1     # 目标采样率能表示的最高频点
        if spec.size > keep:
            spec = spec[:keep]
        # irfft 内部会除以点数，乘回去才保持幅度
        return (np.fft.irfft(spec, n=dst_len)
                * (dst_len / float(src_len))).astype(np.float32)

    def _vad_feed(self, chunk: np.ndarray, rms: float, chunk_ms: float, state: dict):
        """喂入一个音频片段，满足切句条件时把整句放入队列。

        state 结构：
            buf        当前句子的采样列表
            flags      与 buf 对齐的「这一块有人声」标记
            ms_list    与 buf 对齐的每块毫秒数
            has_speech 本句是否已经出现过有效语音
            silence_ms 当前连续静音累计毫秒（有人声的块会清零）
            speech_ms  本句语音累计毫秒
            total_ms   本句从起点到当前的累计毫秒（不清零，切句依据）
        """
        buf = state["buf"]
        buf.append(chunk)
        # 段长必须用「不清零」的累计值：silence_ms 检测到人声就归零，
        # 用它加 speech_ms 会漏掉每次语音前的静音，实测 60 秒上限要涨到 110 秒
        # 才切断，段一长 Whisper 丢内容、翻译模型也翻不完
        state["total_ms"] = state.get("total_ms", 0.0) + chunk_ms
        flags = state.setdefault("flags", [])
        ms_list = state.setdefault("ms_list", [])
        ms_list.append(chunk_ms)

        voiced = self._is_voiced(chunk, rms)
        flags.append(voiced)

        if voiced:
            if not state["has_speech"]:
                self._notify_voice()
            state["has_speech"] = True
            state["silence_ms"] = 0
            state["speech_ms"] += chunk_ms
            # 记下最后一块有人声的位置；切句时丢掉它后面的纯静音，
            # 否则 Whisper 会对着几秒空白幻觉出字幕
            state["last_voiced"] = len(buf) - 1
        else:
            # speech_ms 只统计真正有人声的时长；原来这里也累加会让
            # speech_ms + silence_ms 把静音算两遍，句子被提前切开
            state["silence_ms"] += chunk_ms

        segment_ms = state["total_ms"]
        speech_ok = state["has_speech"] and state["speech_ms"] >= cfg.MIN_SPEECH_MS
        silence_enough = state["silence_ms"] >= cfg.SILENCE_MS
        # 静音判句也要等凑够最短段时长；但到达句长上限时无条件切句
        long_enough = segment_ms >= cfg.MIN_SEGMENT_MS
        too_long = segment_ms >= cfg.MAX_SPEECH_MS

        if speech_ok and ((silence_enough and long_enough) or too_long):
            cut = None
            # 到句长上限才切时，往前找最近的停顿点，别把词切成两半；
            # 本来就切在静音处的话，直接丢掉尾巴的静音即可
            if too_long and not (silence_enough and long_enough):
                cut = self._pause_index(state)
            if cut is None:
                last = state.get("last_voiced", -1)
                cut = last + 1 if last >= 0 else len(buf)
            self.segment_queue.put(np.concatenate(buf[:cut]))
            self._carry(state, cut)
        elif not state["has_speech"] and state["silence_ms"] > 2000:
            # 长时间无语音，丢弃积压的纯静音，防止内存增长
            state.update(self._new_state())

    # 触发句长上限时最多往回看这么多毫秒找停顿点
    PAUSE_LOOKBACK_MS = 4000

    def _pause_index(self, state: dict):
        """在段尾找最近一处停顿，返回切点（切点之后的内容留给下一段）。

        连续讲述时句长上限会在词中间触发，Whisper 只听到半个词（实测切出
        "dextra"、"perf-"、"planning, and"），译文自然也跟着断在半句。
        这里回看最后几秒，把切点挪到最近一处「人声→静音」的交界上。
        找不到停顿（一直有人声）或切点太靠前时返回 None，仍按原逻辑硬切。
        """
        flags = state["flags"]
        ms_list = state["ms_list"]
        total = state["total_ms"]
        # 切点不能早于段长的一半，否则一段被拆得太碎
        keep_min = max(total - self.PAUSE_LOOKBACK_MS, total * 0.5)
        before = total
        for i in range(len(flags) - 1, -1, -1):
            before -= ms_list[i]
            if before < keep_min:
                return None
            if not flags[i] and i > 0 and flags[i - 1]:
                return i
        return None

    def _carry(self, state: dict, cut: int):
        """切句后把 cut 之后的内容留作下一段的开头，并重建各项计数。"""
        rest_buf = state["buf"][cut:]
        if not rest_buf:
            state.update(self._new_state())
            return
        rest_flags = state["flags"][cut:]
        rest_ms = state["ms_list"][cut:]
        last_voiced = -1
        for i, voiced in enumerate(rest_flags):
            if voiced:
                last_voiced = i
        # 尾部连续静音，静音判句要用（中间那些停顿不算连续静音）
        trailing = 0.0
        for ms, voiced in zip(reversed(rest_ms), reversed(rest_flags)):
            if voiced:
                break
            trailing += ms
        state.update({
            "buf": rest_buf,
            "flags": rest_flags,
            "ms_list": rest_ms,
            "has_speech": last_voiced >= 0,
            "silence_ms": trailing,
            "speech_ms": sum(ms for ms, v in zip(rest_ms, rest_flags) if v),
            "total_ms": float(sum(rest_ms)),
            "last_voiced": last_voiced,
        })

    def _new_state(self) -> dict:
        return {
            "buf": [],
            "flags": [],
            "ms_list": [],
            "has_speech": False,
            "silence_ms": 0,
            "speech_ms": 0,
            "total_ms": 0.0,
            "last_voiced": -1,
        }

    def _flush(self, state: dict):
        """把缓冲区里剩下的半句切出来。

        视频停在最后一句中间、播放器被关掉时，后面不会再来音频块，静音判句
        永远等不到，缓冲区的内容就被丢弃——等于结尾固定丢一句。
        """
        if not state["buf"] or not state["has_speech"]:
            return
        if state["speech_ms"] < cfg.MIN_SPEECH_MS:
            return
        last = state.get("last_voiced", -1)
        segment = (np.concatenate(state["buf"][:last + 1]) if last >= 0
                   else np.concatenate(state["buf"]))
        self.segment_queue.put(segment)
        state.update(self._new_state())

    def _run(self):
        """采集线程主循环。"""
        self._gate = self._build_gate()
        state = self._new_state()
        try:
            with pyaudio.PyAudio() as pa:
                device = self._find_loopback(pa, self._device_name)
                self.device_name = device["name"]
                rate = int(device["defaultSampleRate"])
                channels = device["maxInputChannels"]

                stream = pa.open(
                    format=pyaudio.paFloat32,
                    channels=channels,
                    rate=rate,
                    input=True,
                    input_device_index=device["index"],
                    frames_per_buffer=cfg.FRAMES_PER_BUFFER,
                )

                print("[采集] 使用设备: {}".format(self.device_name))
                print("[采集] 采样率 {} Hz，声道 {}，开始监听...".format(rate, channels))

                with stream:
                    while not self._stop_event.is_set():
                        raw = stream.read(
                            cfg.FRAMES_PER_BUFFER,
                            exception_on_overflow=False,
                        )
                        samples = np.frombuffer(raw, dtype=np.float32)
                        if len(samples) == 0:
                            continue

                        # 多声道降为单声道
                        if channels > 1:
                            samples = samples.reshape(-1, channels).mean(axis=1)

                        # 统一到 16kHz
                        chunk = self._resample(samples, rate, cfg.SAMPLE_RATE)
                        if len(chunk) == 0:
                            continue

                        rms = float(np.sqrt(np.mean(chunk ** 2)))
                        chunk_ms = len(chunk) * 1000.0 / cfg.SAMPLE_RATE
                        self._vad_feed(chunk, rms, chunk_ms, state)
        except Exception as exc:
            print("[采集] 异常: {}".format(exc))
        finally:
            # 退出前把没切出来的半句补上，别让最后一句凭空消失
            self._flush(state)
            print("[采集] 已停止")

    def start(self):
        """启动采集线程。"""
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="audio-capture")
        self._thread.start()

    def stop(self):
        """停止采集线程。"""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def switch_device(self, name: str) -> str:
        """切换声音来源：停掉旧音频流，按新设备重开。返回实际用上的设备名。"""
        self._device_name = (name or "").strip()
        self.stop()
        self.device_name = ""
        self.start()
        # 等采集线程把真正打开的设备名写回来；名字不匹配时会回落到默认设备
        deadline = time.time() + 4
        while time.time() < deadline:
            if self.device_name:
                break
            time.sleep(0.05)
        return self.device_name or self._device_name or "默认输出设备"


if __name__ == "__main__":
    devices = AudioCapture.list_loopback_devices()
    if not devices:
        print("没有找到环回设备")
    else:
        print("可用环回设备：")
        for item in devices:
            print("  [{}] {} ({} ch, {} Hz)".format(
                item["index"], item["name"], item["channels"], item["rate"]))
