"""全局快捷键（Windows RegisterHotKey，纯 ctypes，无第三方依赖）。

修复要点：
  1. 绑定到主窗口句柄（HWND）而非 NULL：WM_HOTKEY 才会投递到窗口的 nativeEvent；
  2. 窗口重建（切换置顶/显示模式导致 HWND 变化）后由调用方重新注册；
  3. 注册失败时用 GetLastError 区分「被其他软件占用(1409)」与其他错误，返回原因供冲突回退；
  4. MOD_NOREPEAT 防止长按重复触发。
非 Windows 平台静默降级为不可用。
"""
from __future__ import annotations

import sys

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

VK = {
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34, "5": 0x35,
    "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45, "f": 0x46,
    "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A, "k": 0x4B, "l": 0x4C,
    "m": 0x4D, "n": 0x4E, "o": 0x4F, "p": 0x50, "q": 0x51, "r": 0x52,
    "s": 0x53, "t": 0x54, "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58,
    "y": 0x59, "z": 0x5A,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B,
    "escape": 0x1B, "backspace": 0x08, "insert": 0x2D, "delete": 0x2E,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "numpad0": 0x60, "numpad1": 0x61, "numpad2": 0x62, "numpad3": 0x63,
    "numpad4": 0x64, "numpad5": 0x65, "numpad6": 0x66, "numpad7": 0x67,
    "numpad8": 0x68, "numpad9": 0x69,
}

KEY_DISPLAY = {
    "space": "Space", "tab": "Tab", "enter": "Enter", "return": "Enter",
    "esc": "Esc", "escape": "Esc", "backspace": "Backspace",
    "insert": "Insert", "delete": "Delete", "home": "Home", "end": "End",
    "pageup": "PageUp", "pagedown": "PageDown",
    "left": "Left", "up": "Up", "right": "Right", "down": "Down",
}

MODS = ("ctrl", "control", "alt", "shift", "win", "meta")


def parse_hotkey(text: str):
    """解析 2~3 键全局快捷键，如 'Alt+S' / 'Ctrl+Alt+S' / 'Ctrl+Shift+F9'。

    规则：恰好 1 个主键 + 1~2 个修饰键（共 2 或 3 个键位），至少包含 1 个修饰键。
    返回 (mods, vk, 规范化显示)；失败返回 (None, None, '')。
    """
    if not text:
        return None, None, ""
    raw = str(text).replace("＋", "+").replace(" ", "").replace("，", "+").replace(",", "+")
    parts = [p.strip().lower() for p in raw.split("+") if p.strip()]
    # 支持 2~3 个键位组合：修饰键 + 1 个主键
    if len(parts) < 2 or len(parts) > 3:
        return None, None, ""
    mods = 0
    key_token = None
    key_vk = None
    mod_count = 0
    for p in parts:
        if p in ("ctrl", "control"):
            mods |= MOD_CONTROL
            mod_count += 1
        elif p == "alt":
            mods |= MOD_ALT
            mod_count += 1
        elif p == "shift":
            mods |= MOD_SHIFT
            mod_count += 1
        elif p in ("win", "meta"):
            mods |= MOD_WIN
            mod_count += 1
        elif p in VK:
            if key_vk is not None:
                return None, None, ""      # 多个主键无效
            key_vk = VK[p]
            key_token = p
        else:
            return None, None, ""
    if key_vk is None or mod_count < 1:
        return None, None, ""
    key_disp = KEY_DISPLAY.get(key_token)
    if key_disp is None:
        key_disp = key_token.upper() if len(key_token) <= 2 else key_token.capitalize()
    display = "+".join(
        ["Ctrl"] * bool(mods & MOD_CONTROL) + ["Alt"] * bool(mods & MOD_ALT)
        + ["Shift"] * bool(mods & MOD_SHIFT) + ["Win"] * bool(mods & MOD_WIN)
    ) + "+" + key_disp
    return mods, key_vk, display


def hotkey_id_from_message(message):
    """从 Windows MSG 指针中解析 WM_HOTKEY 的 wParam（热键 id）；非热键返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes
        addr = int(message)
        if not addr:
            return None
        msg = wintypes.MSG.from_address(addr)
        if int(msg.message) == WM_HOTKEY:
            return int(msg.wParam)
    except Exception:
        pass
    return None


class HotkeyManager:
    """注册/注销全局热键；窗口通过 nativeEvent 收到 WM_HOTKEY 后按 id 分发。"""

    def __init__(self):
        self._user32 = None
        self._registered: dict[int, str] = {}   # id -> 实际生效的快捷键
        self._hwnd = None
        self._available = False
        self.last_error: dict[int, str] = {}    # id -> 失败原因（冲突 / 解析失败等）
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                u = ctypes.WinDLL("user32", use_last_error=True)
                u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
                u.RegisterHotKey.restype = wintypes.BOOL
                u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
                u.UnregisterHotKey.restype = wintypes.BOOL
                self._user32 = u
                self._available = True
            except Exception:
                self._user32 = None
                self._available = False

    @property
    def available(self) -> bool:
        return self._available

    def set_hwnd(self, hwnd) -> None:
        """绑定接收 WM_HOTKEY 的主窗口句柄；句柄变化时旧注册已失效，清空记录。"""
        try:
            h = int(hwnd) if hwnd else None
        except Exception:
            h = None
        if h != self._hwnd:
            self._registered.clear()
            self._hwnd = h

    def register(self, hotkey_id: int, text: str, hwnd=None) -> tuple[bool, str]:
        """注册热键，返回 (是否成功, 失败原因)。"""
        if not self._available:
            return False, "当前系统不支持全局快捷键"
        if hwnd is not None:
            self.set_hwnd(hwnd)
        if self._hwnd is None:
            return False, "主窗口句柄未就绪"
        mods, vk, _disp = parse_hotkey(text)
        if mods is None or vk is None:
            self.last_error[hotkey_id] = f"快捷键格式无效：{text}"
            return False, self.last_error[hotkey_id]
        if hotkey_id in self._registered:
            self._unregister_one(hotkey_id)
        try:
            ok = self._user32.RegisterHotKey(self._hwnd, int(hotkey_id),
                                             int(mods) | MOD_NOREPEAT, int(vk))
        except Exception:
            ok = False
        if ok:
            self._registered[hotkey_id] = text
            self.last_error.pop(hotkey_id, None)
            return True, ""
        err = 0
        try:
            import ctypes
            err = int(ctypes.get_last_error())
        except Exception:
            pass
        if err == ERROR_HOTKEY_ALREADY_REGISTERED:
            reason = f"{text} 已被其他程序占用（冲突）"
        else:
            reason = f"{text} 注册失败（错误码 {err}）"
        self.last_error[hotkey_id] = reason
        return False, reason

    def _unregister_one(self, hotkey_id: int) -> None:
        self._registered.pop(hotkey_id, None)
        if not self._available or self._hwnd is None:
            return
        try:
            self._user32.UnregisterHotKey(self._hwnd, int(hotkey_id))
        except Exception:
            pass

    def unregister(self, hotkey_id: int) -> None:
        self._unregister_one(hotkey_id)

    def unregister_all(self) -> None:
        for hid in list(self._registered):
            self._unregister_one(hid)
        self._registered.clear()

    def registered(self) -> dict[int, str]:
        return dict(self._registered)

    def is_registered(self, hotkey_id: int) -> bool:
        return hotkey_id in self._registered

    @staticmethod
    def is_hotkey_message(msg) -> bool:
        try:
            return int(msg) == WM_HOTKEY
        except Exception:
            return False
