import pyautogui
import keyboard
import time
import threading
import pygetwindow as gw
import tkinter as tk
from tkinter import ttk, messagebox

# --- 配置参数 (默认值，可在 GUI 中修改) ---
TARGET_WINDOW_TITLE = "Russian Fishing 4"

# --- 共享状态 ---
# 这些值可由 GUI 修改；用锁保护数值参数的读写。
state_lock = threading.Lock()
hold_time = 0.5      # 每次按住左键的时长(秒)
gap_time = 2.0       # 两次点按之间的间隔(秒)

auto_running = False       # 是否处于自动循环点按模式
is_manual_holding = False  # 是否处于手动持续按住状态


def is_target_active():
    """检查目标窗口是否处于最前端"""
    active_window = gw.getActiveWindow()
    if active_window is not None:
        return TARGET_WINDOW_TITLE.lower() in active_window.title.lower()
    return False


def get_times():
    """线程安全地读取当前 hold_time / gap_time"""
    with state_lock:
        return hold_time, gap_time


def start_auto():
    """开始自动循环点按"""
    global auto_running
    auto_running = True


def stop_auto():
    """停止自动循环点按，并确保释放左键"""
    global auto_running, is_manual_holding
    auto_running = False
    pyautogui.mouseUp(button='left')
    is_manual_holding = False


def toggle_manual_hold():
    """切换手动按住左键的状态"""
    global is_manual_holding
    if not is_target_active():
        return  # 如果不是目标窗口，不触发

    if not is_manual_holding:
        pyautogui.mouseDown(button='left')
        is_manual_holding = True
        print(">>> 已开启持续收线 (按住左键)")
    else:
        pyautogui.mouseUp(button='left')
        is_manual_holding = False
        print(">>> 已停止持续收线 (松开左键)")


def auto_worker():
    """后台线程：当 auto_running 为 True 时执行循环点按逻辑"""
    global auto_running, is_manual_holding
    while True:
        if not auto_running:
            time.sleep(0.05)
            continue

        # 如果此时开启了手动长按，则跳过自动循环逻辑，避免冲突
        if is_manual_holding:
            time.sleep(0.1)
            continue

        ht, gt = get_times()

        if is_target_active():
            pyautogui.mouseDown(button='left')
            # 保持按住，期间检查是否被要求停止
            start_hold = time.time()
            while time.time() - start_hold < ht:
                if not auto_running:
                    break
                time.sleep(0.02)
            pyautogui.mouseUp(button='left')

        if not auto_running:
            continue

        # 间隔时间等待
        start_gap = time.time()
        while time.time() - start_gap < gt:
            if not auto_running:
                break
            # 在等待间隙如果切换了窗口，且处于长按状态，自动释放安全保护
            if is_manual_holding and not is_target_active():
                pyautogui.mouseUp(button='left')
                is_manual_holding = False
                print("检测到窗口切换，已自动释放收线。")
            time.sleep(0.02)


# --- 快捷键注册（GUI 之外仍可用键盘控制）---
keyboard.add_hotkey('[', start_auto)
keyboard.add_hotkey(']', stop_auto)
keyboard.add_hotkey('\\', toggle_manual_hold)


# =========================== GUI ===========================
def build_gui():
    global TARGET_WINDOW_TITLE, hold_time, gap_time

    root = tk.Tk()
    root.title("AutoJig RF4")
    root.resizable(False, False)

    frm = ttk.Frame(root, padding=12)
    frm.grid(row=0, column=0, sticky="nsew")

    # --- 目标窗口标题 ---
    ttk.Label(frm, text="目标窗口标题:").grid(row=0, column=0, sticky="w", pady=4)
    title_var = tk.StringVar(value=TARGET_WINDOW_TITLE)
    ttk.Entry(frm, textvariable=title_var, width=24).grid(row=0, column=1, pady=4)

    # --- hold_time ---
    ttk.Label(frm, text="按住时长 hold_time (秒):").grid(row=1, column=0, sticky="w", pady=4)
    hold_var = tk.StringVar(value=str(hold_time))
    ttk.Entry(frm, textvariable=hold_var, width=24).grid(row=1, column=1, pady=4)

    # --- gap_time ---
    ttk.Label(frm, text="间隔时长 gap_time (秒):").grid(row=2, column=0, sticky="w", pady=4)
    gap_var = tk.StringVar(value=str(gap_time))
    ttk.Entry(frm, textvariable=gap_var, width=24).grid(row=2, column=1, pady=4)

    # --- 状态标签 ---
    status_var = tk.StringVar(value="状态: 待命")
    status_lbl = ttk.Label(frm, textvariable=status_var, foreground="gray")
    status_lbl.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 4))

    def apply_settings():
        """把 GUI 中的数值写回全局变量"""
        global TARGET_WINDOW_TITLE, hold_time, gap_time
        try:
            ht = float(hold_var.get())
            gt = float(gap_var.get())
            if ht < 0 or gt < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("输入错误", "hold_time 和 gap_time 必须为非负数字。")
            return False
        TARGET_WINDOW_TITLE = title_var.get().strip() or TARGET_WINDOW_TITLE
        with state_lock:
            hold_time = ht
            gap_time = gt
        return True

    def on_start():
        if not apply_settings():
            return
        start_auto()

    def on_stop():
        stop_auto()

    # --- 按钮 ---
    btn_frm = ttk.Frame(frm)
    btn_frm.grid(row=3, column=0, columnspan=2, pady=(8, 0))
    ttk.Button(btn_frm, text="应用设置", command=apply_settings).grid(row=0, column=0, padx=4)
    ttk.Button(btn_frm, text="开始 (Start)", command=on_start).grid(row=0, column=1, padx=4)
    ttk.Button(btn_frm, text="停止 (Stop)", command=on_stop).grid(row=0, column=2, padx=4)

    # --- 说明 ---
    tip = ("快捷键(游戏窗口内也可用):\n"
           "  [ : 开始自动循环点按\n"
           "  ] : 停止自动循环点按\n"
           "  \\ : 开启/关闭持续收线")
    ttk.Label(frm, text=tip, foreground="gray").grid(
        row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def refresh_status():
        if is_manual_holding:
            status_var.set("状态: 持续收线中 (手动长按)")
            status_lbl.config(foreground="blue")
        elif auto_running:
            status_var.set("状态: 自动循环点按中...")
            status_lbl.config(foreground="green")
        else:
            status_var.set("状态: 待命")
            status_lbl.config(foreground="gray")
        root.after(200, refresh_status)

    def on_close():
        stop_auto()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh_status()
    return root


if __name__ == "__main__":
    print(f"程序启动，目标窗口锁定为: {TARGET_WINDOW_TITLE}")

    # 后台线程执行自动点按逻辑
    worker = threading.Thread(target=auto_worker, daemon=True)
    worker.start()

    # 主线程运行 GUI
    app = build_gui()
    app.mainloop()
