"""按时间间隔提取视频静帧，并保存一张排在首位的分镜组合图。"""

import json
import hashlib
import os
import script_tools as tools
import local_settings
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


# Radix Sand 1/3/4/5/11/12, Tomato 9/10 and white
PAPER, BG, HOVER, OFF = "#fdfdfc", "#f1f0ef", "#e9e8e6", "#e2e1de"
MUTED, INK, RED, PRESS, WHITE = "#63635e", "#21201c", "#e54d2e", "#dd4425", "#ffffff"
BODY = ("Microsoft YaHei UI", -14)
BOLD = ("Microsoft YaHei UI", -14, "bold")
SMALL = ("Microsoft YaHei UI", -12)
TITLE = ("Microsoft YaHei UI", -24, "bold")
CARD_WIDTH = 220


def button(parent, text, command, bg=WHITE, fg=INK):
    return tk.Button(parent, text=text, command=command, font=BOLD, relief="flat",
                     borderwidth=0, highlightthickness=0, cursor="hand2", padx=16, pady=9,
                     bg=bg, fg=fg, activebackground=PRESS if bg == RED else HOVER,
                     activeforeground=WHITE if bg == RED else INK, disabledforeground=MUTED)


SHEET_COLUMNS = 3


def run(command):
    return subprocess.run(command, creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True, encoding="utf-8", errors="replace")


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
        "-vf", f"fps=fps={1 / interval:.9g}:start_time=0:round=up",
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
    sheet = Image.new("RGB", (width, height), BG)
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
        draw.text((x, y + cell_h + 5), f"{source.stem.split('_')[0]}  {time_label(start).replace('-', ':')}", fill=INK, font=font)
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
        self.root.title("分镜工作台")
        self.dark = False
        self.paper,self.ink,self.surface,self.muted = WHITE,INK,BG,MUTED
        self.home = Path(os.environ["LOCALAPPDATA"]) / "StoryboardExtractor"
        self.home.mkdir(exist_ok=True)
        self.prefs = self.home / "models.json"
        self.config,self.limit,self.remember = local_settings.load(self.prefs,(tools.DEFAULT,tools.MODEL,""))
        self.spent = 0
        self.root.geometry("1080x620")
        self.root.minsize(900, 510)
        root.configure(bg=BG)
        self.events = queue.Queue()
        self.temp = None
        self.frames = []
        self.sheet = None
        self.video = None
        self.photos = []
        self.selected = set()
        self.card_controls = {}
        self.columns = 0

        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=28, pady=(24, 0))
        bar = tk.Frame(top, bg=BG)
        bar.pack(fill="x")
        mark = tk.Canvas(bar, width=34, height=34, bg=BG, highlightthickness=0)
        mark.pack(side="left", padx=(0, 12))
        mark.create_oval(0, 0, 34, 34, fill=RED, outline="")
        mark.create_polygon(14, 9, 14, 25, 26, 17, fill=WHITE)
        tk.Label(bar, text="分镜工作台", font=TITLE, bg=BG, fg=INK).pack(side="left")
        self.mode = button(bar,"深色模式",self.theme)
        self.mode.pack(side="right",padx=(10,0))
        button(bar,"模型设置",self.settings).pack(side="right",padx=(14,0))
        self.rerun_button = button(bar, "重新提取", self.rerun)
        self.rerun_button.configure(state="disabled")
        self.interval_unit = tk.Label(bar, text="秒", font=BODY, bg=BG, fg=MUTED)
        self.interval_unit.pack(side="right", padx=(8, 0))
        self.interval = tk.StringVar(value="0.5")
        field = tk.Entry(bar, textvariable=self.interval, width=6, font=BOLD, fg=INK,
                         bg=WHITE, selectbackground=INK, selectforeground=WHITE,
                         insertbackground=INK, justify="center", relief="flat", bd=0)
        field.pack(side="right", ipady=9)
        tk.Label(bar, text="截图间隔", font=BODY, bg=BG, fg=INK).pack(side="right", padx=10)

        self.features = tk.Frame(top,bg=BG)
        self.features.pack(side="bottom",fill="x",pady=(0,24))
        self.pending = ""
        def choose(target):
            self.pending = target
            self.pick_video()
            self.pending = ""
        self.panels = []
        for i,(title,desc,target) in enumerate([("静帧提取","按时间间隔截图",""),("AI 分镜脚本","画面与视频提示词、字幕、配音","script"),("分镜组合图","预览并保存所选画面","sheet")]):
            self.features.columnconfigure(i,weight=1,uniform="feature")
            panel = tk.Canvas(self.features,bg=BG,width=1,height=146,highlightthickness=0,cursor="hand2")
            panel.grid(row=0,column=i,sticky="nsew",padx=(0 if not i else 8,0 if i==2 else 8))
            self.panels.append((panel,title,desc))
            panel.bind("<Configure>",lambda e,index=i:self.paint_panel(index))
            panel.bind("<Button-1>",lambda e,t=target:choose(t))
        drop_zone = tk.Frame(top, bg=WHITE, cursor="hand2")
        drop_zone.pack(fill="x", pady=(22, 0))
        self.zone = drop_zone
        self.pick_button = button(drop_zone, "选择视频", self.pick_video, RED, WHITE)
        film = self.film = tk.Canvas(drop_zone, width=82, height=58, bg=WHITE, highlightthickness=0)
        film.create_rectangle(5, 5, 77, 53, tags="plate", fill=INK, outline="")
        for x in range(10, 74, 10):
            for y in (9, 45):
                film.create_rectangle(x, y, x+5, y+4, tags="hole", fill=WHITE, outline="")
        film.create_polygon(33, 18, 33, 40, 52, 29, fill=RED)
        film.place(relx=.5, rely=.5, y=-63, anchor="center")
        self.file_title = tk.StringVar(value="将视频拖到这里")
        drop_title = tk.Label(drop_zone, textvariable=self.file_title, font=TITLE, bg=WHITE, fg=INK,
                              cursor="hand2")
        drop_title.place(relx=.5, rely=.5, anchor="center")
        self.pick_button.place(relx=.5, rely=.5, y=65, width=136, anchor="center")
        self.drop_title = drop_title
        for widget in (drop_zone, drop_title, film):
            widget.bind("<Button-1>", lambda _: self.pick_video())

        self.status = tk.StringVar()
        self.notice = tk.Label(top, textvariable=self.status, bg=BG, fg=MUTED, font=BODY)
        selection = self.selection = tk.Frame(top, bg=BG)
        self.selection_text = tk.StringVar()
        tk.Label(selection, textvariable=self.selection_text, bg=BG, fg=INK, font=BOLD).pack(side="left", padx=(0,18))
        self.all_button = button(selection, "全选", lambda: self.select_all(len(self.selected) != len(self.frames)))
        self.all_button.pack(side="left")
        button(selection,"智能脚本",self.smart_editor,INK,WHITE).pack(side="left",padx=10)
        self.legacy_button=button(selection,"定时脚本",self.editor)
        button(selection,"组合图",self.preview_sheet).pack(side="left")
        self.save_button = button(selection, "保存所选与组合图", self.save, RED, WHITE)
        self.save_button.pack(side="right")
        self.save_button.configure(state="disabled", bg=OFF)
        outer = self.outer = tk.Frame(root, bg=BG)
        outer.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        self.canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.cards = tk.Frame(self.canvas, bg=BG)
        self.canvas.create_window((0, 0), window=self.cards, anchor="nw", tags="cards")
        self.cards.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.resize_cards)
        self.canvas.bind_all("<MouseWheel>", lambda event: self.canvas.yview_scroll(-int(event.delta / 120), "units") if event.widget.winfo_toplevel()==root else None)
        outer.pack_forget()
        drop_zone.pack_configure(expand=True, fill="both", pady=(22, 16))
        top.pack_configure(expand=True, fill="both")
        def dropped(path):
            x,y=root.winfo_pointerxy()
            item=root.winfo_containing(x,y)
            if item and item.master in [panel for panel,_,_ in self.panels]:
                item=item.master
            self.pending=dict(zip((panel for panel,_,_ in self.panels),("","script","sheet"))).get(item,"")
            try:self.start_video(path)
            finally:self.pending=""
        self.drop_hooks = enable_file_drop(root, (root, drop_zone, film, drop_title, self.pick_button, self.canvas, self.cards,*(panel for panel,_,_ in self.panels)), dropped)
        self.root.after(100, self.poll)

    def paint_panel(self,index):
        panel,title,desc = self.panels[index]
        w,h = panel.winfo_width(),panel.winfo_height()
        panel.delete("all")
        bg,fg = (self.ink,self.paper) if index==1 else (self.paper,self.ink)
        panel.create_polygon(18,0,w-18,0,w,0,w,18,w,h-18,w,h,w-18,h,18,h,0,h,0,h-18,0,18,0,0,
                             smooth=True,fill=bg,outline="")
        panel.create_oval(19,17,51,49,fill=RED,outline="")
        panel.create_text(35,33,text=f"0{index+1}",font=BOLD,fill=WHITE)
        panel.create_text(w-32,32,text="↗",font=TITLE,fill=fg)
        panel.create_text(20,81,text=title,font=TITLE,fill=fg,anchor="w")
        panel.create_text(20,115,text=desc,font=BODY,fill=fg,anchor="w")

    def theme(self):
        self.dark = not self.dark
        self.mode.configure(text="浅色模式" if self.dark else "深色模式")
        pairs = {BG:"#111110", WHITE:"#212120", INK:"#eeeeec", MUTED:"#b5b3ad",
                 OFF:"#3b3a37", HOVER:"#31312e"}
        if not self.dark:
            pairs = {v:k for k,v in pairs.items()}
        def paint(w):
            if isinstance(w, tk.Toplevel):
                return
            for key in ("background","foreground","insertbackground","activebackground","activeforeground","disabledforeground"):
                if key in w.keys():
                    color = str(w[key])
                    if color in pairs and not ("foreground" in key and w["bg"] in (RED,PRESS)):
                        w.configure(**{key:pairs[color]})
            for child in w.winfo_children():
                paint(child)
        paint(self.root)
        self.paper,self.ink,self.surface,self.muted = (("#212120","#eeeeec","#111110","#b5b3ad")
            if self.dark else (WHITE,INK,BG,MUTED))
        for i in range(len(self.panels)):
            self.paint_panel(i)
        self.film.itemconfigure("plate",fill=self.ink)
        self.film.itemconfigure("hole",fill=self.paper)
        if self.frames:
            self.draw_cards()

    def settings(self, parent=None):
        parent = parent or self.root
        win = tk.Toplevel(parent, bg=self.surface)
        win.title("模型设置")
        win.transient(parent)
        win.grab_set()
        win.resizable(False,False)
        inputs = []
        for name, value in zip(("API 地址","模型名称","API Key","预估预算（元 / 本次运行）"),
                               [*self.config,self.limit]):
            tk.Label(win,text=name,font=BOLD,bg=self.surface,fg=self.ink).pack(anchor="w",padx=24,pady=(14,4))
            field = tk.Entry(win,font=BODY,width=54,relief="flat",bg=self.paper,fg=self.ink,
                             insertbackground=self.ink,show="*" if "Key" in name else "")
            field.insert(0,value)
            field.pack(padx=24,ipady=7)
            inputs.append(field)
        remember = tk.BooleanVar(value=self.remember)
        tk.Checkbutton(win,text="在此电脑加密保存密钥",variable=remember,font=BODY,
                       bg=self.surface,fg=self.ink,selectcolor=self.paper,activebackground=self.surface,
                       activeforeground=self.ink).pack(anchor="w",padx=20,pady=8)
        address_var = win.address_var = tk.StringVar(value=self.config[0])
        inputs[0].configure(textvariable=address_var)
        address_var.trace_add("write",lambda *_:inputs[2].delete(0,"end"))
        def clear():
            cleared = (*self.config[:2],"")
            local_settings.save(self.prefs,cleared,self.limit,False)
            self.config = cleared
            self.remember = False
            remember.set(False)
            inputs[2].delete(0,"end")
        def close():
            win.destroy()
            if parent != self.root:
                parent.grab_set()
        win.protocol("WM_DELETE_WINDOW",close)
        def apply(test=False):
            address,model,key,limit = [e.get().strip() for e in inputs]
            try:
                if not 0 < float(limit) < math.inf or not model or not address:
                    raise ValueError
            except ValueError:
                return messagebox.showwarning("设置","请检查地址、模型名称和预算",parent=win)
            if "?" in address or "@" in address or "#" in address:
                return messagebox.showwarning("设置","请将密钥单独填入 API Key",parent=win)
            if key and (not key.isascii() or not key.isprintable()):
                return messagebox.showwarning("密钥格式错误","请检查密钥中是否有多余字符",parent=win)
            if key and key==self.config[2] and address.rstrip("/")!=self.config[0].rstrip("/"):
                return messagebox.showwarning("地址已更改","请使用新地址对应的密钥",parent=win)
            if test:
                try:
                    tools.request((address,model,key),"请只回复 OK")
                    messagebox.showinfo("测试连接","文字接口连接成功",parent=win)
                except Exception as exc:
                    messagebox.showerror("连接失败",str(exc),parent=win)
                return
            try:
                local_settings.save(self.prefs,(address,model,key),float(limit),remember.get())
            except OSError:
                return messagebox.showerror("保存失败","无法在当前 Windows 账户保存设置",parent=win)
            self.remember = remember.get()
            self.config = (address,model,key)
            self.limit = float(limit)

            close()
        bar = tk.Frame(win,bg=self.surface)
        bar.pack(fill="x",padx=24,pady=20)
        button(bar,"清除密钥",clear,self.paper,self.ink).pack(side="left",padx=(0,8))
        button(bar,"测试连接",lambda:apply(True),self.paper,self.ink).pack(side="left")
        button(bar,"保存设置",apply,RED,WHITE).pack(side="right")

    def save_script(self):
        tmp = self.cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data,ensure_ascii=False),encoding="utf8")
        tmp.replace(self.cache)

    def smart_editor(self):
        if self.smart:return self.editor()
        self.pending="script"
        try:self.start_video(self.video)
        finally:self.pending=""

    def editor(self,merge=True,geometry=None):
        if not self.frames:
            return self.pick_video()
        if self.pick_button["state"] == "disabled":
            return
        samples = self.selected_frames() or self.frames
        groups,dark = tools.group_frames(samples,self.tiles,self.length,self.data)
        if self.smart:
            dark={p for p in dark if self.tiles[p].convert("L").getextrema()[1]<9}
        if self.smart or not merge:
            groups = [[item] for item in samples]
        frames = [g[0] for g in groups]
        lengths = {}
        keys = {}
        labels = {}
        for g in groups:
            p,_ = g[0]
            last = g[-1][0]
            lengths[p] = sum(self.length[x] for x,_ in g)
            labels[p] = p.name[:3] if p==last else p.name[:3]+"–"+last.name[:3]
            keys[p] = p.name if p==last else p.name+"_"+last.name
        def hidden(item):
            name=keys[item[0]]
            parts=name.split(".jpg_")
            for key in self.removed:
                ends=key.split(".jpg_")
                if int(ends[0][:3])<=int(parts[-1][:3]) and int(ends[-1][:3])>=int(parts[0][:3]):
                    return True
            return False
        remaining=[item for item in frames if not hidden(item)]
        if not remaining:
            if messagebox.askyesno("没有可见分镜","当前范围的分镜都已删除，恢复全部分镜？"):
                self.history.append(self.removed)
                self.removed=set()
                self.deleted_file.write_text("[]","utf8")
                self.editor(merge)
            return
        frames=remaining
        labels={p:f"{i:03}" for i,(p,t) in enumerate(frames,1)}
        win = tk.Toplevel(self.root,bg=self.surface)
        win.title("分镜脚本")
        win.geometry(geometry or f"{min(1360,win.winfo_screenwidth()-50)}x{min(800,win.winfo_screenheight()-90)}")
        win.minsize(980,640)
        win.transient(self.root)
        win.grab_set()
        top = tk.Frame(win,bg=self.surface)
        top.pack(fill="x",padx=20,pady=14)
        tk.Label(top,text="分镜脚本",font=TITLE,bg=self.surface,fg=self.ink).pack(side="left")
        def btn(parent,title,cmd,primary=False):
            return button(parent,title,cmd,RED if primary else self.paper,WHITE if primary else self.ink)
        import shot_views
        render=shot_views.summary(win,self,frames,lambda p:all(self.data.get(keys[p],{}).get(k,"").strip() for k in tools.FIELDS[2:4]))
        body = tk.Frame(win,bg=self.surface)
        body.pack(fill="both",expand=True,padx=20)
        left = tk.Frame(body,bg=self.paper,padx=12,pady=12)
        left.pack(side="left",fill="y",padx=(0,16))
        preview = tk.Label(left,bg="#111110",bd=0,cursor="hand2")
        preview.pack()
        title = tk.Label(left,font=BOLD,bg=self.paper,fg=self.ink)
        title.pack(pady=8)
        listing = tk.Listbox(left,font=BODY,bg=self.paper,fg=self.ink,selectbackground=RED,
            selectforeground=WHITE,relief="flat",bd=0,highlightthickness=0,exportselection=False)
        listing.pack(fill="both",expand=True)
        def refresh():
            selected = listing.curselection()
            listing.delete(0,"end")
            for path,t in frames:
                data = self.data.get(keys[path],{})
                flag = "已填" if all(data.get(k,"").strip() for k in tools.FIELDS[2:4]) else ("暗帧" if path in dark else "待补")
                listing.insert("end",f" {labels[path]:<7}  {time_label(t)[3:].replace('-',':')}   {lengths[path]:.2f}s   {flag}")
            if selected:
                listing.selection_set(selected[0])
                listing.see(selected[0])
        refresh()
        form = tk.Frame(body,bg=self.surface)
        form.pack(fill="both",expand=True)
        fields = {}
        for i,k in enumerate(tools.FIELDS):
            col = 1 if i in (1,3,5) else 0
            row = i//2*2
            form.columnconfigure(col,weight=1,uniform="cols")
            form.rowconfigure(row+1,weight=(1,3,1)[i//2])
            header = tk.Frame(form,bg=self.surface)
            header.grid(row=row,column=col,sticky="ew",padx=6)
            tk.Label(header,text=k,font=BOLD,fg=self.ink,bg=self.surface).pack(side="left")
            field = tk.Text(form,font=BODY,wrap="char",height=2,width=10,padx=10,pady=8,undo=True,
                            bg=self.paper,fg=self.ink,insertbackground=self.ink,relief="flat",bd=0)
            field.grid(row=row+1,column=col,sticky="nsew",padx=6,pady=(5,10))
            fields[k] = field
            if "提示词" in k:
                def copy(f=field):
                    win.clipboard_clear()
                    win.clipboard_append(f.get("1.0","end-1c"))
                btn(header,"复制",copy).pack(side="right")
        footer = tk.Frame(win,bg=self.surface,pady=2)
        footer.pack(fill="x",padx=20,pady=14)
        options = []
        for choices in (("视频含声音","仅图片","图视频分开"),("中文","英文"),("极速","精细复刻")):
            box=shot_views.Choice(footer,choices,self,lambda:estimate())
            box.index=self.choices[len(options)]
            box.paint(box.get()+"  ▾")
            box.pack(side="left",padx=(0,8))
            options.append(box)
        status = tk.StringVar()
        def estimate(event=None):
            pending=[p for p,t in frames if p not in dark and missing(p)]
            cost=sum(.003 if options[0].current()==1 else .005+.002*lengths[p] for p in pending)
            status.set(f"待生成 {len(pending)} 组   预估 ¥{cost*(1+options[2].current())*(2 if options[0].current()==2 else 1):.3f}" if merge else "全部静帧")
        tk.Label(footer,textvariable=status,font=SMALL,bg=self.surface,fg=self.ink).pack(side="left")
        current = [None]
        running = [False]
        def persist():
            if current[0] and body.winfo_manager():
                self.data[keys[current[0]]] = {k:w.get("1.0","end-1c") for k,w in fields.items()}
                self.save_script()
        def show(event=None):
            if not listing.curselection():
                return
            if event:
                persist()
                refresh()
            path,t = frames[listing.curselection()[0]]
            current[0] = path
            with Image.open(path) as im:
                im.thumbnail((270,156))
                preview.image = ImageTk.PhotoImage(im)
            preview.configure(image=preview.image,width=270,height=156)
            preview.bind("<Button-1>",lambda _:self.open_frame(path))
            title.configure(text=f"镜号 {labels[path]}       参考画面       {lengths[path]:.2f} 秒")
            for k,w in fields.items():
                w.delete("1.0","end")
                w.insert("1.0",self.data.get(keys[path],{}).get(k,""))
                w.edit_reset()
        listing.bind("<<ListboxSelect>>",show)
        listing.selection_set(0)
        show()
        def close():
            if not running[0]:
                persist()
                win.destroy()
        win.protocol("WM_DELETE_WINDOW",close)
        def switch():
            close()
            self.editor(not merge)
        def missing(p):
            return any(not self.data.get(keys[p],{}).get(k,"").strip() for k in tools.FIELDS[2:4])
        def edit_row(index):
            if running[0]:
                return
            listing.selection_clear(0,"end")
            listing.selection_set(index)
            listing.see(index)
            show()
            display(body)
        table=shot_views.Sheet(win,self,frames,labels,lengths,edit_row)
        chosen=set()
        anchor=[0]
        manage=tk.Frame(win,bg=self.surface)
        manage.pack(before=body,fill="x",padx=20,pady=(0,6))
        def select(i,event):
            if running[0]:return
            if event.state & 1:
                chosen.update(range(min(anchor[0],i),max(anchor[0],i)+1))
            else:
                anchor[0]=i
                chosen.symmetric_difference_update([i])
            for n,cell in enumerate(table.nums):
                cell.configure(fg=RED if n in chosen else self.ink,
                               text=("☑ " if n in chosen else "☐ ")+labels[frames[n][0]]+"\n"+f"{lengths[frames[n][0]]:.2f}s")
            remove.configure(text=f"删除所选 ({len(chosen)})")
        def modify(kind,index=None):
            if running[0]:return
            if kind=="undo":
                if not self.history:return
                deleted=self.history.pop()
            else:
                deleted=set(self.removed)
                if kind=="restore":
                    deleted.clear()
                else:
                    indices={index} if index is not None else chosen
                    if not indices and body.winfo_manager():indices={listing.curselection()[0]}
                    if not indices:return
                    if len(indices)>=len(frames):
                        return messagebox.showinfo("删除分镜","请至少保留一个镜头",parent=win)
                    deleted.update(keys[frames[n][0]] for n in indices)
                if deleted==self.removed:return
                self.history.append(self.removed)
            self.removed=deleted
            self.deleted_file.write_text(json.dumps(sorted(deleted)),encoding="utf8")
            self.choices=[c.current() for c in options]
            geometry=win.geometry()
            close()
            self.editor(merge,geometry)
        remove=btn(manage,"删除所选",lambda:modify("delete"))
        remove.pack(side="left")
        btn(manage,"撤销",lambda:modify("undo")).pack(side="left",padx=6)
        btn(manage,"恢复全部",lambda:modify("restore")).pack(side="left")
        for child in manage.winfo_children():child.configure(pady=3,padx=10)
        tk.Label(manage,text="智能切镜" if self.smart else "定时分镜",bg=self.surface,fg=self.muted,font=SMALL).pack(side="right")
        for n,cell in enumerate(table.nums):
            cell.configure(text="☐ "+labels[frames[n][0]]+"\n"+f"{lengths[frames[n][0]]:.2f}s")
            cell.bind("<Button-1>",lambda e,i=n:select(i,e))
            trash=tk.Label(cell.master,text="删除",font=SMALL,bg=self.paper,fg=RED,cursor="hand2")
            trash.bind("<Button-1>",lambda e,i=n:modify("delete",i))
            def hover(e,button=trash):
                button.place(x=20,y=12)
                button.lift()
            cell.bind("<Enter>",hover,add="+")
            def hide(e,button=trash,area=cell):
                if e.widget.winfo_containing(e.x_root,e.y_root) not in (button,area):
                    button.place_forget()
            trash.bind("<Leave>",hide)
            cell.bind("<Leave>",hide)
            for child in cell.master.winfo_children():
                if child!=trash:
                    child.bind("<Control-Button-1>",lambda e,i=n:select(i,e))
                    child.bind("<Shift-Button-1>",lambda e,i=n:select(i,e))
            for child in table.cells[frames[n][0]][1]:
                child.bind("<Control-Button-1>",lambda e,i=n:select(i,e))
                child.bind("<Shift-Button-1>",lambda e,i=n:select(i,e))
            cell.bind("<Enter>",lambda e:e.widget.configure(fg=RED),add="+")
            cell.bind("<Leave>",lambda e,i=n:e.widget.configure(fg=RED if i in chosen else self.ink),add="+")
        win.bind("<Delete>",lambda e:modify("delete") if not isinstance(e.widget,(tk.Text,tk.Entry)) else None)
        win.bind("<Control-z>",lambda e:modify("undo") if not isinstance(e.widget,(tk.Text,tk.Entry)) else None)

        gallery=tk.Canvas(win,bg=self.surface,highlightthickness=0)
        def draw_gallery(event=None):
            gallery.delete("all")
            gallery.images=[]
            width=gallery.winfo_width()
            cols=max(1,width//246)
            step=width//cols
            for i,(p,t) in enumerate(frames):
                x,y=i%cols*step,i//cols*182
                tag=f"shot{i}"
                gallery.create_rectangle(x,y,x+step-10,y+172,fill=self.paper,outline="",tags=tag)
                image=shot_views.thumb(p,222,122)
                gallery.images.append(image)
                gallery.create_image(x+step//2-5,y+70,image=image,tags=tag)
                gallery.create_text(x+14,y+150,text=labels[p],font=BOLD,fill=self.ink,anchor="w",tags=tag)
                gallery.create_text(x+step-24,y+150,text=f"{lengths[p]:.2f} s",font=SMALL,fill=self.muted,anchor="e",tags=tag)
                gallery.tag_bind(tag,"<Button-1>",lambda e,n=i:edit_row(n))
            gallery.configure(scrollregion=gallery.bbox("all"))
        gallery.bind("<Configure>",draw_gallery)
        def update_row(p):
            data=self.data.get(keys[p],{})
            table.fill(p,[data.get(k,"") for k in fields])
            render()
        def display(panel):
            if running[0]:
                return
            if body.winfo_manager():
                persist()
                update_row(current[0])
            for item,control in tabs.items():
                item.pack_forget()
                control.configure(bg=self.ink if panel==item else self.paper,
                                  fg=self.paper if panel==item else self.ink)
            panel.pack(before=footer,fill="both",expand=True,padx=20)
            current_button.pack_forget()
            if panel==body:
                current_button.pack(side="right",padx=8)
            if panel==table:
                table.after_idle(table.resize)
        def wheel(e):
            if gallery.winfo_manager():
                gallery.yview_scroll(-int(e.delta/120),"units")
            elif table.winfo_manager():
                table.scroll("scroll",-int(e.delta/120),"units")
        win.bind("<MouseWheel>",wheel)
        tabs={}
        for panel,name in [(table,"脚本表格"),(gallery,"分镜画廊"),(body,"逐镜编辑")]:
            tab=btn(top,name,lambda pane=panel:display(pane))
            tab.configure(padx=10)
            tab.pack(side="left",padx=(12 if panel==table else 2,0))
            tabs[panel]=tab


        def export(fmt):
            persist()
            pending = sum(missing(p) and p not in dark for p,_ in frames)
            if pending and not messagebox.askokcancel("导出脚本",f"还有 {pending} 组缺少提示词，仍要导出吗？",parent=win):
                return
            file = filedialog.asksaveasfilename(parent=win,defaultextension="."+fmt,
                initialfile=self.video.stem+"_脚本."+fmt,filetypes=[(fmt,"*."+fmt)])
            if not file:
                return
            rows = [(labels[p],p,lengths[p],self.data.get(keys[p],dict.fromkeys(fields,""))) for p,_ in frames]
            try:
                (tools.excel if fmt=="xlsx" else tools.pdf)(file,rows)
                status.set("已导出")
            except Exception as exc:
                messagebox.showerror("导出失败",str(exc),parent=win)
        def analyze(single):
            if running[0]:
                return
            if body.winfo_manager(): persist()
            jobs = [frames[listing.curselection()[0]]] if single else [
                item for item in frames if item[0] not in dark and missing(item[0])]
            if not jobs:
                generate.paint("已完成")
                return status.set("无需补全")
            separate=options[0].current()==2
            images = options[0].current()==1
            language = options[1].get()
            detailed = options[2].current()==1
            targets = {}
            cache_files = {}
            reused = 0
            unique = []
            for p,t in jobs:
                # Only identical image inputs and durations can share generated text.
                identity = (hashlib.sha256(p.read_bytes()).digest(),round(lengths[p],3)) if images else p
                if images:
                    signature = (identity[0].hex(),identity[1],self.config[:2],language,detailed,"six-v4")
                    digest = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
                    cache_files[p] = self.home / ("image_"+digest+".json")
                    if not single and cache_files[p].exists():
                        row = json.loads(cache_files[p].read_text("utf8"))
                        row.update({k:v for k,v in self.data.get(keys[p],{}).items() if v.strip()})
                        self.data[keys[p]] = row
                        reused += 1
                        update_row(p)
                        continue
                if identity not in targets:
                    targets[identity] = []
                    unique.append((p,t))
                targets[identity].append(p)
            copies = {paths[0]:paths for paths in targets.values()}
            jobs = unique
            if reused:
                self.save_script()
                refresh()
                show()
                status.set(f"本地复用 {reused} 组")
                if not jobs:
                    return
            if not self.config[2] and "aliyuncs.com" in self.config[0]:
                return self.settings(win)
            cost = sum((.003 if images else .005+.002*lengths[p])*(2 if detailed else 1) for p,_ in jobs)
            if separate:cost*=2
            if self.spent+cost > self.limit:
                return messagebox.showwarning("超过预估预算",f"本次预计 ¥{cost:.3f}，剩余预算 ¥{max(0,self.limit-self.spent):.3f}。请在模型设置调整预算或减少镜头。",parent=win)
            note = "将覆盖当前镜头的文字。解读单图时保留原配音。" if single else "补全空缺，保留已有文字，跳过暗帧。"
            if separate:note+=" 分开模式每镜单独请求图片和视频。"
            if not messagebox.askokcancel("确认分析",f"{self.config[1]}\n{self.config[0]}\n{len(samples)} 帧，{len(frames)} 组，本次预计请求 {len(jobs)*(2 if separate else 1)} 次（{options[0].get()}）\n{note}\n按千问参考估算 ¥{cost:.3f}，实际费用以服务商为准。",parent=win):
                return
            if not single and not table.winfo_manager():
                display(table)
            for tab in tabs.values(): tab.configure(state="disabled",disabledforeground=tab["fg"])
            for box in options:
                box.paint(disabled=True)
            running[0] = True
            failures = []
            tokens = []
            q = queue.Queue()
            for w in [listing,*fields.values(),*actions]:
                w.configure(state="disabled")
            jobs_queue = queue.Queue()
            for job in jobs:
                jobs_queue.put(job)
            stop = threading.Event()
            workers = min(2,len(jobs))
            finished = 0
            errors = []
            stopped=[False]
            def cancel():
                stopped[0]=True
                stop.set()
                halt.paint("停止中",True)
            halt.command=cancel
            halt.paint("■ 停止",False)
            halt.pack(side="right",before=generate,padx=(8,0))
            generate.paint("生成中",True)
            current_button.paint(disabled=True)
            def worker():
                try:
                    while not stop.is_set():
                        try:
                            p,t=jobs_queue.get_nowait()
                        except queue.Empty:
                            break
                        tools.usage.total=None
                        tools.usage.sent=0
                        problem=None
                        result=None
                        try:
                            result=tools.analyze(self.config,self.video,p,t,lengths[p],images,language,detailed,stop,separate)
                        except tools.Abort:
                            break
                        except (tools.Fatal,ValueError) as exc:
                            problem=str(exc) if isinstance(exc,(tools.Fatal,tools.Incomplete)) else "请检查接口地址、素材或模型返回格式"
                            if not isinstance(exc,tools.Incomplete):stop.set()
                        except (OSError,TimeoutError):
                            problem="网络中断或超时，可能已计费"
                        except Exception:
                            problem="响应不完整，请检查模型和输入格式"
                        q.put((p,result,tools.usage.total,problem))
                finally:
                    q.put((None,None,None,None))

            def check(n):
                nonlocal finished
                status.set("等待已发请求结束" if stopped[0] else f"生成中 {n}/{len(jobs)}")
                if q.empty():
                    win.after(100,check,n)
                    return
                p,result,reported,problem = q.get()
                if p:tokens.append(reported)
                if problem:errors.append(problem)
                if p:
                    self.spent += (2 if separate else 1)*(.003 if images else .005+.002*lengths[p])*(2 if detailed else 1)
                    if result is None:
                        failures.append(labels[p])
                        win.after(1,check,n+1)
                        return
                    if images:
                        tmp = cache_files[p].with_suffix(".tmp")
                        tmp.write_text(json.dumps(result,ensure_ascii=False),"utf8")
                        tmp.replace(cache_files[p])
                    for dest in copies[p]:
                        row = result.copy()
                        old = self.data.get(keys[dest],{})
                        if images:
                            row["配音"] = old.get("配音","")
                        if not single:
                            row.update({k:v for k,v in old.items() if v.strip()})
                        self.data[keys[dest]] = row
                        update_row(dest)
                    self.save_script()
                    win.after(1,check,n+1)
                    return
                finished += 1
                if finished < workers:
                    win.after(1,check,n)
                    return
                result = errors[0] if errors else None
                running[0] = False
                halt.pack_forget()
                current_button.paint(disabled=False)
                generate.paint("继续生成" if stopped[0] else "重试失败镜头" if failures else "已完成" if not single and merge else "一键生成全部",False)
                for tab in tabs.values(): tab.configure(state="normal")
                for box in options:
                    box.paint(disabled=False)
                for w in [listing,*fields.values(),*actions]:
                    w.configure(state="normal")
                refresh()
                show()
                known = [x for x in tokens if x is not None]
                count = f"{sum(known)} Token" if known else "用量未返回"
                if known and len(known)!=len(tokens):
                    count += "（部分）"
                status.set(f"完成 {n-len(failures)} 次  {count}" if not result else "分析中断，已保存完成的镜头")
                if stopped[0]:status.set(f"已停止，已完成 {n-len(failures)} 组")
                if result:
                    status.set(f"待处理 {len(jobs)-n+len(failures)} 组，结果已保存")
                    messagebox.showwarning("生成未完成",result+"。已保留完成的镜头，重试可能重复计费。",parent=win)
            for _ in range(workers):
                threading.Thread(target=worker,daemon=True).start()
            check(0)
        menu=tk.Menu(win,tearoff=False,font=BODY,bg=self.paper,fg=self.ink)
        menu.add_command(label="导出 Excel",command=lambda:export("xlsx"))
        menu.add_command(label="导出 PDF",command=lambda:export("pdf"))
        def choose_export():
            menu.tk_popup(download.winfo_rootx(),download.winfo_rooty()+download.winfo_height())
        download=btn(top,"导出  ▾",choose_export)
        actions=[download,btn(top,"模型设置",lambda:self.settings(win)),*manage.winfo_children()[:3]]
        if not self.smart:
            actions.insert(2,btn(top,"显示全部帧" if merge else "合并相似帧",switch))
        halt=shot_views.Pill(footer,"■ 停止",None,RED,WHITE,88)
        generate=shot_views.Pill(footer,"一键生成全部" if merge else "返回去重脚本",lambda:analyze(False) if merge else switch(),RED,WHITE,142)
        current_button=shot_views.Pill(footer,"生成当前镜头",lambda:analyze(True),self.ink,self.paper)
        generate.pack(side="right")
        for w in actions:
            if w.master==manage:continue
            w.configure(padx=10)
            w.pack(side="right",padx=4)
        for p,t in frames:
            if keys[p] in self.data:
                update_row(p)
        display(table)
        estimate()

    def resize_cards(self, event):
        self.canvas.itemconfigure("cards", width=event.width)
        columns = max(1, event.width // (CARD_WIDTH + 32))
        if self.frames and columns != self.columns:
            self.draw_cards()

    def pick_video(self):
        if self.pick_button["state"] == "disabled": return
        video = filedialog.askopenfilename(title="选择视频", filetypes=[("视频文件", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("所有文件", "*.*")])
        if video:
            self.start_video(Path(video))

    def rerun(self):
        if self.video:
            self.start_video(self.video)

    def start_video(self, video):
        if self.root.grab_current() or str(self.pick_button.cget("state")) == "disabled":
            return
        if not video.is_file():
            messagebox.showerror("无法读取", "请拖入一个视频文件。")
            return
        try:
            interval = 1 if self.pending=="script" else float(self.interval.get())
            if not 0.1 <= interval <= 60:
                raise ValueError
        except ValueError:
            messagebox.showerror("时间间隔无效", "请输入 0.1 到 60 秒之间的数字。")
            return
        self.target = self.pending
        self.smart=self.target=="script"
        self.choices=[0,0,0]
        if self.smart:interval=None
        self.features.pack_forget()
        self.cache = self.home / (hashlib.sha256(f"{video.resolve()}|{video.stat().st_mtime_ns}|{interval}".encode()).hexdigest()+".json")
        self.data = json.loads(self.cache.read_text("utf8")) if self.cache.exists() else {}
        if self.video is None:
            if self.root.state() == "normal" and self.root.winfo_height() <= 620:
                self.root.geometry(f"{self.root.winfo_width()}x{min(720, self.root.winfo_screenheight()-100)}")
            self.film.place_forget()
            self.pick_button.place_forget()
            self.drop_title.place_forget()
            self.pick_button.configure(text="更换视频")
            self.pick_button.pack(side="right", padx=12)
            self.drop_title.pack(side="left", padx=16, fill="x", expand=True, pady=20)
            self.rerun_button.pack(side="right", before=self.interval_unit)
            self.interval_unit.pack_configure(padx=(8, 18))
        self.history=[]
        self.deleted_file=self.cache.with_suffix(".removed")
        self.removed=set(json.loads(self.deleted_file.read_text("utf8"))) if self.deleted_file.exists() else set()
        self.video = video
        self.file_title.set(video.name)
        self.zone.master.pack_configure(expand=False, fill="x")
        self.zone.pack_configure(expand=False, fill="x", pady=(22, 0))
        self.outer.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        self.drop_title.configure(font=BOLD, anchor="w")
        self.selection.pack_forget()
        self.notice.pack(anchor="w", pady=16)
        self.card_controls.clear()
        self.canvas.yview_moveto(0)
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
        self.status.set("正在识别镜头并筛选代表帧…" if self.smart else "正在按时间提取静帧…")
        threading.Thread(target=self.process, args=(self.video, Path(self.temp.name), interval), daemon=True).start()

    def process(self, video, folder, interval):
        try:
            duration = video_duration(video)
            if interval is None:
                from scene_scan import scan
                shots=scan(video,folder,duration)
                extracted=sorted(folder.glob("frame_*.jpg"))
            else:
                if duration/interval>690:raise RuntimeError("静帧过多，请增大截图间隔")
                extracted=extract_frames(video,interval,folder)
                shots=[(i*interval,min(interval,duration-i*interval)) for i in range(len(extracted))]
            if not extracted:
                raise RuntimeError("没有提取到画面。请检查视频文件。")
            frames = []
            for index, source in enumerate(extracted, 1):
                timestamp = shots[index-1][0]
                name = f"{index:03}_{time_label(timestamp)}.jpg"
                path = folder / name
                source.rename(path)
                frames.append((path, timestamp))
            sheet = folder / "000_分镜组合图.jpg"
            self.events.put(("status", "正在生成分镜组合图……"))
            make_sheet(frames, sheet)
            self.events.put(("ready", frames, sheet,duration,shots))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "status":
                    self.status.set(event[1])
                elif event[0] == "ready":
                    self.notice.pack_forget()
                    self.legacy_button.pack_forget()
                    if not self.smart:self.legacy_button.pack(side="left",padx=(0,8))
                    self.selection.pack(fill="x", pady=(18, 10))
                    self.frames, self.sheet = event[1], event[2]
                    self.length = {p:shot[1] for (p,t),shot in zip(self.frames,event[4])}
                    self.selected.clear()
                    self.pick_button.configure(state="normal")
                    self.rerun_button.configure(state="normal")
                    self.draw_cards()
                    self.update_selection_status()
                    if self.target == "script":
                        self.editor()
                    elif self.target == "sheet":
                        self.preview_sheet()
                elif event[0] == "saved":
                    self.pick_button.configure(state="normal")
                    self.rerun_button.configure(state="normal")
                    self.save_button.configure(text="保存所选与组合图")
                    self.update_selection_status()
                    self.status.set(f"已保存到：{event[1]}")
                    messagebox.showinfo("保存完成", f"选中的静帧和组合图已保存到：\n{event[1]}")
                elif event[0] == "error":
                    self.pick_button.configure(state="normal")
                    if self.frames:
                        self.rerun_button.configure(state="normal")
                        self.save_button.configure(text="保存所选与组合图")
                        self.update_selection_status()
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
        columns = max(1, self.canvas.winfo_width() // (CARD_WIDTH + 32))
        self.columns = columns
        self.tiles = {}
        for col in range(max(columns, self.cards.grid_size()[0])):
            self.cards.columnconfigure(col, weight=int(col < columns))
        for index, (path, start) in enumerate([(self.sheet, None)] + self.frames):
            card = tk.Frame(self.cards, bg=self.paper, padx=8, pady=8)
            card.grid(row=index // columns, column=index % columns, padx=8, pady=8, sticky="nsew")
            with Image.open(path) as source:
                if start is None:
                    source = source.crop((0, 0, source.width, min(source.height, 592)))
                source.thumbnail((CARD_WIDTH, 126), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(source)
                if start is not None:
                    source.thumbnail((72, 40))
                    self.tiles[path] = source.copy()
            self.photos.append(photo)
            image = tk.Label(card, image=photo, bg=INK, bd=0, width=CARD_WIDTH,
                             height=126, cursor="hand2", highlightthickness=0)
            image.pack(fill="x")
            if start is None:
                self.sheet_image = image
                image.bind("<Button-1>", lambda _: self.preview_sheet())
                button(card, "预览组合图", self.preview_sheet,self.paper,self.ink).pack(fill="x", pady=(6, 0))
                continue
            image.bind("<Button-1>", lambda _, file=path: self.open_frame(file))
            action = button(card, "", lambda file=path: self.toggle_selection(file))
            action.configure(font=BODY, padx=4)
            action.pack(fill="x", pady=(6, 0))
            self.card_controls[path] = (card, action, f"{index:03}    {time_label(start).replace('-', ':')}")
            self.update_card(path)
        self.update_selection_status()

    def update_card(self, path):
        card, action, label = self.card_controls[path]
        active = path in self.selected
        card.configure(bg=self.ink if active else self.paper)
        action.configure(text=("☑   " if active else "☐   ") + label,
                         bg=RED if active else self.surface, fg=WHITE if active else self.ink,
                         activebackground=PRESS if active else HOVER,
                         activeforeground=WHITE if active else INK)

    def update_selection_status(self):
        count = len(self.selected)
        self.selection_text.set(f"已选 {count} / {len(self.frames)} 张")
        preview = Image.new("RGB", (CARD_WIDTH, 126), self.paper)
        for i, (path, _) in enumerate((self.selected_frames() or self.frames)[:9]):
            thumb = self.tiles[path]
            preview.paste(thumb, (i % 3 * 74 + (72-thumb.width)//2, i // 3 * 42 + (40-thumb.height)//2))
        self.photos[0] = ImageTk.PhotoImage(preview)
        self.sheet_image.configure(image=self.photos[0])
        self.all_button.configure(text="取消全选" if count == len(self.frames) else "全选")
        if self.pick_button["state"] != "disabled":
            self.save_button.configure(state="normal" if count else "disabled", bg=RED if count else OFF)

    def toggle_selection(self, path):
        if self.pick_button["state"] == "disabled": return
        if path in self.selected:
            self.selected.discard(path)
        else:
            self.selected.add(path)
        self.update_card(path)
        self.update_selection_status()

    def select_all(self, checked):
        if self.pick_button["state"] == "disabled": return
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
        self.open_frame(self.sheet, composite=True)

    def open_frame(self, path, composite=False):
        window = tk.Toplevel(self.root)
        window.title(path.name)
        window.geometry("1040x800")
        canvas = tk.Canvas(window, bg=BG, highlightthickness=0)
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
        self.save_button.configure(text="保存中", bg=OFF)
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
