import subprocess
import cv2
import numpy as np

cv2.setNumThreads(1)


def appearance(image, detailed):
    thumb = image.convert("RGB")
    thumb.thumbnail((320,320))
    rgb = np.asarray(thumb)
    gray = cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    palette = thumb.quantize(colors=5 if detailed else 3)
    colors = palette.getpalette()
    swatches = []
    for count,i in sorted(palette.getcolors(),reverse=True):
        color = bytes(colors[3*i:3*i+3]).hex()
        swatches.append(f"#{color} {count/gray.size:.0%}")
    out = "代表帧近似色块占比 "+", ".join(swatches)
    if detailed:
        grid = cv2.resize(gray,(3,3),interpolation=cv2.INTER_AREA)
        saturation = cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)[:,:,1].mean()
        out += f"；亮度九宫格从上到下、从左到右(0–255){grid.tolist()}，亮度标准差{gray.std():.0f}，平均饱和度{saturation/255:.0%}"
    return out


def drift(a,b):
    if cv2.absdiff(a,b).mean() < 1:
        return "近静止"
    points = cv2.goodFeaturesToTrack(a,120,.015,6)
    if points is None or len(points)<10:
        return "纹理不足"
    moved,ok,error = cv2.calcOpticalFlowPyrLK(a,b,points,None,winSize=(19,19),maxLevel=3)
    keep = (ok.ravel()==1) & (error.ravel()<20)
    if keep.sum()<10:
        return "跟踪不足"
    src = points[keep].reshape(-1,2)
    matrix,mask = cv2.estimateAffinePartial2D(src,moved[keep].reshape(-1,2),ransacReprojThreshold=2)
    if matrix is None or mask.mean()<.65:
        return "运动不一致"
    h,w = a.shape
    tracked = src[mask.ravel()==1]
    if (np.ptp(tracked,axis=0) < np.array([w,h])*.35).any():
        return "局部变化"
    center = np.array([w/2,h/2])
    dx,dy = (matrix[:,:2]@center+matrix[:,2]-center)/[w,h]
    scale = np.linalg.norm(matrix[:,0])
    return f"水平{dx:+.1%} 垂直{dy:+.1%} 尺度{scale:.3f}倍"


def motion(data,seconds,size,detailed):
    count = min(10,max(4,round(seconds*3))) if detailed else 3
    w,h = [max(8,round(256*x/max(size))) for x in size]
    proc = subprocess.run(["ffmpeg","-v","error","-i","pipe:0","-an","-vf",
        f"fps={count/seconds:.6f}:round=up,scale={w}:{h}", "-frames:v",str(count),
        "-pix_fmt","gray","-f","rawvideo","pipe:1"],input=data,capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode or len(proc.stdout)<2*w*h:
        return "本地运动证据不足"
    frames = np.frombuffer(proc.stdout,np.uint8).reshape(-1,h,w)
    steps = [f"{i*seconds/count:.2f}–{(i+1)*seconds/count:.2f}s {drift(a,b)}"
             for i,(a,b) in enumerate(zip(frames,frames[1:]))]
    if detailed:
        zones=[]
        for f in (frames[0],frames[len(frames)//2],frames[-1]):
            edges=np.abs(cv2.Laplacian(f,cv2.CV_32F))
            cells=cv2.resize(edges,(3,3),interpolation=cv2.INTER_AREA)
            y,x=np.unravel_index(cells.argmax(),cells.shape)
            zones.append("上中下"[y]+"左中右"[x] if cells.max()>5 else "不明")
        steps.append("首中尾纹理清晰区"+"→".join(zones)+"，结合主体运动核对，不能据此断定移焦")
    return "相邻采样点的画面位移，右下为正，非相机轨迹："+"；".join(steps)
