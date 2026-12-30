import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
from functools import lru_cache

FONT = ("Microsoft YaHei UI",-14)
BOLD = (*FONT,"bold")
SMALL = (FONT[0],-12)
TITLE = (FONT[0],-24,"bold")
BLACK,WHITE,RED = "#111110","#fdfdfc","#e54d2e"


@lru_cache(maxsize=150)
def thumb(path,w,h):
    with Image.open(path) as img:
        img.draft("RGB",(w,h))
        img.thumbnail((w,h),Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(img)


def summary(parent,app,frames,complete):
    strip = tk.Canvas(parent,bg=app.surface,height=94,highlightthickness=0)
    strip.pack(fill="x",padx=20,pady=(0,12))
    strip.cover=thumb(frames[0][0],96,66)
    with Image.open(frames[0][0]) as im:
        resolution = f"{im.width} × {im.height}"
    seconds = round(sum(app.length.values()))
    def render(event=None):
        strip.delete("all")
        w=strip.winfo_width()
        x=0
        done=sum(complete(p) for p,t in frames)
        ratio=done/len(frames)
        for i,(label,value) in enumerate([(resolution,app.video.name),("脚本镜头",str(len(frames))),
                          ("视频时长",f"{seconds//60:02}:{seconds%60:02}"),("生成进度",f"{ratio:.0%}")]):
            width=[int(w*.38),int(w*.17),int(w*.18),w-x][i]- (10 if i<3 else 0)
            end=x+width
            bg,fg=(BLACK,WHITE) if i in (0,3) else (app.paper,app.ink)
            strip.create_polygon(x+16,0,end-16,0,end,0,end,16,end,78,end,94,end-16,94,x+16,94,x,94,x,78,x,16,x,0,
                                 fill=bg,outline="",smooth=True)
            left=x+18
            if i==0:
                strip.create_image(x+62,47,image=strip.cover)
                left=x+120
                if len(value)>max(10,(width-148)//14):
                    value=value[:max(5,(width-148)//14-5)]+"…"+value[-4:]
            strip.create_text(left,26,text=label,anchor="w",fill="#b5b3ad" if i in (0,3) else app.muted,font=SMALL)
            strip.create_text(left,59,text=value,anchor="w",fill=fg,font=TITLE if i else BOLD)
            if i==3:
                circle=(end-80,19,end-24,75)
                strip.create_oval(*circle,outline=RED if ratio==1 else "#31312e",width=5)
                if 0<ratio<1:
                    strip.create_arc(*circle,start=90,extent=-360*ratio,outline=RED,style="arc",width=5)
            x=end+10
    strip.bind("<Configure>",render)
    return render


class Sheet(tk.Frame):
    def __init__(self,parent,app,frames,labels,lengths,edit):
        super().__init__(parent,bg=app.surface)
        self.edit=edit
        self.frames=frames
        self.colors=app
        self.labels=labels
        self.lengths=lengths
        self.cells={}
        self.nums=[]
        self.expanded=set()
        self.columnconfigure(1,weight=1)
        self.rowconfigure(1,weight=1)
        def canvas(i,j,width):
            c=tk.Canvas(self,width=width,height=38,bg=app.paper,highlightthickness=0,yscrollincrement=42)
            c.grid(row=i,column=j,sticky="nsew")
            return c
        corner=canvas(0,0,320)
        head=canvas(0,1,1)
        self.fixed=canvas(1,0,320)
        self.view=canvas(1,1,1)
        def scroll_x(*args):
            head.xview(*args)
            self.view.xview(*args)
        vs=ttk.Scrollbar(self,command=self.scroll)
        vs.grid(row=1,column=2,sticky="ns")
        hs=ttk.Scrollbar(self,command=scroll_x,orient="horizontal")
        hs.grid(row=2,column=1,sticky="ew")
        self.view.configure(xscrollcommand=hs.set,yscrollcommand=vs.set)
        corner.create_text(14,19,text="镜号",anchor="w",font=BOLD,fill=app.ink)
        corner.create_text(80,19,text="参考画面",anchor="w",font=BOLD,fill=app.ink)
        widths=[86,214,318,318,158,158]
        headers=["景别","画面描述","画面提示词","视频提示词","字幕","配音"]
        x=0
        for title,width in zip(headers,widths):
            head.create_text(x+10,19,text=title,anchor="w",font=BOLD,fill=app.ink)
            x+=width
        head.configure(scrollregion=(0,0,x,38))
        self.width=x
        self.blocks=[]
        self.pending=None
        for c in [self.fixed,self.view]:
            block=tk.Frame(c,bg=app.surface)
            c.create_window(0,0,anchor="nw",window=block)
            self.blocks.append(block)
        for i,(p,t) in enumerate(frames):
            pair=[]
            for block,width in zip(self.blocks,[320,x]):
                row=tk.Frame(block,width=width,height=154,bg=app.paper)
                row.pack(pady=(1,0))
                pair.append(row)
            def label(row,pos,width,idx=i):
                cell=tk.Label(row,bg=app.paper,fg=app.ink,font=FONT,anchor="w",justify="left",
                              wraplength=width-18,bd=0,cursor="hand2")
                cell.place(x=pos+8,y=0,width=width-16,relheight=1)
                cell.bind("<Button-1>",lambda e:self.edit(idx))
                return cell
            num=label(pair[0],0,74)
            num.configure(text=f"{labels[p]}\n{lengths[p]:.3f}".rstrip("0").rstrip(".")+"s",font=SMALL)
            num.configure(font=BOLD,anchor="center")
            self.nums.append(num)
            pic=label(pair[0],72,246)
            pic.photo=thumb(p,230,134)
            pic.configure(image=pic.photo,anchor="center")
            pic.bind("<Button-1>",lambda e,path=p:app.open_frame(path))
            fields=[]
            pos=0
            for width in widths:
                cell=label(pair[1],pos,width)
                if len(fields) in (2,3):
                    cell.destroy()
                    cell=tk.Text(pair[1],font=FONT,wrap="char",height=1,width=1,bg=app.paper,fg=app.ink,bd=0,
                                 highlightthickness=0,spacing3=3,cursor="hand2",exportselection=False)
                    cell.place(x=pos+8,y=27,width=width-16,relheight=1,height=-32)
                    cell.tag_configure("key",font=BOLD)
                    cell.bind("<Button-1>",lambda e,n=i:self.edit(n))
                    cell.bind("<MouseWheel>",lambda e:self.scroll("scroll",-int(e.delta/120),"units") or "break")
                fields.append(cell)
                if len(fields) in (3,4):
                    def copy_text(e,c=cell):
                        if c.get("1.0","end-1c"):
                            self.clipboard_clear()
                            self.clipboard_append(c.get("1.0","end-1c"))
                            e.widget.configure(text="已复制")
                            e.widget.after(1300,lambda b=e.widget:b.configure(text="复制"))
                    control=tk.Label(pair[1],text="复制",font=SMALL,bg=app.paper,fg=app.muted,cursor="hand2")
                    control.place(x=pos+width-55,y=4)
                    control.bind("<Button-1>",copy_text)
                pos+=width
            self.cells[p]=(pair,fields)
        self.after_idle(self.resize)

    def scroll(self,*args):
        self.fixed.yview(*args)
        self.view.yview(*args)

    def resize(self):
        self.pending=None
        for c in (self.fixed,self.view):
            c.configure(scrollregion=c.bbox("all"))

    def fill(self,p,values):
        pair,fields=self.cells[p]
        height=154
        values=list(values)
        for cell,value in zip(fields,values):
            if isinstance(cell,tk.Text):
                cell.configure(state="normal")
                cell.delete("1.0","end")
                for i,line in enumerate(value.split("\n")):
                    if i:cell.insert("end","\n")
                    k=line.find("】")+1 if line.startswith("【") else 0
                    cell.insert("end",line[:k],"key")
                    cell.insert("end",line[k:])
                cell.configure(state="disabled")
                import unicodedata
                lines=sum(max(1,(sum(2 if unicodedata.east_asian_width(ch) in "FAW" else 1 for ch in line)+34)//35) for line in value.split("\n"))
                height=max(height,44+lines*25)
            else:
                cell.configure(text=value)
                height=max(height,cell.winfo_reqheight()+24)
        if height>325:
            if not hasattr(pair[0],"expand"):
                def change_height():
                    if p in self.expanded:self.expanded.remove(p)
                    else:self.expanded.add(p)
                    self.fill(p,pair[0].values)
                pair[0].expand=tk.Button(pair[0],font=SMALL,bg=self.colors.paper,fg=self.colors.ink,bd=0,command=change_height)
            pair[0].values=list(values)
            pair[0].expand.place(relx=.5,rely=1,y=-28)
            pair[0].expand.configure(text="收起" if p in self.expanded else "展开全文")
            if p not in self.expanded:height=325
        elif hasattr(pair[0],"expand"):
            pair[0].expand.place_forget()
        for row in pair:
            row.configure(height=height)
        if not self.pending:
            self.pending=self.after_idle(self.resize)


class Pill(tk.Canvas):
    def __init__(self,parent,text,command,bg,fg,width=122):
        super().__init__(parent,width=width,height=42,bg=parent["bg"],highlightthickness=0,bd=0)
        self.command=command
        self.disabled=False
        self.label=text
        self.colors=bg,fg
        self.bind("<Button-1>",lambda e:self.invoke())
        self.paint()

    def invoke(self):
        if not self.disabled:
            self.command()

    def paint(self,label=None,disabled=None):
        if disabled is not None:self.disabled=disabled
        if label:self.label=label
        bg,fg=(BLACK,WHITE) if self.disabled else self.colors
        self.delete("all")
        self.configure(cursor="arrow" if self.disabled else "hand2")
        w=int(self["width"])
        self.create_line(21,21,w-21,21,width=42,capstyle="round",fill=bg)
        self.create_text(w//2,21,text=self.label,font=BOLD,fill=fg)


class Choice(Pill):
    def __init__(self,parent,choices,app,change):
        self.index=0
        self.choices=choices
        self.change=change
        super().__init__(parent,choices[0]+"  ▾",self.open_menu,app.paper,app.ink,118 if len(choices)>2 else 96)
    def open_menu(self):
        menu=tk.Menu(self,tearoff=0,font=FONT)
        for i,text in enumerate(self.choices):
            menu.add_command(label=text,command=lambda n=i:self.current(n))
        menu.tk_popup(self.winfo_rootx(),self.winfo_rooty()-menu.winfo_reqheight())
    def current(self,index=None):
        if index is None:return self.index
        self.index=index
        self.paint(self.get()+"  ▾")
        self.change()
    def get(self):
        return self.choices[self.index]
