import json
import math
import queue
from pathlib import Path

import pyautogui
import keyboard
import time
import threading
import pygetwindow as gw
import tkinter as tk
from tkinter import ttk, messagebox

try:
    import winsound  # 仅 Windows 自带
except ImportError:
    winsound = None

# --- 配置参数 (默认值，可在 GUI 中修改) ---
TARGET_WINDOW_TITLE = "Russian Fishing 4"

# --- 状态 ---
IDLE = "idle"  # 待命
JIG = "jig"    # 自动循环点按
REEL = "reel"  # 持续收线 (按住 Shift+左键)

# profile id: 界面名称、主键的状态切换顺序、说明
PROFILES = {
    "jig": {
        "label": "Jig",
        "next": {IDLE: JIG, JIG: REEL, REEL: IDLE},
        "help": "主键: 开始点按 → 收线 → 停止",
    },
    "steady": {
        "label": "匀收",
        "next": {IDLE: REEL, JIG: IDLE, REEL: IDLE},
        "help": "主键: 开始收线 (按住 Shift+左键) → 停止",
    },
}
STATE_TEXT = {IDLE: "待命", JIG: "自动循环点按中", REEL: "持续收线中"}
STATE_BEEP = {IDLE: 400, JIG: 800, REEL: 1200}  # 提示音频率(Hz)

POLL = 0.02         # 轮询间隔(秒)
DEBOUNCE = 0.3      # 同一个切换键两次有效按下的最小间隔(秒)
REPEAT_RESET = 1.2  # 超过此时长没有按键事件，视为按键已松开(防止漏掉松开事件)

# --- 共享状态 ---
# 热键线程和 GUI 只修改状态；所有按键动作只由后台线程执行，避免互相抢按键。
state_lock = threading.Lock()
hold_time = 0.5      # 每次按住左键的时长(秒)
gap_time = 2.0       # 两次点按之间的间隔(秒)

profile = "jig"      # 当前 profile，见 PROFILES
state = IDLE
state_gen = 0        # 每次切换状态加 1，用于识别“状态已被改过”
target_seen = False  # 本次启动后是否已进入过目标窗口
last_error = ""      # 最近一次异常，显示在 GUI 中
shutdown = threading.Event()

# 脚本当前按住了哪些键，仅由后台线程读写
mouse_held = False
shift_held = False


def is_target_active():
    """检查目标窗口是否处于最前端；查询失败时按“不在”处理"""
    try:
        active_window = gw.getActiveWindow()
        if active_window is None:
            return False
        return TARGET_WINDOW_TITLE.lower() in active_window.title.lower()
    except Exception:
        return False


def get_times():
    """线程安全地读取当前 hold_time / gap_time"""
    with state_lock:
        return hold_time, gap_time


def get_state():
    with state_lock:
        return state, state_gen, target_seen


def change_state(new_state, seen=True, only_if_gen=None, error=""):
    """切换状态。seen=False 表示从 GUI 启动，先等待用户切回游戏窗口。
    only_if_gen 不为 None 时，仅当状态未被别人改过才切换。"""
    global state, state_gen, target_seen, last_error
    with state_lock:
        if only_if_gen is not None and only_if_gen != state_gen:
            return False
        changed = new_state != state
        state = new_state
        state_gen += 1
        target_seen = seen
        last_error = error
    if changed:
        print(f">>> {STATE_TEXT[new_state]}")
        beep(STATE_BEEP[new_state])
    return True


def beep(freq):
    """播放提示音 (Beep 会阻塞，放到单独线程)"""
    if winsound is None:
        return

    def play():
        try:
            winsound.Beep(freq, 120)
        except RuntimeError:
            pass

    threading.Thread(target=play, daemon=True).start()


# --- 按键动作 (只允许后台线程调用) ---
def press_mouse():
    global mouse_held
    mouse_held = True  # 先标记，按下时出错也会被释放
    pyautogui.mouseDown(button='left')


def press_shift():
    global shift_held
    shift_held = True
    pyautogui.keyDown('shift')


def release_keys():
    """松开脚本按住的键；没按过的键不碰。
    暂时关闭 FAILSAFE，保证鼠标在屏幕角落时也能松开；某一步失败不影响其余步骤，
    失败的键保留标记，下一轮重试。"""
    global mouse_held, shift_held
    old_failsafe = pyautogui.FAILSAFE
    pyautogui.FAILSAFE = False
    try:
        if mouse_held:
            try:
                pyautogui.mouseUp(button='left')
                mouse_held = False
            except Exception as e:
                print(f"松开左键失败: {e!r}")
        if shift_held:
            ok = True
            # 释放所有 Shift 变体，防止卡键
            for key in ('shift', 'shiftleft', 'shiftright'):
                try:
                    pyautogui.keyUp(key)
                except Exception as e:
                    ok = False
                    print(f"松开 {key} 失败: {e!r}")
            shift_held = not ok
    finally:
        pyautogui.FAILSAFE = old_failsafe


def wait_in_state(gen, seconds):
    """等待指定时长；状态改变、离开目标窗口或程序退出时提前返回 False"""
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if shutdown.is_set() or get_state()[1] != gen or not is_target_active():
            return False
        time.sleep(POLL)
    return get_state()[1] == gen


def worker_step():
    """根据当前状态执行一步动作"""
    global target_seen
    current, gen, seen = get_state()

    if current == IDLE:
        if mouse_held or shift_held:
            release_keys()
        time.sleep(POLL)
        return

    if not is_target_active():
        if seen:
            print("检测到窗口切换，自动松开按键。")
            change_state(IDLE, only_if_gen=gen)
        if mouse_held or shift_held:
            release_keys()
        time.sleep(POLL)
        return

    if not seen:
        with state_lock:
            if state_gen == gen:
                target_seen = True

    if current == REEL:
        if not shift_held:
            press_shift()
        if not mouse_held:  # 从点按切过来时按键可能仍按着，直接接管
            press_mouse()
        time.sleep(POLL)
        return

    # JIG: 按住 Shift+左键 hold_time，松开，再等待 gap_time
    if mouse_held or shift_held:
        release_keys()
    ht, gt = get_times()
    press_shift()
    press_mouse()
    if wait_in_state(gen, ht):
        release_keys()
        wait_in_state(gen, gt)
    # 提前返回时不在这里松开，由下一步按新状态决定松开或交给收线


def auto_worker():
    """后台线程：唯一操作按键的地方。出错时松开按键并回到待命，线程不退出"""
    try:
        while not shutdown.is_set():
            try:
                worker_step()
            except Exception as e:
                print(f"执行出错，已回到待命: {e!r}")
                change_state(IDLE, error=type(e).__name__)
    finally:
        if mouse_held or shift_held:
            release_keys()


# --- 控制入口 (热键 / GUI) ---
def start_jig():
    """直接开始点按，也可从收线切回；仅 Jig profile 有效"""
    if profile == "jig" and is_target_active() and get_state()[0] != JIG:
        change_state(JIG)


def stop_all():
    """任何状态下都停止并回到待命"""
    change_state(IDLE)


def cycle_state():
    """主键：按当前 profile 的顺序切换状态"""
    change_state(PROFILES[profile]["next"][get_state()[0]])


def set_profile(name):
    """切换 profile：先停止当前动作，再保存。返回错误提示，成功则返回空字符串"""
    global profile
    stop_all()
    profile = name
    return save_config()


# --- 快捷键 ---
CONFIG_PATH = Path.home() / ".autojigrf4_keys.json"

# 动作 id: (界面名称, 默认按键, 执行函数, 是否为切换键)
ACTIONS = {
    "cycle": ("主键", "\\", cycle_state, True),
    "jig": ("直接开始点按 (仅 Jig)", "[", start_jig, False),
    "stop": ("紧急停止", "]", stop_all, False),
}

# 动作 id -> {"name": 显示名, "codes": [扫描码]}
# 用扫描码匹配：收线时 Shift 按着，按键名会变 (如 [ 变成 {)，扫描码不变。
bindings = {}
toggle_state = {}       # 动作 id -> [是否按下, 最近事件时间, 最近触发时间]
capture_callback = None  # 设置按键时，下一次按键交给它处理


def default_bindings():
    return {action: {"name": key, "codes": list(keyboard.key_to_scan_codes(key))}
            for action, (_, key, _, _) in ACTIONS.items()}


def parse_bindings(data):
    """检查保存的按键，无效时抛出异常"""
    saved = {}
    for action in ACTIONS:
        name, codes = data[action]["name"], data[action]["codes"]
        if not (isinstance(name, str) and isinstance(codes, list) and codes
                and all(type(c) is int for c in codes)):
            raise ValueError(f"{action} 的按键无效")
        saved[action] = {"name": name, "codes": codes}
    all_codes = [c for b in saved.values() for c in set(b["codes"])]
    if len(all_codes) != len(set(all_codes)):
        raise ValueError("按键重复")
    return saved


def parse_time(value):
    """转换为非负有限数字，无效时抛出 ValueError (nan / inf 也不接受)"""
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("时长必须为非负数字")
    return number


def load_config():
    """读取保存的按键、时长和 profile；各部分互不影响，缺失或无效的部分使用默认值"""
    global bindings, hold_time, gap_time, profile
    bindings = default_bindings()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError) as e:
        print(f"设置读取失败，使用默认值: {e!r}")
        return
    try:
        bindings = parse_bindings(data)
    except (ValueError, KeyError, TypeError) as e:
        print(f"按键设置无效，使用默认按键: {e!r}")
    if isinstance(data, dict) and data.get("profile") in list(PROFILES):
        profile = data["profile"]
    if isinstance(data, dict) and "hold_time" in data and "gap_time" in data:
        try:
            ht, gt = parse_time(data["hold_time"]), parse_time(data["gap_time"])
        except (ValueError, TypeError) as e:
            print(f"时长设置无效，使用默认时长: {e!r}")
        else:
            with state_lock:
                hold_time, gap_time = ht, gt


def save_config():
    """保存按键、时长和 profile。返回错误提示，成功则返回空字符串"""
    ht, gt = get_times()
    data = {**bindings, "hold_time": ht, "gap_time": gt, "profile": profile}
    try:
        CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    except OSError as e:
        return f"设置已生效，但保存失败，下次启动会恢复：{e}"
    return ""


def set_binding(action, name, code):
    """修改一个按键并保存。返回错误提示，成功则返回空字符串"""
    global bindings
    if keyboard.is_modifier(code):
        return "不能使用 Shift / Ctrl / Alt / Win，收线时脚本会按住 Shift。"
    for other, b in bindings.items():
        if other != action and code in b["codes"]:
            return f"“{name}” 已用于：{ACTIONS[other][0]}"
    bindings = {**bindings, action: {"name": name, "codes": [code]}}
    toggle_state.pop(action, None)
    return save_config()


def accept_toggle(action, is_down):
    """切换键：忽略长按产生的重复事件和过快连按，仅在目标窗口内有效"""
    st = toggle_state.setdefault(action, [False, float("-inf"), float("-inf")])
    if not is_down:
        st[0] = False
        return False
    now = time.monotonic()
    repeating = st[0] and now - st[1] < REPEAT_RESET
    st[0], st[1] = True, now
    if repeating or now - st[2] < DEBOUNCE or not is_target_active():
        return False
    st[2] = now
    return True


def on_key_event(event):
    """所有键盘事件的入口 (在 keyboard 库的线程中运行)"""
    is_down = event.event_type == "down"
    callback = capture_callback
    if callback is not None:
        if is_down:
            callback(event.name or f"键码 {event.scan_code}", event.scan_code)
        return
    for action, b in bindings.items():
        if event.scan_code in b["codes"]:
            _, _, func, is_toggle = ACTIONS[action]
            if accept_toggle(action, is_down) if is_toggle else is_down:
                func()
            return


def register_hotkeys():
    load_config()
    keyboard.hook(on_key_event)


# =========================== GUI ===========================
def build_gui():
    global TARGET_WINDOW_TITLE, hold_time, gap_time

    root = tk.Tk()
    root.title("AutoJig RF4")
    root.resizable(False, False)

    frm = ttk.Frame(root, padding=12)
    frm.grid(row=1, column=0, sticky="nsew")

    # --- profile ---
    prof_frm = ttk.LabelFrame(root, text="Profile (切换后立即生效并保存)", padding=8)
    prof_frm.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 0))
    profile_var = tk.StringVar(value=profile)
    help_var = tk.StringVar()

    def refresh_profile():
        help_var.set(PROFILES[profile]["help"])
        # 匀收用不到点按时长
        for entry in (hold_entry, gap_entry):
            entry.config(state="normal" if profile == "jig" else "disabled")

    def on_profile_change():
        error = set_profile(profile_var.get())
        refresh_profile()
        if error:
            messagebox.showwarning("保存设置", error)

    for col, (name, info) in enumerate(PROFILES.items()):
        ttk.Radiobutton(prof_frm, text=info["label"], value=name, variable=profile_var,
                        command=on_profile_change).grid(row=0, column=col, padx=(0, 16))
    ttk.Label(prof_frm, textvariable=help_var, foreground="gray").grid(
        row=1, column=0, columnspan=len(PROFILES) + 1, sticky="w", pady=(4, 0))

    # --- 目标窗口标题 ---
    ttk.Label(frm, text="目标窗口标题:").grid(row=0, column=0, sticky="w", pady=4)
    title_var = tk.StringVar(value=TARGET_WINDOW_TITLE)
    ttk.Entry(frm, textvariable=title_var, width=24).grid(row=0, column=1, pady=4)

    # --- hold_time ---
    ttk.Label(frm, text="按住时长 hold_time (秒):").grid(row=1, column=0, sticky="w", pady=4)
    hold_var = tk.StringVar(value=str(hold_time))
    hold_entry = ttk.Entry(frm, textvariable=hold_var, width=24)
    hold_entry.grid(row=1, column=1, pady=4)

    # --- gap_time ---
    ttk.Label(frm, text="间隔时长 gap_time (秒):").grid(row=2, column=0, sticky="w", pady=4)
    gap_var = tk.StringVar(value=str(gap_time))
    gap_entry = ttk.Entry(frm, textvariable=gap_var, width=24)
    gap_entry.grid(row=2, column=1, pady=4)

    # --- 快捷键设置 ---
    key_frm = ttk.LabelFrame(frm, text="快捷键 (点按钮后按新键，立即生效并保存)", padding=8)
    key_frm.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
    key_frm.columnconfigure(0, weight=1)
    key_btns = {}
    capturing = None   # 正在设置的动作 id
    captured = queue.SimpleQueue()  # 键盘线程 -> GUI 线程

    def end_capture():
        nonlocal capturing
        global capture_callback
        capture_callback = None
        capturing = None
        for action, btn in key_btns.items():
            btn.config(text=bindings[action]["name"])

    def begin_capture(action):
        nonlocal capturing
        global capture_callback
        end_capture()
        while not captured.empty():
            captured.get()
        root.focus_set()  # 移开按钮焦点，否则按空格会再次点击按钮
        capturing = action
        key_btns[action].config(text="请按键… (Esc 取消)")
        capture_callback = lambda name, code: captured.put((name, code))

    def poll_capture():
        if capturing is not None and not captured.empty():
            action = capturing
            name, code = captured.get()
            error = "" if name == "esc" else set_binding(action, name, code)
            end_capture()
            if error:
                messagebox.showerror("按键设置", error)
        root.after(50, poll_capture)

    def on_focus_out(event):
        # 切到其他窗口时取消设置，避免录到别处的按键
        if event.widget is root and capturing is not None:
            end_capture()

    for row, (action, info) in enumerate(ACTIONS.items()):
        ttk.Label(key_frm, text=info[0]).grid(row=row, column=0, sticky="w", pady=2)
        btn = ttk.Button(key_frm, text=bindings[action]["name"], width=18,
                         command=lambda a=action: begin_capture(a))
        btn.grid(row=row, column=1, pady=2)
        key_btns[action] = btn
    root.bind("<FocusOut>", on_focus_out)
    poll_capture()

    # --- 状态标签 ---
    status_var = tk.StringVar(value="状态: 待命")
    status_lbl = ttk.Label(frm, textvariable=status_var, foreground="gray")
    status_lbl.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 4))

    def apply_settings():
        """把 GUI 中的数值写回全局变量"""
        global TARGET_WINDOW_TITLE, hold_time, gap_time
        try:
            if profile == "jig":
                ht = parse_time(hold_var.get())
                gt = parse_time(gap_var.get())
            else:
                ht, gt = get_times()  # 匀收不用时长，沿用已保存的值
        except ValueError:
            messagebox.showerror("输入错误", "hold_time 和 gap_time 必须为非负数字。")
            return False
        TARGET_WINDOW_TITLE = title_var.get().strip() or TARGET_WINDOW_TITLE
        with state_lock:
            hold_time = ht
            gap_time = gt
        error = save_config()
        if error:
            messagebox.showwarning("保存设置", error)
        return True

    def on_start():
        if not apply_settings():
            return
        change_state(PROFILES[profile]["next"][IDLE], seen=False)  # 等切回游戏窗口后才开始

    def on_stop():
        stop_all()

    # --- 按钮 ---
    btn_frm = ttk.Frame(frm)
    btn_frm.grid(row=4, column=0, columnspan=2, pady=(8, 0))
    ttk.Button(btn_frm, text="应用并保存", command=apply_settings).grid(row=0, column=0, padx=4)
    ttk.Button(btn_frm, text="开始 (Start)", command=on_start).grid(row=0, column=1, padx=4)
    ttk.Button(btn_frm, text="停止 (Stop)", command=on_stop).grid(row=0, column=2, padx=4)

    # --- 说明 ---
    tip = ("快捷键在游戏窗口内使用。\n"
           "切出游戏窗口会自动松开并回到待命。")
    ttk.Label(frm, text=tip, foreground="gray").grid(
        row=6, column=0, columnspan=2, sticky="w", pady=(8, 0))

    colors = {IDLE: "gray", JIG: "green", REEL: "blue"}

    def refresh_status():
        current, _, seen = get_state()
        text = f"状态: {STATE_TEXT[current]}"
        color = colors[current]
        if current != IDLE and not seen:
            text += " (等待切回游戏窗口)"
        elif current == IDLE and last_error:
            text += f" (出错已停止: {last_error})"
            color = "red"
        status_var.set(text)
        status_lbl.config(foreground=color)
        root.after(200, refresh_status)

    refresh_profile()
    refresh_status()
    return root


if __name__ == "__main__":
    print(f"程序启动，目标窗口锁定为: {TARGET_WINDOW_TITLE}")

    # 后台线程执行所有按键动作
    worker = threading.Thread(target=auto_worker, daemon=True)
    worker.start()
    register_hotkeys()

    # 主线程运行 GUI；无论如何退出，都等后台线程松开按键
    try:
        build_gui().mainloop()
    finally:
        shutdown.set()
        worker.join(timeout=3)
