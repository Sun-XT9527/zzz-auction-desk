import re
from pathlib import Path
import time

import cv2
import numpy as np
import rapidocr_onnxruntime
from rapidocr_onnxruntime.ch_ppocr_rec.text_recognize import TextRecognizer
from .config import RULES
from .catalog import amount, clue, preview
from .catalog import DB
from .category_icons import CategoryIcons

PHASES = {"线索购买":"buy", "公共线索":"public", "线索拍卖":"clue_bid",
          "抢拍阶段":"early", "出价阶段":"final"}
cv2.setNumThreads(1)


def badge(frame,x,y):
    chip=frame[y-14:y+14,x-14:x+14]
    h,s,v=cv2.split(cv2.cvtColor(chip,cv2.COLOR_BGR2HSV))
    bright=(s>135)&(v>145)
    if bright.sum()<85:
        return None, False
    hue=np.median(h[bright])
    player=next((p for p,center in enumerate((5,20,147,105),1) if abs(hue-center)<=6),None)
    return player, bool(player and (chip.min(2)>215).sum()>95)


def signed_amount(text):
    sign=-1 if text.startswith(("-","−","－")) else 1
    digits=text[1:] if text.startswith(("+","＋","-","−","－")) else text
    n=amount(digits)
    return sign*n if n is not None else None


def continuous_edges(tile,fill_value):
    # A bright, continuous fill can join dashed lines into a closed contour.
    # Check each side separately, leaving out rounded corners.
    for side in (tile,tile[::-1],tile.T,tile.T[::-1]):
        bright=side[:6,7:-7].max(axis=0)>fill_value+18
        if bright.mean()<.94 or np.any(~bright[2:] & ~bright[1:-1] & ~bright[:-2]):
            return False
    return True


CATALOG_SHAPES = {}
for _row in DB["items"]:
    CATALOG_SHAPES.setdefault((_row["q"], _row["w"], _row["h"]), set()).add(_row["cat"])


def board(frame, category_icons=None, glyphs=None):
    # Grid index is row-major. Detect solid borders independently of the fill.
    hsv=cv2.cvtColor(frame[235:918,265:1080],cv2.COLOR_BGR2HSV)
    h,s,v=cv2.split(hsv)
    mask=np.uint8(((s>85)&(v>110))|((v>90)&(s<50)))
    out=[]
    for contour in cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,hgt=cv2.boundingRect(contour)
        if min(w,hgt)<44:
            continue
        col,row=round(x/67.7),round(y/68)
        width,height=round(w/67.7),round(hgt/68)
        if col+width>12 or row+height>10:
            continue
        fill=hsv[y+7:y+hgt-7,x+7:x+w-7]
        hue,sat,val=np.median(fill[::4,::4],axis=(0,1))
        q=None if sat<60 else ("Z" if hue<12 or hue>165 else "S" if hue<37 else "C" if hue<91 else "B" if hue<127 else "A")
        complete=bool(cv2.contourArea(contour)>.90*w*hgt and abs(w-67.7*width+5)<7 and abs(hgt-68*height+5)<7)
        complete=complete and continuous_edges(v[y:y+hgt,x:x+w],val)
        cells=[j*12+i for j in range(row,row+height) for i in range(col,col+width)
               if complete or cv2.pointPolygonTest(contour,((i+.5)*67.7,(j+.5)*68),False)>=0]
        if not cells:
            continue
        cx,cy=x+w//2,y+hgt//2
        icon=hsv[cy-21:cy+21,cx-21:cx+21]
        light=np.uint8((icon[:,:,2]>val+20)&(icon[:,:,1]<115))
        cat=None
        if complete and light.sum()>150:
            if glyphs is not None and q is not None:
                glyphs[(col,row)]=light
            allowed=CATALOG_SHAPES.get((q,width,height), set())
            if category_icons is not None:
                cat=category_icons.classify(light,allowed)
            else:
                # Compatibility for checkouts without a local calibration.
                cut=light[14:28,14:28].mean()
                if cut>.72 and light[:,0:5].mean()<.2:
                    cat="收藏纪念"
                elif .16<cut<.65 and light[:,:6].mean()>.13:
                    cat="战术装备"
                if cat not in allowed:
                    cat=None
        out.append(dict(cells=cells,pos=[col,row],w=width if complete else None,h=height if complete else None,
                        complete=complete,q=q,cat=cat,price=None))
    return sorted(out,key=lambda i:i["cells"][0])


class Vision:
    def __init__(self):
        model=Path(rapidocr_onnxruntime.__file__).parent/"models/ch_PP-OCRv4_rec_infer.onnx"
        self.rec=TextRecognizer(dict(model_path=str(model),use_cuda=False,use_dml=False,
            intra_op_num_threads=2,inter_op_num_threads=1,rec_img_shape=[3,48,320],rec_batch_num=6))
        self.cache={}
        self.category_icons=CategoryIcons.load()
        self.rec([np.zeros((48,100,3),np.uint8)])

    def read(self,name,x,y,w,h,trim=True,dark=False):
        roi=self.frame[y:y+h,x:x+w]
        thumb=cv2.resize(roi,(max(16,w//3),16),interpolation=cv2.INTER_AREA)
        cached=self.cache.get(name)
        if cached and cv2.absdiff(cached[0],thumb).mean()<.92:
            text,score=cached[1:]
        else:
            if trim:
                gray=roi.max(2)
                mask=gray<85 if dark else gray>145
                loc=np.where(mask.sum(axis=0)>1)[0]
                if loc.size:
                    roi=roi[:,max(0,loc[0]-4):loc[-1]+5]
                else:
                    self.raw[name]=["",0]
                    return ""
            text,score=self.rec([roi])[0][0]
            text=text.replace(" ","").strip()
            score=round(float(score),3)
            if score>=.85:
                self.cache[name]=(thumb,text,score)
        self.raw[name]=[text,score]
        return text if score>=.78 else ""

    def number(self,name,*args):
        text=self.read(name,*args)
        if name.startswith("bid") and self.raw[name][0]=="0":
            x,y,w,h=args
            mask=np.uint8(self.frame[y:y+h,x:x+w].min(2)>155)
            _,_,bw,bh=cv2.boundingRect(mask)
            contours=cv2.findContours(mask,cv2.RETR_CCOMP,cv2.CHAIN_APPROX_SIMPLE)[0]
            if 12<=bw<=22 and 20<=bh<=29 and len(contours)==2:
                return 0
        if name=="draft":
            text=text.lstrip(":：")
        return amount(text) if self.raw[name][1]>=.88 else None

    def settlement(self,o):
        val=self.number("value",423,482,193,38,True,True)
        cost=self.number("cost",638,482,196,38,True,True)
        gain=signed_amount(self.read("gain",520,574,182,43))
        if None not in (val,cost,gain) and val-cost!=gain:
            o["errors"].append("获拍者金额不一致")
            gain=None
        o["settlement"]=dict(value=val,winner_cost=cost,winner_profit=gain)
        rows={}
        marked=[]
        for i in range(3):
            seat,_=badge(self.frame,491+135*i,741)
            owner,has_icon=badge(self.frame,461+135*i,658)
            if not seat or str(seat) in rows:
                return
            x=432+135*i
            name=f"profit{i}"
            text=self.read(name,x,758,120,37,False)
            roi=self.frame[758:795,x:x+120].astype(int)
            red=((roi[:,:,2]-roi[:,:,1]>60)&(roi[:,:,2]>100)).sum()>65
            if red and text.startswith("~"):
                text="-"+text[1:]
            profit=signed_amount(text) if self.raw[name][1]>=.88 else None
            if profit is not None and profit>0 and red:
                profit=None
            rows[str(seat)]=profit
            if has_icon and owner==seat:
                marked.append(seat)
        o["settlement"]["other_profits"]=rows
        if len(marked)==1:
            o["settlement"].update(self_seat=marked[0],self_profit=rows[str(marked[0])])

    def scan(self,frame):
        start=time.perf_counter()
        self.raw={}
        obs=dict(phase="unknown",errors=[],ocr=self.raw,actions=[],clues=[])
        if abs(frame.shape[1]/frame.shape[0]-16/9)>.02:
            obs["errors"].append("仅校准了 16:9 客户区")
            return obs
        self.frame=f=cv2.resize(frame,(1920,1080)) if frame.shape[:2]!=(1080,1920) else frame
        self._scan(obs,f)
        obs["ms"]=round(1000*(time.perf_counter()-start),1)
        return obs

    def _scan(self,o,f):
        read,num=self.read,self.number
        if f[38:85,1030:1120,1].mean()>105 and f[38:85,1030:1120,0].mean()<75:
            o["phase"]="history"
            for i in range(12):
                text=read("history"+str(i),1113,181+69*i,677,40)
                if "藏品" in text:
                    o["clues"].append(clue(text,"history",None))
            return
        title=read("phase",1041,38,155,46)
        phase=PHASES.get(title)
        if not phase:
            if "盲盒价值" in read("result",427,443,191,40,False):
                o["phase"]="settlement"
                self.settlement(o)
            elif "新贵场" in read("lobby",825,570,270,70):
                o["phase"]="idle"
            return
        o["phase"]=phase
        rnd=re.search(r"第(\d)回",read("round",723,38,145,45))
        sec=num("timer",932,40,48,49,False)
        if sec is None:
            # Red countdown digits on dark backgrounds need luminance normalization.
            patch=f[40:89,934:978].max(axis=2)
            gray=cv2.cvtColor(patch,cv2.COLOR_GRAY2BGR)
            trials=self.rec([gray,255-gray])[0]
            self.raw["timer_retry"]=[[s,round(float(conf),3)] for s,conf in trials]
            if trials[0][0]==trials[1][0] and min(t[1] for t in trials)>=.9:
                sec=amount(trials[0][0])
        o.update(round=int(rnd[1]) if rnd else None,remaining_s=sec)
        if not rnd and phase!="final":
            o["errors"].append("回合不明")
        if f[28:80,1740:1790,2].mean()>150 and f[28:80,1740:1790,1].mean()<80:
            o["phase"]="paused"
            return
        if "参考估值" not in read("anchor",605,130,140,36):
            o["phase"]="unknown"
            return
        o["balance"]=num("balance",1569,34,125,36)
        if o["balance"] is None and sec is None:
            text=self.raw["balance"][0]
            if any(part in text for part in ("消息区","精息区","互动消息")):
                # Do not read or persist a chat panel as an auction clue or bid.
                o.update(obstructed=True,errors=["互动消息区遮挡，请移开浮窗或使用单窗口采集"])
                o["ocr"]={}
                return
        o["items"]=board(f, getattr(self,"category_icons",None))
        spent=read("spent",1265,163,433,46)
        m=re.search(r"[\d,]+$",spent)
        o["spent"]=amount(m[0]) if m else None
        bounds=read("bounds",526,166,366,47)
        nums=re.findall(r"\d[\d,]*",bounds)
        pair=list(map(amount,nums))
        o["bounds"]=pair if len(pair)==2 and None not in pair and pair[0]<=pair[1] else None
        if phase=="early":
            for i in range(4):
                chip=f[148+170*i:193+170*i,176:218]
                if ((chip[:,:,1]>150)&(chip[:,:,2]>170)&(chip[:,:,0]<90)).mean()>.10:
                    o["initiator"]=i+1
            return
        if phase=="final":
            bids=[num(f"bid{i}",1544,270+i*106,164,44) for i in range(4)]
            o["draft"]=num("draft",1463,673,191,46)
            attempts=read("attempts",1343,902,288,44)
            m=re.search(r"(\d)$",attempts)
            count=int(m[1]) if m else None
            if None in bids or bids!=sorted(bids,reverse=True) or count is None or count>RULES["max_final_bids"]:
                o["errors"].append("报价或次数不明")
                return
            o.update(bids=bids,attempts=count)
            step=read("step",1398,755,190,54)
            o["step"]=amount(step.lstrip("+＋"))
            badges=[badge(f,1755,290+106*i) for i in range(4)]
            owners=[p for p,me in badges if me]
            if {p for p,_ in badges}!={1,2,3,4} or len(owners)!=1:
                o["errors"].append("玩家标记不明")
                return
            o["seat_bids"]={str(p):n for (p,_),n in zip(badges,bids)}
            o["self_seat"]=owners[0]
            o["leading"]=bool(bids[0] and badges[0][1])
            if count and not o["leading"]:
                o["actions"]=[dict(action="pass")]
                if o["step"] and o["balance"] and bids[0]+o["step"]<=o["balance"]:
                    o["actions"].insert(0,dict(action="bid_lot"))
            return
        if phase=="public":
            text=read("public",1354,251,444,40)
            if text.endswith(("为","是",",","，",".")) or len(text)>=17 and not text.endswith("。"):
                extra=read("public_extra",1354,287,445,35)
                if re.fullmatch(r"[0-9,.，万件格元。]+",extra):
                    text+=extra
            if "藏品" in text:
                o["clues"].append(clue(text,phase,o["round"]))
        else:
            action="buy_clue" if phase=="buy" else "bid_clue"
            for i in range(3):
                dy=i*217
                text=read(f"text{i}",1354,251+dy,445,40)
                if text.endswith(("的","为",",","，")) or f[291+dy:323+dy,1354:1798].max(2).mean()>72:
                    text+=read(f"extra{i}",1354,287+dy,445,35)
                tick=f[318+dy:428+dy,1690:1794].astype(int)
                if (tick[:,:,1]-tick[:,:,2]>75).sum()>350:
                    if "藏品" in text:
                        o["clues"].append(clue(text,phase,o["round"]))
                        o.setdefault("acquired",[]).append(dict(slot=i+1,text=preview(text)))
                    continue
                button=f[401+dy:428+dy,1630:1758]
                if (button.min(2)>165).sum()<65:
                    continue
                cost=num(f"price{i}",1470,398+dy,99,36)
                if not text or cost is None:
                    o["errors"].append("选项识别不全")
                    continue
                o["actions"].append(dict(action=action,id=i+1,text=preview(text),cost=cost))
            if o["actions"]:
                if phase=="buy" and len(o["actions"])<3 and not o["clues"]:
                    o["errors"].append("等待购买选项稳定")
                o["actions"].append(dict(action="skip"))
        if (f[996:1030,828:862].min(2)>190).sum()>95:
            fee=num("early",655,991,148,47)
            if fee:
                o["early_cost"]=fee
                o["actions"].extend([dict(action="early_auction",cost=fee),dict(action="hold")])
