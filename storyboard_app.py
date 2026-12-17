"""从视频自动提取每镜一帧，并保存一张排在首位的分镜组合图。"""

import json
import ctypes
import math
import queue
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk


CARD_WIDTH = 236
SHEET_COLUMNS = 3


def run(command):
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")


def video_duration(video):
    result = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)])
    if result.returncode:
        raise RuntimeError("无法读取视频。请确认文件完整，且 FFmpeg 支持其格式。")
    try:
        return float(json.loads(result.stdout)["format"]["duration"])
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("无法读取视频时长。") from exc


def frame_times(duration, interval):
    return [index * interval for index in range(math.ceil(duration / interval))]


def time_label(seconds):
    millis = round(seconds * 1000)
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    sec, ms = divmod(rest, 1000)
    return f"{hours:02}-{minutes:02}-{sec:02}.{ms:03}"


def extract_frames(video, interval, folder):
    result = run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video), "-an",
        "-vf", f"fps=fps={1 / interval:.9g}:start_time=0:round=down",
        "-q:v", "2", str(folder / "frame_%04d.jpg"),
    ])
    if result.returncode:
        raise RuntimeError("无法提取静帧。请检查视频是否能正常播放。")
    return sorted(folder.glob("frame_*.jpg"))


def sheet_font(size):
    for name in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/arial.ttf"):
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default()


def make_sheet(frames, output):
    cell_w, cell_h, label_h, gap, margin = 420, 236, 34, 12, 20
    rows = (len(frames) + SHEET_COLUMNS - 1) // SHEET_COLUMNS
    width = margin * 2 + SHEET_COLUMNS * cell_w + (SHEET_COLUMNS - 1) * gap
    height = margin * 2 + rows * (cell_h + label_h) + (rows - 1) * gap
    sheet = Image.new("RGB", (width, height), "#f2f2f2")
    draw = ImageDraw.Draw(sheet)
    font = sheet_font(19)
    for index, (source, start) in enumerate(frames):
        column, row = index % SHEET_COLUMNS, index // SHEET_COLUMNS
        x = margin + column * (cell_w + gap)
        y = margin + row * (cell_h + label_h + gap)
        with Image.open(source) as image:
            image = image.convert("RGB")
            image.thumbnail((cell_w, cell_h), Image.Resampling.LANCZOS)
            sheet.paste(image, (x + (cell_w - image.width) // 2, y + (cell_h - image.height) // 2))
        draw.text((x, y + cell_h + 5), f"{source.stem.split('_')[0]}  {time_label(start).replace('-', ':')}", fill="#222222", font=font)
    sheet.save(output, quality=92, subsampling=0)


def enable_file_drop(root, targets, on_file):
    """让可见的拖放区域及其文字都能接收资源管理器文件。"""
    user = ctypes.WinDLL("user32", use_last_error=True)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    user.SetWindowLongPtrW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
    user.SetWindowLongPtrW.restype = ctypes.c_void_p
    user.CallWindowProcW.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
    user.CallWindowProcW.restype = ctypes.c_ssize_t
    shell.DragAcceptFiles.argtypes = (ctypes.c_void_p, ctypes.c_int)
    shell.DragQueryFileW.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint)
    shell.DragQueryFileW.restype = ctypes.c_uint
    shell.DragFinish.argtypes = (ctypes.c_void_p,)
    wndproc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
    hooks = []

    for target in targets:
        hwnd = target.winfo_id()
        previous = ctypes.c_void_p()

        def handle_drop(window, message, wparam, lparam, old=previous):
            if message == 0x0233:  # WM_DROPFILES
                length = shell.DragQueryFileW(wparam, 0, None, 0)
                buffer = ctypes.create_unicode_buffer(length + 1)
                shell.DragQueryFileW(wparam, 0, buffer, length + 1)
                shell.DragFinish(wparam)
                root.after(0, on_file, Path(buffer.value))
                return 0
            return user.CallWindowProcW(old, window, message, wparam, lparam)

        procedure = wndproc_type(handle_drop)
        previous.value = user.SetWindowLongPtrW(hwnd, -4, ctypes.cast(procedure, ctypes.c_void_p))
        if not previous.value:
            raise OSError("无法启用视频拖入。")
        shell.DragAcceptFiles(hwnd, 1)
        hooks.append((hwnd, previous, procedure))

    def close():
        for hwnd, previous, _ in reversed(hooks):
            shell.DragAcceptFiles(hwnd, 0)
            user.SetWindowLongPtrW(hwnd, -4, previous)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    return hooks


class StoryboardApp:
    def __init__(self, root):
        self.root = root
        self.root.title("快速分镜提取")
        self.root.geometry("1120x800")
        self.root.minsize(820, 560)
        self.root.configure(bg="#0e1720")
        self.events = queue.Queue()
        self.temp = None
        self.frames = []
        self.sheet = None
        self.video = None
        self.photos = []
        self.selected = set()
        self.card_controls = {}
        self.columns = 0

        top = tk.Frame(root, bg="#0e1720", padx=28, pady=22)
        top.pack(fill="x")
        tk.Label(top, text="FRAME  /  分镜提取", bg="#0e1720", fg="#eff7fa",
                 font=("Microsoft YaHei UI", 23, "bold")).pack(anchor="w")
        tk.Label(top, text="拖入视频 · 按时间取帧 · 挑选画面 · 一次保存", bg="#0e1720", fg="#91a7b4",
                 font=("Microsoft YaHei UI", 11)).pack(anchor="w", pady=(5, 18))

        drop_zone = tk.Frame(top, bg="#17313d", highlightbackground="#3c7180", highlightthickness=2, height=102)
        drop_zone.pack(fill="x")
        drop_zone.pack_propagate(False)
        drop_title = tk.Label(drop_zone, text="把视频拖到这里", bg="#17313d", fg="#eafcff",
                              font=("Microsoft YaHei UI", 17, "bold"), cursor="hand2")
        drop_title.pack(pady=(21, 1))
        drop_hint = tk.Label(drop_zone, text="或点击下方“选择视频”", bg="#17313d", fg="#91b8c4",
                             font=("Microsoft YaHei UI", 10), cursor="hand2")
        drop_hint.pack()
        for widget in (drop_zone, drop_title, drop_hint):
            widget.bind("<Button-1>", lambda _: self.pick_video())

        controls = tk.Frame(top, bg="#0e1720")
        controls.pack(fill="x", pady=(16, 0))
        tk.Label(controls, text="截图间隔", bg="#0e1720", fg="#d8e8ed",
                 font=("Microsoft YaHei UI", 11)).pack(side="left")
        self.interval = tk.StringVar(value="0.5")
        tk.Entry(controls, textvariable=self.interval, width=5, justify="center", relief="flat",
                 bg="#233645", fg="white", insertbackground="white", font=("Microsoft YaHei UI", 12)).pack(side="left", padx=10, ipady=5)
        tk.Label(controls, text="秒 / 张", bg="#0e1720", fg="#91a7b4",
                 font=("Microsoft YaHei UI", 11)).pack(side="left", padx=(0, 20))
        self.pick_button = tk.Button(controls, text="选择视频", command=self.pick_video,
                                     bg="#2b4657", fg="white", relief="flat", padx=15, pady=8,
                                     activebackground="#3b6578", activeforeground="white")
        self.pick_button.pack(side="left")
        self.rerun_button = tk.Button(controls, text="按新间隔重新提取", command=self.rerun, state="disabled",
                                      bg="#2b4657", fg="white", relief="flat", padx=15, pady=8,
                                      activebackground="#3b6578", activeforeground="white")
        self.rerun_button.pack(side="left", padx=10)

        selection = tk.Frame(top, bg="#0e1720")
        selection.pack(fill="x", pady=(20, 0))
        self.selection_text = tk.StringVar(value="等待导入视频")
        tk.Label(selection, textvariable=self.selection_text, bg="#0e1720", fg="#d7e8ec",
                 font=("Microsoft YaHei UI", 12, "bold")).pack(side="left", padx=(0, 20))
        tk.Button(selection, text="全选", command=lambda: self.select_all(True), bg="#243746", fg="white",
                  relief="flat", padx=13, pady=7).pack(side="left")
        tk.Button(selection, text="取消全选", command=lambda: self.select_all(False), bg="#243746", fg="white",
                  relief="flat", padx=13, pady=7).pack(side="left", padx=7)
        tk.Button(selection, text="预览组合图", command=self.preview_sheet, bg="#243746", fg="white",
                  relief="flat", padx=13, pady=7).pack(side="left")
        self.save_button = tk.Button(selection, text="保存选中画面 + 组合图", command=self.save, state="disabled",
                                      bg="#284253", fg="#8199a5", disabledforeground="#8199a5",
                                      relief="flat", padx=16, pady=8,
                                      font=("Microsoft YaHei UI", 10, "bold"))
        self.save_button.pack(side="right")
        self.status = tk.StringVar(value="选择视频后即可开始。")
        tk.Label(top, textvariable=self.status, bg="#0e1720", fg="#91a7b4",
                 font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(13, 0))

        outer = tk.Frame(root, bg="#0e1720", padx=20, pady=0)
        outer.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(outer, bg="#0e1720", highlightthickness=0)
        scrollbar = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.cards = tk.Frame(self.canvas, bg="#0e1720")
        self.canvas.create_window((0, 0), window=self.cards, anchor="nw", tags="cards")
        self.cards.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.resize_cards)
        self.canvas.bind_all("<MouseWheel>", lambda event: self.canvas.yview_scroll(-int(event.delta / 120), "units"))
        self.drop_hooks = enable_file_drop(root, (root, drop_zone, drop_title, drop_hint, self.canvas, self.cards), self.start_video)
        self.root.after(100, self.poll)

    def resize_cards(self, event):
        self.canvas.itemconfigure("cards", width=event.width)
        columns = max(1, event.width // (CARD_WIDTH + 28))
        if self.frames and columns != self.columns:
            self.draw_cards()

    def pick_video(self):
        video = filedialog.askopenfilename(title="选择视频", filetypes=[("视频文件", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("所有文件", "*.*")])
        if video:
            self.start_video(Path(video))

    def rerun(self):
        if self.video:
            self.start_video(self.video)

    def start_video(self, video):
        if str(self.pick_button.cget("state")) == "disabled":
            return
        if not video.is_file():
            messagebox.showerror("无法读取", "请拖入一个视频文件。")
            return
        try:
            interval = float(self.interval.get())
            if not 0.1 <= interval <= 60:
                raise ValueError
        except ValueError:
            messagebox.showerror("时间间隔无效", "请输入 0.1 到 60 秒之间的数字。")
            return
        self.video = video
        self.pick_button.configure(state="disabled")
        self.rerun_button.configure(state="disabled")
        self.save_button.configure(state="disabled")
        self.frames = []
        self.selected.clear()
        self.selection_text.set("正在提取…")
        self.photos.clear()
        for child in self.cards.winfo_children():
            child.destroy()
        if self.temp:
            self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory(prefix="storyboard_")
        self.status.set("正在按时间提取静帧……")
        threading.Thread(target=self.process, args=(self.video, Path(self.temp.name), interval), daemon=True).start()

    def process(self, video, folder, interval):
        try:
            duration = video_duration(video)
            if len(frame_times(duration, interval)) > 700:
                raise RuntimeError("当前间隔将产生超过 700 张图，组合图会过大。请增大时间间隔后重试。")
            extracted = extract_frames(video, interval, folder)
            if not extracted:
                raise RuntimeError("没有提取到画面。请检查视频文件。")
            frames = []
            for index, source in enumerate(extracted, 1):
                timestamp = (index - 1) * interval
                name = f"{index:03}_{time_label(timestamp)}.jpg"
                path = folder / name
                source.rename(path)
                frames.append((path, timestamp))
            sheet = folder / "000_分镜组合图.jpg"
            self.events.put(("status", "正在生成分镜组合图……"))
            make_sheet(frames, sheet)
            self.events.put(("ready", frames, sheet))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "status":
                    self.status.set(event[1])
                elif event[0] == "ready":
                    self.frames, self.sheet = event[1], event[2]
                    self.selected.clear()
                    self.pick_button.configure(state="normal")
                    self.rerun_button.configure(state="normal")
                    self.draw_cards()
                    self.update_selection_status()
                elif event[0] == "saved":
                    self.pick_button.configure(state="normal")
                    self.rerun_button.configure(state="normal")
                    self.save_button.configure(state="normal")
                    self.status.set(f"已保存到：{event[1]}")
                    messagebox.showinfo("保存完成", f"选中的静帧和组合图已保存到：\n{event[1]}")
                elif event[0] == "error":
                    self.pick_button.configure(state="normal")
                    if self.frames:
                        self.rerun_button.configure(state="normal")
                        self.save_button.configure(state="normal")
                    self.status.set("处理失败。")
                    messagebox.showerror("处理失败", event[1])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def draw_cards(self):
        for child in self.cards.winfo_children():
            child.destroy()
        self.photos.clear()
        self.card_controls.clear()
        columns = max(1, self.canvas.winfo_width() // (CARD_WIDTH + 28))
        self.columns = columns
        items = [(self.sheet, None)] + self.frames
        for index, (path, start) in enumerate(items):
            is_selected = path in self.selected
            border = "#4ed4bf" if is_selected else "#273e4d"
            card = tk.Frame(self.cards, bg="#1b2b37", padx=10, pady=10,
                            highlightbackground=border, highlightthickness=2)
            card.grid(row=index // columns, column=index % columns, padx=10, pady=10, sticky="n")
            with Image.open(path) as source:
                preview = source.copy()
            if start is None:
                preview = preview.crop((0, 0, preview.width, min(preview.height, preview.width * 2 // 3)))
            preview.thumbnail((CARD_WIDTH, 140), Image.Resampling.LANCZOS)
            image_bg = Image.new("RGB", (CARD_WIDTH, 140), "#10202a")
            image_bg.paste(preview, ((CARD_WIDTH - preview.width) // 2, (140 - preview.height) // 2))
            photo = ImageTk.PhotoImage(image_bg)
            self.photos.append(photo)
            image = tk.Label(card, image=photo, bg="#1b2b37", cursor="hand2")
            image.pack()
            if start is None:
                image.bind("<Button-1>", lambda _: self.preview_sheet())
                tk.Label(card, text="组合图预览  ·  点击查看全部", bg="#1b2b37", fg="#dff4f2",
                         font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(10, 4))
                tk.Label(card, text="保存时自动排在文件夹第一张", bg="#1b2b37", fg="#91a7b4",
                         font=("Microsoft YaHei UI", 9)).pack(anchor="w")
            else:
                image.bind("<Button-1>", lambda _, file=path: self.open_frame(file))
                tk.Label(card, text=f"{index:03}   {time_label(start).replace('-', ':')}", bg="#1b2b37",
                         fg="#e5f3f5", font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(10, 7))
                button = tk.Button(card, relief="flat", padx=7, pady=5, cursor="hand2",
                                   command=lambda file=path: self.toggle_selection(file))
                button.pack(fill="x")
                self.card_controls[path] = (card, button)
                self.update_card(path)

    def update_card(self, path):
        card, button = self.card_controls[path]
        if path in self.selected:
            card.configure(highlightbackground="#4ed4bf")
            button.configure(text="✓ 已选中  ·  点击取消", bg="#2a615e", fg="white",
                             activebackground="#386f6c", activeforeground="white")
        else:
            card.configure(highlightbackground="#273e4d")
            button.configure(text="＋ 选中保存", bg="#284253", fg="#dcebf0",
                             activebackground="#365b70", activeforeground="white")

    def update_selection_status(self):
        self.selection_text.set(f"已提取 {len(self.frames)} 张  /  已选 {len(self.selected)} 张")
        self.status.set("点击卡片下方按钮可选中或取消；点击图片可放大查看。")
        if self.selected:
            self.save_button.configure(state="normal", bg="#4ed4bf", fg="#0e2429")
        else:
            self.save_button.configure(state="disabled", bg="#284253", fg="#8199a5")

    def toggle_selection(self, path):
        if path in self.selected:
            self.selected.discard(path)
        else:
            self.selected.add(path)
        self.update_card(path)
        self.update_selection_status()

    def select_all(self, checked):
        self.selected = {path for path, _ in self.frames} if checked else set()
        for path in self.card_controls:
            self.update_card(path)
        if self.frames:
            self.update_selection_status()

    def selected_frames(self):
        return [(path, time) for path, time in self.frames if path in self.selected]

    def preview_sheet(self):
        if not self.frames:
            messagebox.showinfo("暂无画面", "请先导入视频。")
            return
        frames = self.selected_frames() or self.frames
        make_sheet(frames, self.sheet)
        self.draw_cards()
        self.open_frame(self.sheet, composite=True)

    def open_frame(self, path, composite=False):
        window = tk.Toplevel(self.root)
        window.title(path.name)
        window.geometry("1040x800")
        canvas = tk.Canvas(window, bg="#f2f2f2", highlightthickness=0)
        scrollbar = ttk.Scrollbar(window, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True)
        with Image.open(path) as source:
            preview = source.copy()
        if composite:
            if preview.width > 1000:
                preview = preview.resize((1000, round(preview.height * 1000 / preview.width)), Image.Resampling.LANCZOS)
        else:
            preview.thumbnail((1000, 750), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(preview)
        canvas.image = photo
        canvas.create_image(10, 10, image=photo, anchor="nw")
        canvas.configure(scrollregion=(0, 0, preview.width + 20, preview.height + 20))
        canvas.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))

    def save(self):
        selected = self.selected_frames()
        if not selected:
            messagebox.showinfo("未选中画面", "请先选中至少一张静帧。")
            return
        parent = filedialog.askdirectory(title="选择保存位置")
        if not parent:
            return
        base = Path(parent) / f"{self.video.stem}_分镜"
        destination = base
        count = 2
        while destination.exists():
            destination = Path(f"{base}_{count}")
            count += 1
        self.pick_button.configure(state="disabled")
        self.rerun_button.configure(state="disabled")
        self.save_button.configure(state="disabled")
        self.status.set("正在保存选中的画面与组合图……")
        threading.Thread(target=self.copy_results, args=(destination, selected), daemon=True).start()

    def copy_results(self, destination, selected):
        try:
            destination.mkdir()
            make_sheet(selected, destination / "000_分镜组合图.jpg")
            for path, _ in selected:
                shutil.copy2(path, destination / path.name)
            self.events.put(("saved", destination))
        except Exception as exc:
            self.events.put(("error", f"保存失败：{exc}"))


if __name__ == "__main__":
    root = tk.Tk()
    StoryboardApp(root)
    root.mainloop()
