"""真实桌面验收（windows 平台，非 offscreen）：分步心跳 + 卡点定位 + 截图像素校验。

用法：
  python tools/desktop_acceptance.py

行为：
  - 分步心跳日志：QApplication创建 / MainWindow构造 / show / 截图 / 退出，
    每步打印时间戳并写 tools/desktop_acceptance.log（含卡点定位）。
  - 看门狗线程：某步超过 step_timeout 秒未完成，明确打印"卡在：<步骤>"，不静默。
  - 检查中文字体、DPI、圆角、半透明/毛玻璃、悬浮窗、任务栏。
  - 截图保存 tools/desktop_shot.png，并做像素方差校验（非全黑/非全方块/非纯色）。

不假装验收：任何步骤失败或卡住都记录 FAIL 与卡点，不静默跳过。
"""
from __future__ import annotations

import importlib
import os
import sys
import threading
import time
import faulthandler

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# C 级看门狗：不依赖 GIL，主线程卡在原生调用时仍能打印堆栈定位卡点
_WATCHDOG_LOG = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "desktop_acceptance.log"), "a", encoding="utf-8")
faulthandler.dump_traceback_later(12, repeat=False, file=_WATCHDOG_LOG, exit=False)
# 收到 SIGTERM（如 timeout 杀进程）时先 dump 堆栈再退出，确保卡点堆栈落盘
try:
    import signal

    def _on_sigterm(signum, frame):
        faulthandler.dump_traceback(file=_WATCHDOG_LOG, all_threads=True)
        _WATCHDOG_LOG.flush()
        os._exit(124)

    signal.signal(signal.SIGTERM, _on_sigterm)
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, "desktop_acceptance.log")
SHOT_PATH = os.path.join(HERE, "desktop_shot.png")
STEP_TIMEOUT = 8.0  # 每步超时秒数

_CURRENT_STEP = "初始化"
_START = time.time()
_LOG_LOCK = threading.Lock()


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] (+{time.time()-_START:5.1f}s) {msg}"
    with _LOG_LOCK:
        print(line, flush=True)
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def watchdog() -> None:
    """看门狗：检测某步超时，明确打印卡点（不杀进程，仅定位）。"""
    while True:
        time.sleep(1)
        # 主流程结束时 _DONE 置位
        if _DONE.is_set():
            return
        elapsed = time.time() - _STEP_TS[0]
        if elapsed > STEP_TIMEOUT and not _WARNED.is_set():
            _WARNED.set()
            log(f"⚠ 卡点定位：步骤「{_CURRENT_STEP}」已耗时 {elapsed:.1f}s "
                f"超过 {STEP_TIMEOUT}s —— 疑似原生调用阻塞（如无人值守会话的桌面GUI）")


def step(name: str) -> None:
    global _CURRENT_STEP
    _CURRENT_STEP = name
    _STEP_TS[0] = time.time()
    _WARNED.clear()
    log(f"→ 开始：{name}")


_DONE = threading.Event()
_WARNED = threading.Event()
_STEP_TS = [time.time()]

RESULTS: dict = {}


def check(name, fn):
    step(name)
    try:
        detail = fn()
        RESULTS[name] = {"ok": True, "detail": str(detail)}
        log(f"✓ {name}: {detail}")
    except Exception as e:
        RESULTS[name] = {"ok": False, "detail": f"{type(e).__name__}: {e}"}
        log(f"✗ {name}: {type(e).__name__}: {e}")
    return RESULTS[name]


def pixel_variance(path: str) -> dict:
    """截图像素校验：非全黑/非全方块/非纯色。用标准库解析 PNG 的 IDAT 方差近似。"""
    import struct
    import zlib
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return {"ok": False, "detail": "非PNG文件"}
        # 解析 IHDR 拿宽高
        w, h = struct.unpack(">II", data[16:24])
        # 收集所有 IDAT 解压
        idat = b""
        pos = 8
        while pos < len(data):
            ln = struct.unpack(">I", data[pos:pos + 4])[0]
            typ = data[pos + 4:pos + 8]
            if typ == b"IDAT":
                idat += data[pos + 8:pos + 8 + ln]
            pos += 12 + ln
        raw = zlib.decompress(idat)
        # 采样亮度方差（每 97 字节取一个，避免全量扫描开销）
        samples = raw[::97]
        if not samples:
            return {"ok": False, "detail": "无像素数据"}
        mean = sum(samples) / len(samples)
        var = sum((x - mean) ** 2 for x in samples) / len(samples)
        size_ok = w > 100 and h > 100
        # 全黑：均值接近0；纯色：方差接近0
        non_black = mean > 8
        non_flat = var > 20
        ok = size_ok and non_black and non_flat
        return {"ok": ok, "detail": f"{w}x{h} 亮度均值={mean:.1f} 方差={var:.1f} "
                f"尺寸OK={size_ok} 非全黑={non_black} 非纯色={non_flat}"}
    except Exception as e:
        return {"ok": False, "detail": f"像素校验异常：{type(e).__name__}: {e}"}


def main() -> int:
    # 追加分隔（不清空，避免截断 faulthandler 已打开的句柄）
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(f"\n=== 真实桌面验收 {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
    threading.Thread(target=watchdog, daemon=True).start()
    log(f"平台={os.environ.get('QT_QPA_PLATFORM', '(system default)')} 超时={STEP_TIMEOUT}s")
    os.environ.pop("QT_QPA_PLATFORM", None)  # 强制 windows 平台

    step("QApplication创建")
    from app.qt_compat import QApplication, QT_BINDING, QTimer
    import importlib as _il
    QFontDatabase = getattr(_il.import_module(QT_BINDING + ".QtGui"), "QFontDatabase")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("学习小助手")
    log(f"Qt binding={QT_BINDING} platform={app.platformName()}")

    check("中文字体", lambda: (
        lambda fams: f"中文字体族 {len([f for f in fams if any(k in f for k in ('雅黑','黑体','宋体','YaHei','SimHei','SimSun','Microsoft'))])} 个"
    )(QFontDatabase.families()))
    check("DPI信息", lambda: (lambda s: f"DPI={s.logicalDotsPerInch() if s else 'N/A'} "
          f"像素比={s.devicePixelRatio() if s else 'N/A'}")(app.primaryScreen()))

    from app.core.config import Config
    from app.data.provider_factory import create_provider
    from app.core.theme import apply_scheme_from_config
    from app.ui.theme import apply_theme
    from app.ui.main_window import MainWindow
    cfg = Config()
    apply_scheme_from_config(cfg)
    apply_theme(full=False)

    win_holder = {}

    def boot():
        win_holder["win"] = MainWindow(cfg, create_provider(cfg))
        return "MainWindow 构造成功"

    check("MainWindow构造", boot)

    def show():
        if "win" not in win_holder:
            raise RuntimeError("窗口未构造，无法 show")
        win_holder["win"].show()
        return "show 成功"

    check("show窗口", show)

    def effects():
        w = win_holder.get("win")
        if not w:
            return "窗口未构造，跳过"
        return (f"圆角属性={w.property('rounded')}, 透明度={w.windowOpacity()}, "
                f"窗口标志={int(w.windowFlags())}")

    check("圆角半透明毛玻璃", effects)

    def floating():
        from app.ui.follow_panel import FloatingChartWindow
        f = FloatingChartWindow("600519.SH", create_provider(cfg), cfg)
        f.show()
        return f"悬浮窗show OK 透明度={f.windowOpacity()}"

    check("悬浮窗", floating)

    def taskbar():
        from app.ui.taskbar_ticker import TaskbarTicker
        t = TaskbarTicker(cfg)
        t.show()
        return "任务栏滚动条show OK"

    check("任务栏", taskbar)

    def grab():
        w = win_holder.get("win")
        if not w:
            raise RuntimeError("窗口未构造，无法截图")
        pix = w.grab()
        saved = pix.save(SHOT_PATH)
        if not saved:
            raise RuntimeError("截图保存失败")
        return f"截图 {pix.width()}x{pix.height()} -> {SHOT_PATH}"

    check("截图保存", grab)
    check("截图像素校验", lambda: (lambda r: (
        (_ for _ in ()).throw(RuntimeError(r["detail"])) if not r["ok"] else r["detail"]
    ))(pixel_variance(SHOT_PATH)))

    step("退出")
    log("验收流程结束，退出事件循环")
    _DONE.set()
    QTimer.singleShot(100, app.quit)
    app.exec()

    print("\n=== 真实桌面验收结果 ===")
    for k, v in RESULTS.items():
        print(f"[{'OK' if v['ok'] else 'FAIL'}] {k}: {v['detail']}")
    ok = all(v["ok"] for v in RESULTS.values())
    log(f"总结: {'全部通过' if ok else '存在失败项'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
