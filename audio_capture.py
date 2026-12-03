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

    def __init__(self, segment_queue: queue.Queue, device_name: str = ""):
        self.segment_queue = segment_queue
        self._stop_event = threading.Event()
        self._thread = None
        # 用户选中的环回设备名（对应某个输出设备）；空串表示跟随系统默认输出
        self._device_name = (device_name or "").strip()
        self.device_name = ""
        self._gate = None
        self._last_voiced = False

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
        """把 audio 从 src_rate 线性插值重采样到 dst_rate。"""
        if src_rate == dst_rate:
            return audio.astype(np.float32)
        src_len = len(audio)
        dst_len = int(round(src_len * dst_rate / src_rate))
        if dst_len == 0:
            return np.zeros(0, dtype=np.float32)
        src_idx = np.arange(src_len)
        dst_idx = np.linspace(0, src_len - 1, dst_len)
        return np.interp(dst_idx, src_idx, audio).astype(np.float32)

    def _vad_feed(self, chunk: np.ndarray, rms: float, chunk_ms: float, state: dict):
        """喂入一个音频片段，满足切句条件时把整句放入队列。

        state 结构：
            buf        当前句子的采样列表
            has_speech 本句是否已经出现过有效语音
            silence_ms 当前连续静音累计毫秒
            speech_ms  本句语音累计毫秒
        """
        buf = state["buf"]
        buf.append(chunk)

        if self._is_voiced(chunk, rms):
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

        segment_ms = state["speech_ms"] + state["silence_ms"]
        speech_ok = state["has_speech"] and state["speech_ms"] >= cfg.MIN_SPEECH_MS
        silence_enough = state["silence_ms"] >= cfg.SILENCE_MS
        # 静音判句也要等凑够最短段时长；但到达句长上限时无条件切句
        long_enough = segment_ms >= cfg.MIN_SEGMENT_MS
        too_long = segment_ms >= cfg.MAX_SPEECH_MS

        if speech_ok and ((silence_enough and long_enough) or too_long):
            last = state.get("last_voiced", -1)
            segment = np.concatenate(buf[:last + 1]) if last >= 0 else np.concatenate(buf)
            self.segment_queue.put(segment)
            state["buf"] = []
            state["has_speech"] = False
            state["silence_ms"] = 0
            state["speech_ms"] = 0
            state["last_voiced"] = -1
        elif not state["has_speech"] and state["silence_ms"] > 2000:
            # 长时间无语音，丢弃积压的纯静音，防止内存增长
            state["buf"] = []
            state["silence_ms"] = 0
            state["last_voiced"] = -1

    def _run(self):
        """采集线程主循环。"""
        self._gate = self._build_gate()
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

                state = {
                    "buf": [],
                    "has_speech": False,
                    "silence_ms": 0,
                    "speech_ms": 0,
                    "last_voiced": -1,
                }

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
