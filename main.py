# -*- coding: utf-8 -*-
"""主程序：启动字幕窗口、音频采集线程和转录翻译线程。"""

import os
import queue
import sys
import threading
import time

import paths


def _register_runtime_dlls():
    """把随包的 CUDA 运行库加入 dll 搜索路径。

    必须在导入 ctranslate2（由 transcriber 间接引入）之前执行，
    否则 N 卡机器加载推理引擎时会找不到 cuBLAS / cuDNN。
    """
    runtime = os.path.join(paths.app_dir(), "runtime")
    if os.path.isdir(runtime) and hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(runtime)
        except OSError:
            pass


_register_runtime_dlls()

from PyQt6.QtWidgets import QApplication

import config as cfg
import ollama_launcher
import settings
import single_instance
import updater
from audio_capture import AudioCapture
from devices import available_devices
from subtitle_window import SubtitleWindow
from transcriber import Transcriber
from translator import Translator


def engine_short_label() -> str:
    """按钮上显示的引擎标识。"""
    conf = settings.resolved(settings.load())
    return "本地" if conf["is_local"] else "云端"


def setup_console():
    """安装版没有控制台，把输出重定向到日志文件，避免 print 写入空流报错。"""
    if not paths.is_frozen():
        return None
    log_path = os.path.join(paths.log_dir(), "app.log")
    try:
        # 超过 2MB 轮转一次，防止日志无限增长
        if os.path.isfile(log_path) and os.path.getsize(log_path) > 2 * 1024 * 1024:
            os.replace(log_path, log_path + ".1")
    except OSError:
        pass
    try:
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        # 日志目录不可写时退化为丢弃输出，避免 print 写入空流崩溃
        stream = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = stream
    sys.stderr = stream
    return stream


def pipeline(segment_queue: queue.Queue, window: SubtitleWindow):
    """转录 + 翻译工作线程：逐句处理音频片段并推送到字幕窗。

    队列里三种消息：
      - numpy 数组：待处理的音频片段
      - ("LANG", 语言代码)：切换语言
      - ("DEVICE", 设备代码)：切换计算设备
    """
    # 语言与设备沿用上次退出时的选择，没记录过才用 config 默认值
    ui = settings.ui_state()
    lang = ui["lang"]
    device = ui["device"] or cfg.WHISPER_DEVICE
    transcriber = None

    try:
        # 术语表原文侧同时作为 Whisper 热词，先于模型加载准备好
        transcriber = Transcriber(lang, device, terms=settings.load().get("terms"))
    except Exception as exc:
        print("[流水线] 语音模型加载失败: {}".format(exc))
        window.show_status("语音模型加载失败：{}".format(exc))
        return

    # 翻译服务由程序自己拉起；未安装引擎或模型缺失时先处理，避免每句都报错
    translate_on = True
    # 配了云端就以云端为主，本地 Ollama 只作为回落备胎：
    # 这种情况下不该逼用户去装引擎或下 4.4GB 模型
    cloud_mode = not settings.resolved(settings.load())["is_local"]
    # 本地引擎用哪个模型由设置决定，可能是用户在模型管理里下载的新模型
    local_model = settings.resolved(settings.load())["local_model"]
    # 云端模式下本地 Ollama 只是回落备胎，状态栏不能再说"正在启动本地翻译服务"，
    # 否则用户会以为刚才的设置没生效
    fallback_note = ""

    if cloud_mode:
        window.show_status("正在连接云端翻译：{}".format(settings.describe(settings.load())))
    else:
        window.show_status("正在启动本地翻译服务...")
    service_ok, _proc, service_msg = ollama_launcher.ensure_ready(log=print)
    print("[服务] {}".format(service_msg))

    if not service_ok:
        if cloud_mode:
            print("[服务] 本地引擎不可用，仅使用云端翻译")
            fallback_note = "（本地回落不可用）"
        else:
            translate_on = False
            window.show_status("未安装翻译引擎，仅显示原文")
            window.prompt_engine_install(service_msg)
    elif not ollama_launcher.has_model(local_model):
        if cloud_mode:
            # 云端模式下本地模型只用于回落，不下就不下，避免白占磁盘
            print("[模型] 本地无 {}，云端模式下不自动下载，回落将不可用".format(
                local_model))
            fallback_note = "（本地回落未就绪）"
        else:
            # 安装包不预置翻译模型，首次使用时自动下载
            print("[模型] 未找到 {}，开始下载".format(local_model))
            window.show_status("正在下载翻译模型 {}（首次使用，请耐心等待）...".format(
                local_model))

            def report(done, total, state):
                if total:
                    window.show_status("正在下载 {} {:.0f}%（{:.1f} / {:.1f} GB）".format(
                        local_model, done * 100.0 / total,
                        done / 1073741824.0, total / 1073741824.0))
                else:
                    window.show_status("正在下载 {}：{}".format(local_model, state))

            pulled, pull_msg = ollama_launcher.pull_model(local_model, on_progress=report)
            print("[模型] {}".format(pull_msg))
            if pulled:
                window.show_status("翻译模型就绪")
            else:
                translate_on = False
                window.show_status("翻译模型下载失败，仅显示原文")

    translator = Translator()
    if cloud_mode:
        window.show_status("云端翻译就绪：{}{}".format(
            settings.describe(settings.load()), fallback_note))
    else:
        window.show_status("翻译引擎就绪：" + translator.status_text())
    print("[流水线] 就绪，等待音频片段...")

    # 两级流水线：识别与翻译各自独立。串行处理时每一段都要「识别 + 翻译」全耗时
    # 相加，段落一长就积压成几十秒延迟；拆开后前一段还在翻译，下一段音频已经在识别。
    text_queue = queue.Queue()

    def recognize_loop():
        """第一级：音频 -> 原文。语言 / 设备 / 翻译引擎切换也在这里处理。"""
        nonlocal transcriber, translator, lang, device, translate_on
        while True:
            item = segment_queue.get()

            # 处理语言 / 设备 / 翻译引擎切换指令
            if isinstance(item, tuple) and len(item) == 2 and item[0] in (
                    "LANG", "DEVICE", "TRANSLATE", "RESET_CTX"):
                kind, value = item

                # 清空字幕时同步清掉跨段上下文，换剧集后不带入上一部的内容
                if kind == "RESET_CTX":
                    transcriber.reset_context()
                    print("[流水线] 已清空识别上下文")
                    continue

                # 翻译引擎切换：只重建翻译器，不必重载语音模型
                if kind == "TRANSLATE":
                    window.show_status("正在应用新的翻译引擎...")
                    try:
                        saved = settings.load()
                        config_data = settings.resolved(saved)
                        # 术语表可能变了：热词热更新，不必重载 Whisper 模型
                        transcriber.set_terms(saved.get("terms"))
                        if not config_data["is_local"]:
                            # 云端也要有本地兜底，确保回落时不用再等模型冷启动
                            ollama_launcher.ensure_ready(log=print)
                        translator = Translator(config_data)
                        translate_on = True
                        window.bridge.engine_label.emit(engine_short_label())
                        window.show_status("翻译引擎已切换：" + translator.status_text())
                        print("[流水线] 翻译引擎已切换: {}".format(translator.status_text()))
                    except Exception as exc:
                        window.show_status("翻译引擎初始化失败，详见日志")
                        print("[流水线] 翻译引擎初始化失败: {}".format(exc))
                    continue

                try:
                    label = "语言" if kind == "LANG" else "计算设备"
                    window.show_status("正在切换{}，加载模型...".format(label))
                    # 用当前 lang + device 重建，避免切换一项丢失另一项
                    transcriber = Transcriber(
                        value if kind == "LANG" else lang,
                        value if kind == "DEVICE" else device,
                        terms=settings.load().get("terms"),
                    )
                    if kind == "LANG":
                        lang = value
                        name = {"en": "英译中", "ja": "日译中"}.get(value, value)
                        window.show_status("已切换为" + name)
                        print("[流水线] 语言已切换为 {}".format(name))
                    else:
                        device = value
                        name = "显卡" if value == "cuda" else "处理器"
                        window.show_status("已切换到" + name)
                        print("[流水线] 计算设备已切换为 {}".format(name))
                except Exception as exc:
                    window.show_status("切换失败，详见日志")
                    print("[流水线] 切换失败: {}".format(exc))
                finally:
                    # 恢复按钮：无论成功失败都解除置灰，并回写实际生效的状态
                    window.bridge.lang_label.emit(lang)
                    window.bridge.device_label.emit(device)
                    window.bridge.busy.emit(False)
                continue

            if item is None:
                # 收尾：把结束标记传给翻译线程，让它处理完手上的再退出
                text_queue.put(None)
                return

            audio = item
            src_name = "日文" if lang == "ja" else "英文"
            print("[流程] 收到音频片段，开始识别")
            started = time.perf_counter()
            # 识别与翻译是两级并行线程，各自上报自己的活动，由界面合成一行。
            # 原来只在「不翻译」时才写状态，正常看剧时识别那几秒毫无提示
            window.show_activity("asr", "识别中")
            try:
                source_text = transcriber.transcribe(audio)
                asr_time = time.perf_counter() - started
                if not source_text:
                    print("[流程] 识别结果为空，跳过（{:.2f}秒）".format(asr_time))
                    continue
                print("[流程] 识别完成 {:.2f}秒 | {}: {}".format(
                    asr_time, src_name, source_text))
                # 带上这一段的开关状态：翻译线程处理时 translate_on 可能已被改写
                text_queue.put((source_text, asr_time, translate_on))
            except Exception as exc:
                window.show_status("识别失败，详见日志")
                print("[识别] 处理片段失败: {}".format(exc))
            finally:
                window.show_activity("asr", "")

    def translate_loop():
        """第二级：原文 -> 中文。译文逐字填进同一条字幕。"""
        while True:
            item = text_queue.get()
            if item is None:
                return
            source_text, asr_time, need_translate = item
            key = object()
            try:
                if not need_translate:
                    window.show_subtitle(source_text, "（未安装翻译引擎，仅显示原文）")
                    window.show_status("仅识别完成 {:.2f}秒".format(asr_time))
                    print("[字幕] {} | （未翻译）".format(source_text))
                    continue

                # 先放一条带省略号的草稿，译文逐字填进同一条；key 相同不做新增
                window.show_subtitle(source_text, "…", key)
                window.show_activity("trans", "翻译中")
                window.show_status("正在翻译成中文...")

                def on_chunk(part, _text=source_text, _key=key):
                    window.show_subtitle(_text, part or "…", _key)

                started = time.perf_counter()
                chinese = translator.translate_stream(source_text, lang, on_chunk)
                trans_time = time.perf_counter() - started

                window.show_subtitle(source_text, chinese, key)
                window.show_status(
                    "完成 · 识别 {:.2f}秒 + 翻译 {:.2f}秒".format(asr_time, trans_time))
                print("[流程] 翻译完成 {:.2f}秒".format(trans_time))
                print("[字幕] {} | {}".format(source_text, chinese))
            except Exception as exc:
                # 别把半句草稿留在字幕上，明确标出这句翻译失败
                window.show_subtitle(source_text, "（翻译失败）", key)
                window.show_status("翻译失败，详见日志")
                print("[翻译] 处理片段失败: {}".format(exc))
            finally:
                window.show_activity("trans", "")

    asr_worker = threading.Thread(target=recognize_loop, daemon=True, name="asr")
    trans_worker = threading.Thread(target=translate_loop, daemon=True, name="translate")
    asr_worker.start()
    trans_worker.start()
    # 等两级都收尾，保持 pipeline 线程存活到结束
    asr_worker.join()
    trans_worker.join()


def main():
    setup_console()
    # 同一个互斥量既用于拒绝第二个实例（两个实例抢同一个输出设备会让字幕来回跳），
    # 也是安装程序判断「旧版本还开着」的依据，名称必须与 installer.iss 的 AppMutex 一致。
    if not single_instance.acquire():
        single_instance.warn_already_running()
        return
    ui = settings.ui_state()
    lang_name = {"en": "英译中", "ja": "日译中"}.get(ui["lang"], ui["lang"])
    print("=" * 50)
    initial = settings.resolved(settings.load())
    print("看剧字幕（{}）当前语言: {}".format(
        "本地离线" if initial["is_local"] else "云端 " + settings.describe(settings.load()),
        lang_name))
    print("程序目录: {}".format(paths.app_dir()))
    print("日志目录: {}".format(paths.log_dir()))
    print("=" * 50)

    # 检测计算设备
    devices, device_info = available_devices()
    print("[设备检测] {}".format(device_info))
    print("[可选设备] {}".format(devices))

    app = QApplication(sys.argv)
    # 主窗口是 Tool 类型，不带 WA_QuitOnClose；设置对话框、消息框这类次级窗口反而
    # 带这个属性。若开启"关掉最后一个窗口就退出"，关掉任意一个弹窗都会被误判成
    # 最后一个窗口，整个程序直接退出（表现为保存设置后闪退）。
    # 改为只在用户点关闭按钮时显式退出，见 SubtitleWindow.closeEvent。
    app.setQuitOnLastWindowClosed(False)

    segment_queue = queue.Queue()
    window = SubtitleWindow()
    window.set_devices(devices, device_info)

    # 按钮点击 -> 置灰按钮并把切换指令放入队列，由工作线程安全处理
    def on_lang_clicked(new_lang):
        window.set_busy(True)
        segment_queue.put(("LANG", new_lang))

    def on_device_clicked(new_device):
        window.set_busy(True)
        segment_queue.put(("DEVICE", new_device))

    window.bridge.lang_changed.connect(on_lang_clicked)
    window.bridge.device_changed.connect(on_device_clicked)
    window.set_engine_label(engine_short_label())

    def on_engine_changed():
        """设置已保存，交给工作线程重建翻译器。"""
        segment_queue.put(("TRANSLATE", None))

    window.bridge.engine_changed.connect(on_engine_changed)
    window.show()

    def check_update(manual=False):
        """后台查一次 GitHub 最新发布。

        启动时检查（manual=False）断网一律静默；用户主动点按钮时才回传失败原因。
        """
        if manual:
            info, error = updater.check_detailed(cfg.APP_VERSION)
            try:
                window.bridge.update_checked.emit({"info": info, "error": error})
            except RuntimeError:
                pass  # 窗口已销毁，忽略
            return

        info = updater.check(cfg.APP_VERSION)
        if not info:
            return
        try:
            window.bridge.update_ready.emit(info)
        except RuntimeError:
            pass

    def on_update_requested():
        threading.Thread(target=check_update, kwargs={"manual": True},
                         daemon=True, name="update-button").start()

    window.bridge.update_requested.connect(on_update_requested)
    threading.Thread(target=check_update, daemon=True, name="update-check").start()

    def on_audio_device_changed(name):
        """切换声音来源：放到后台线程重开音频流，避免界面卡住几秒。"""
        if capture is None:
            window.show_status("音频采集未启动，无法切换声音来源")
            return

        def work():
            try:
                actual = capture.switch_device(name)
                window.bridge.audio_device_ready.emit(actual)
            except Exception as exc:
                print("[声音来源] 切换失败: {}".format(exc))
                window.show_status("声音来源切换失败，详见日志")

        threading.Thread(target=work, daemon=True, name="audio-device-switch").start()

    window.bridge.audio_device_changed.connect(on_audio_device_changed)

    # 点「清空」时把识别上下文一起清掉，走同一条指令队列交给识别线程处理
    window.bridge.context_reset.connect(
        lambda: segment_queue.put(("RESET_CTX", None)))

    capture = None
    try:
        # 检测到人声时回调界面点亮「收音中」，让人知道程序确实在听
        capture = AudioCapture(segment_queue, ui["audio_device"],
                               voice_cb=window.show_voice)
        capture.start()
        # 常态提示放在基础状态里；检测到人声时另加「收音中」后缀
        window.show_status("监听中，等待声音...")
    except Exception as exc:
        print("[音频] 捕获启动失败: {}".format(exc))
        window.show_status("音频捕获启动失败：{}".format(exc))

    worker = threading.Thread(
        target=pipeline, args=(segment_queue, window), daemon=True, name="pipeline"
    )
    worker.start()

    try:
        code = app.exec()
    finally:
        if capture is not None:
            capture.stop()
        segment_queue.put(None)
        # 只关本程序拉起的服务；用户自己开的 Ollama 不动，那种情况这里是空操作
        ollama_launcher.stop_spawned()
        print("[退出] 已清理资源")
    sys.exit(code)


if __name__ == "__main__":
    main()
