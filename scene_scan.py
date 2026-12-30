"""Video timestamps and representative frames stay on this computer."""
import subprocess
from collections import deque
import cv2
import numpy as np


def detect(frames):
    previous = older = None
    changes = deque(maxlen=12)
    cuts = [0]
    quality = []
    pending = False
    for i,rgb in enumerate(frames):
        gray = cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        small = cv2.resize(rgb,(32,18),interpolation=cv2.INTER_AREA)
        hist = cv2.calcHist([rgb],[0,1,2],None,[8]*3,[0,256]*3)
        cv2.normalize(hist,hist,1,0,cv2.NORM_L1)
        sharp = cv2.Laplacian(gray,cv2.CV_32F).var()
        usable = ((gray>10)&(gray<246)).mean()
        quality.append(float(np.log1p(sharp)+usable*2))
        if i:
            delta = cv2.absdiff(previous,small).mean()
            distance = cv2.compareHist(last_hist,hist,cv2.HISTCMP_BHATTACHARYYA)
            score = delta+distance*36
            threshold = max(22,min(64,3*np.median(changes)+9)) if changes else 22
            cut = score>threshold and (distance>.37 or delta>28)
            if pending and cv2.absdiff(older,small).mean()<10:
                cuts.pop()
                cut=False
            if cut:
                cuts.append(i)
                changes.clear()
            else:
                changes.append(min(score,25))
            pending=cut
        older,previous,last_hist = previous,small,hist
    if not quality:
        raise ValueError("没有可用的视频画面")
    cuts.append(len(quality))
    for a,b in zip(cuts,cuts[1:]):
        margin=(b-a)//6
        best=max(range(a+margin,b-margin),key=lambda j:quality[j]-abs((j+.5-a)/(b-a)-.5)*2)
        yield a,b,best


def scan(video,folder,duration):
    opts=dict(creationflags=subprocess.CREATE_NO_WINDOW)
    probe=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
        "frame=best_effort_timestamp_time","-of","csv=p=0",str(video)],capture_output=True,**opts)
    times=[float(line.split(b",")[0]) for line in probe.stdout.splitlines() if line[:1] in b"-0123456789" and line]
    if not times:
        raise ValueError("无法读取视频时间码")
    times=[round(t-times[0],6) for t in times]
    times.append(max(duration,times[-1]+.001))
    cmd=["ffmpeg","-v","error","-i",str(video),"-map","0:v:0","-an","-fps_mode","passthrough"]
    with subprocess.Popen(cmd+["-vf","scale=144:80","-pix_fmt","rgb24","-f","rawvideo","pipe:1"],
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,**opts) as proc:
        def images():
            while raw:=proc.stdout.read(144*80*3):
                yield np.frombuffer(raw,np.uint8).reshape(80,144,3)
        shots=list(detect(images()))
    if proc.returncode or shots[-1][1]!=len(times)-1:
        raise ValueError("解码帧与时间码不匹配，请检查视频")
    if len(shots)>690:
        raise ValueError("镜头超过 690 个，请分段导入")
    expression="+".join(f"eq(n\\,{j})" for a,b,j in shots)
    result=subprocess.run(cmd+["-vf","select="+expression,"-q:v","2","-y",str(folder/"frame_%04d.jpg")],
                          capture_output=True,**opts)
    if result.returncode or len(list(folder.glob("frame_*.jpg")))!=len(shots):
        raise ValueError("提取高清代表帧失败")
    return [(times[a],times[b]-times[a]) for a,b,_ in shots]
