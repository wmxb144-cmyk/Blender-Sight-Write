# SPDX-License-Identifier: GPL-3.0-or-later
"""Build legible comparisons while retaining the unmodified full-size PNGs."""
from PIL import Image,ImageDraw,ImageFont,ImageChops,ImageFilter
import json,sys,math
from pathlib import Path


def load(path):
    with Image.open(path) as im:
        im.load()
        return im.convert("RGB")


def sheet(images,columns,path):
    cols=min(columns,len(images))
    width=min(760 if cols<=2 else 556,max(im.width for _,im in images))
    if len(images)==3 and images[0][0]=="Target alone":
        width=max(365,width)
    height=min(740,max(round(im.height*width/im.width) for _,im in images))
    gap,caption=14,36
    final=Image.new("RGB",(gap+cols*(width+gap),gap+math.ceil(len(images)/cols)*(height+gap+caption)),"#10151e")
    draw=ImageDraw.Draw(final)
    font=ImageFont.load_default(size=18)
    for i,(label,im) in enumerate(images):
        x,y=gap+i%cols*(width+gap),gap+i//cols*(height+gap+caption)
        label_font=font if font.getlength(label)<width-6 else ImageFont.load_default(size=max(9,int(17*(width-6)/font.getlength(label))))
        draw.text((x+3,y+5),label,font=label_font,fill="#e1eaf7")
        draw.rectangle((x,y+caption,x+width-1,y+caption+height-1),fill="#1b2230")
        im.thumbnail((width,height),Image.Resampling.LANCZOS)
        final.paste(im,(x+(width-im.width)//2,y+caption+(height-im.height)//2))
    final.save(path)
    return {"width":final.width,"height":final.height}


def process(opt):
    if "pick" in opt:
        im=load(opt["id_path"])
        x,y=opt["pick"]
        i,j=min(im.width-1,int(x*im.width)),min(im.height-1,int(y*im.height))
        return dict(rgb="%02x%02x%02x"%im.getpixel((i,j)),pixel=[i,j])
    files=opt["files"]
    frames={ch:load(path) for ch,path in files.items()}
    meta={}
    for ch,im in frames.items():
        if ch!="context" and im.size!=tuple(opt["size"]):
            raise ValueError("Unexpected pass resolution for "+ch)
    if "isolated" in frames:
        for key,im in frames.items():
            scale=min(556/im.width,520/im.height)
            if scale>1:
                frames[key]=im.resize((round(im.width*scale),round(im.height*scale)),Image.Resampling.NEAREST)
        images=[("Target alone",frames["isolated"]),("Visible in scene",frames["visible"]),
                ("Amber internal   /   Red external",frames["comparison"])]
        columns=3
    elif "context" in frames:
        full=frames["context"]
        x,y,r,b=opt["box"]
        mark=(x*full.width,y*full.height,r*full.width-1,b*full.height-1)
        ImageDraw.Draw(full).rectangle(mark,outline="#ffc85c",width=3)
        images=[("Camera   /   selected region",full)]
        now=frames["solid"]
        if opt.get("previous"):
            old=load(opt["previous"])
            if old.size!=now.size:
                raise ValueError("Incompatible baseline size")
            diff=ImageChops.difference(old,now)
            a,b,c=diff.split()
            mask=ImageChops.lighter(a,ImageChops.lighter(b,c)).point(lambda p:255 if p>opt["threshold"] else 0)
            meta.update(changed_fraction=round(mask.histogram()[255]/(now.width*now.height),6),
                        changed_pixel_box=mask.getbbox())
            tint=Image.new("RGB",now.size,"#ff7b42")
            dark=now.convert("L").point(lambda p:p*.45).convert("RGB")
            overlay=Image.composite(Image.blend(now,tint,.78),dark,mask)
            overlay.save(Path(opt["output"]).with_name("delta.png"))
            images.extend([("Before",old),("After",now),("Changed pixels   /   %.2f%%"%(meta["changed_fraction"]*100),overlay)])
        else:
            images.append(("Detail   /   %d x %d"%now.size,now))
        columns=2
    else:
        labels={"id":"Object ID","normal":"Camera normals","depth":"Linear depth  /  near is white",
                "wire":"Topology","solid":"Solid","ao":"Screen-space AO","render":"Cycles  /  4 samples",
                "material":"Material  /  neutral fill"}
        images=[(labels[k],im) for k,im in frames.items()]
        columns=3 if len(images) in (3,5,6) else (4 if len(images)>=7 else 2)
    meta.update(sheet(images,columns,opt["output"]))
    return meta


if __name__=="__main__":
    print(json.dumps(process(json.load(sys.stdin))))
