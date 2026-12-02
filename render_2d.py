import json, math, os, subprocess, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

meta_path, out_dir, mode = sys.argv[sys.argv.index("--")+1:][:3]
out = Path(out_dir); out.mkdir(exist_ok=True)
data = json.loads(Path(meta_path).read_text(encoding="utf-8"))
long_mode = mode == "long"
W,H = (1920,1080) if long_mode else (1080,1920)
labels = data.get("scenes",[]) if long_mode else data.get("visual_scenes", data.get("screens",[]))
count = 8 if long_mode else 5
labels = (labels + ["একটি আশ্চর্য আবিষ্কার"]*count)[:count]

def gradient(seed):
    palettes=[((8,18,48),(35,75,120)),((35,12,48),(105,40,75)),((5,38,48),(20,100,105)),((45,20,8),(125,65,25)),((12,25,55),(55,75,125)),((8,35,30),(30,95,65))]
    a,b=palettes[seed%len(palettes)]
    im=Image.new("RGB",(W,H)); p=im.load()
    for y in range(H):
        t=y/(H-1); c=tuple(int(a[k]*(1-t)+b[k]*t) for k in range(3))
        for x in range(W): p[x,y]=c
    return im

def scene_art(label, idx):
    im=gradient(idx); d=ImageDraw.Draw(im,"RGBA")
    s=label.lower()
    # Cinematic atmosphere: stars, haze and distant silhouettes
    import random
    rng=random.Random(idx*73+len(label))
    for _ in range(150):
        x=rng.randrange(W); y=rng.randrange(H); r=rng.choice([1,2,3,4])
        d.ellipse((x-r,y-r,x+r,y+r),fill=(220,235,255,rng.randrange(65,180)))
    cx,cy=W//2,int(H*.55); scale=min(W,H)*.34
    def ellipse(box,fill,outline=None,width=1): d.ellipse(box,fill=fill,outline=outline,width=width)
    def poly(points,fill): d.polygon(points,fill=fill)
    if any(k in s for k in ["space","planet","moon","sun","গ্রহ","পৃথিবী","চাঁদ","সূর্য","মহাকাশ","তারা","নক্ষত্র"]):
        # layered planet, rings, moon and nebula
        ellipse((cx-scale*.85,cy-scale*.85,cx+scale*.85,cy+scale*.85),(35,105,175,255),(180,225,255,255),8)
        ellipse((cx-scale*.65,cy-scale*.35,cx-scale*.05,cy+scale*.15),(55,155,115,230))
        ellipse((cx+scale*.15,cy-scale*.2,cx+scale*.65,cy+scale*.45),(55,145,100,230))
        d.arc((cx-scale*1.45,cy-scale*.55,cx+scale*1.45,cy+scale*.65),190,350,fill=(255,205,100,255),width=22)
        d.arc((cx-scale*1.45,cy-scale*.55,cx+scale*1.45,cy+scale*.65),10,170,fill=(255,205,100,255),width=22)
        ellipse((cx+scale,cy-scale*.9,cx+scale*1.42,cy-scale*.48),(210,220,230,255),(255,255,255,255),5)
    elif any(k in s for k in ["ocean","sea","fish","whale","সমুদ্র","সাগর","মাছ","তিমি","জল","পানি","মহাসাগর"]):
        d.rectangle((0,int(H*.58),W,H),fill=(5,65,115,255))
        for j in range(7):
            y=int(H*.62+j*H*.055); d.arc((-W*.1,y,W*1.1,y+H*.10),180,355,fill=(80,205,230,210),width=12)
        # large fish silhouette
        x=cx; y=cy
        ellipse((x-scale,y-scale*.35,x+scale*.55,y+scale*.35),(245,145,65,255),(255,225,170,255),6)
        poly([(x+scale*.45,y),(x+scale*.95,y-scale*.45),(x+scale*.95,y+scale*.45)],(245,145,65,255))
        ellipse((x-scale*.62,y-scale*.12,x-scale*.52,y-scale*.02),(10,25,45,255))
        for j in range(12):
            bx=rng.randrange(W); by=rng.randrange(int(H*.45),H)
            ellipse((bx,by,bx+12,by+12),(160,230,245,110))
    elif any(k in s for k in ["forest","tree","plant","jungle","জঙ্গল","গাছ","বন","পাতা","ফুল","প্রকৃতি"]):
        d.rectangle((0,int(H*.7),W,H),fill=(12,55,42,255))
        for j in range(9):
            x=int((j+.5)*W/9); base=int(H*.82); trunk=int(H*.22)+rng.randrange(int(H*.08))
            d.rectangle((x-14,base-trunk,x+14,base),fill=(100,62,35,255))
            for q in range(4):
                r=int(H*(.07+.025*q))
                ellipse((x-r+q*5,base-trunk-r*.65+q*12,x+r+q*5,base-trunk+r*.65+q*12),(30+rng.randrange(20),105+rng.randrange(55),65,255),(145,205,135,180),3)
        ellipse((int(W*.73),int(H*.12),int(W*.88),int(H*.27)),(255,205,95,255))
    elif any(k in s for k in ["animal","bird","lion","elephant","dog","cat","पशु","जानवर","हाथी","शेर","पक्षी","कुत्ता","बिल्ली","साँप","चींटी"]):
        # illustrated animal-like profile with body, head, legs, ears
        ellipse((cx-scale*.95,cy-scale*.25,cx+scale*.55,cy+scale*.5),(185,125,75,255),(255,220,175,255),8)
        ellipse((cx+scale*.25,cy-scale*.72,cx+scale*.95,cy-scale*.02),(195,145,95,255),(255,225,180,255),7)
        ellipse((cx+scale*.18,cy-scale*.85,cx+scale*.48,cy-scale*.4),(165,105,70,255))
        ellipse((cx+scale*.65,cy-scale*.43,cx+scale*.76,cy-scale*.32),(15,20,28,255))
        for j in range(4):
            x=int(cx-scale*.65+j*scale*.38)
            d.rounded_rectangle((x,cy+scale*.25,x+int(scale*.13),cy+scale*.9),radius=14,fill=(145,95,60,255))
    elif any(k in s for k in ["computer","phone","robot","technology","internet","मोबाइल","कंप्यूटर","रोबोट","तकनीक","इंटरनेट","चिप","बिजली"]):
        d.rounded_rectangle((cx-scale*.75,cy-scale,cx+scale*.75,cy+scale*.75),radius=45,fill=(18,38,65,255),outline=(140,220,255,255),width=12)
        d.rounded_rectangle((cx-scale*.6,cy-scale*.82,cx+scale*.6,cy+scale*.48),radius=24,fill=(20,125,155,255))
        for j in range(5):
            x=int(cx-scale*.42+j*scale*.21)
            d.line((x,cy-scale*.5,x,cy+scale*(.15+(j%2)*.18)),fill=(180,255,235,255),width=14)
        d.rounded_rectangle((cx-scale*.25,cy+scale*.82,cx+scale*.25,cy+scale*.95),radius=16,fill=(165,190,215,255))
    elif any(k in s for k in ["volcano","fire","eruption","আগ্নেয়","অগ্নুৎপাত","আগুন","বিস্ফোরণ"]):
        poly([(0,int(H*.88)),(int(W*.2),int(H*.5)),(int(W*.38),int(H*.78)),(int(W*.53),int(H*.3)),(int(W*.75),int(H*.8)),(W,int(H*.55)),(W,H),(0,H)],(35,40,55,255))
        poly([(int(W*.45),int(H*.42)),(int(W*.53),int(H*.28)),(int(W*.61),int(H*.44)),(int(W*.57),int(H*.49)),(int(W*.52),int(H*.43))],(255,110,30,255))
        for _ in range(45):
            x=rng.randrange(int(W*.35),int(W*.68)); y=rng.randrange(int(H*.08),int(H*.48)); r=rng.randrange(4,15)
            ellipse((x-r,y-r,x+r,y+r),(255,150+rng.randrange(80),40,180))
    else:
        # discovery / laboratory / historical artifact, distinct per index
        d.rectangle((0,int(H*.78),W,H),fill=(18,32,48,255))
        if idx%3==0:
            # open ancient book
            poly([(cx,cy+scale*.5),(cx-scale,cy+scale*.2),(cx-scale,cy-scale*.45),(cx,cy-scale*.1)],(220,205,160,255))
            poly([(cx,cy+scale*.5),(cx+scale,cy+scale*.2),(cx+scale,cy-scale*.45),(cx,cy-scale*.1)],(245,230,190,255))
            for j in range(5):
                y=cy-scale*.2+j*scale*.12
                d.line((cx-scale*.8,y,cx-scale*.15,y+scale*.1),fill=(100,80,60,180),width=5)
                d.line((cx+scale*.15,y+scale*.1,cx+scale*.8,y),fill=(100,80,60,180),width=5)
        elif idx%3==1:
            ellipse((cx-scale*.5,cy-scale*.5,cx+scale*.5,cy+scale*.5),(245,185,65,255),(255,240,175,255),10)
            d.line((cx,cy-scale*.8,cx,cy-scale*1.25),fill=(255,220,130,255),width=12)
            d.line((cx-scale*.8,cy,cx-scale*1.25,cy),fill=(255,220,130,255),width=12)
        else:
            # dramatic mountain / landscape
            poly([(0,int(H*.78)),(int(W*.28),int(H*.25)),(int(W*.5),int(H*.7)),(int(W*.73),int(H*.18)),(W,int(H*.78)),(W,H),(0,H)],(50,85,105,255))
            poly([(int(W*.28),int(H*.25)),(int(W*.37),int(H*.47)),(int(W*.31),int(H*.42))],(220,230,235,255))
    # cinematic foreground framing and subtle light bloom
    overlay=Image.new("RGBA",(W,H),(0,0,0,0)); od=ImageDraw.Draw(overlay)
    od.rectangle((0,0,W,H),fill=(0,0,0,18))
    od.ellipse((int(W*.18),int(H*.05),int(W*.82),int(H*.95)),outline=(255,225,175,55),width=5)
    overlay=overlay.filter(ImageFilter.GaussianBlur(2))
    im=Image.alpha_composite(im.convert("RGBA"),overlay).convert("RGB")
    return im

def probe_duration(path):
    r=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(path)],capture_output=True,text=True,check=True)
    return float(r.stdout.strip())

audio=out/("long_narration.mp3" if long_mode else "narration.mp3")
if not audio.exists(): raise FileNotFoundError(f"Missing narration audio: {audio}")
total=probe_duration(audio)
# A scene per narration beat. Keep the scene sequence unique; no repeated reel/loop.
durations=[total/count]*count
clips=[]
for i,label in enumerate(labels,1):
    still=out/f"2d_scene_{i}.png"; scene_art(label,i-1).save(still)
    clip=out/f"2d_scene_{i}.mp4"
    frames=max(48,int(durations[i-1]*24))
    # Alternate gentle push/pan direction to create cinematic motion.
    zoom="min(zoom+0.00032,1.075)"
    x="iw/2-(iw/zoom/2)" if i%2 else "iw/2-(iw/zoom/2)+10"
    y="ih/2-(ih/zoom/2)" if i%3 else "ih/2-(ih/zoom/2)-8"
    vf=f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps=24,format=yuv420p"
    subprocess.run(["ffmpeg","-y","-loop","1","-i",str(still),"-vf",vf,"-frames:v",str(frames),"-r","24","-c:v","libx264","-preset","veryfast","-crf","21",str(clip)],check=True)
    clips.append(clip)
concat=out/"2d_scenes.txt"
concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips),encoding="utf-8")
visual=out/("long_2d_visuals.mp4" if long_mode else "two_d_visuals.mp4")
subprocess.run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy",str(visual)],check=True)
final=out/("hindi_facts_long.mp4" if long_mode else "hindi_fact_short.mp4")
subprocess.run(["ffmpeg","-y","-i",str(visual),"-i",str(audio),"-map","0:v:0","-map","1:a:0","-vf",f"scale={W}:{H}:flags=lanczos,fps=24,format=yuv420p","-c:v","libx264","-preset","veryfast","-crf","21","-c:a","aac","-b:a","160k","-shortest","-movflags","+faststart",str(final)],check=True)
print("2D_RENDER_COMPLETE="+str(final))
