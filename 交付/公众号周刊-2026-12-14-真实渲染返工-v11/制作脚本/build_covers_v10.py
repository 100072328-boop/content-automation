from pathlib import Path
import math, json, hashlib
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance, ImageChops, PngImagePlugin
import numpy as np
D=Path(__file__).resolve().parents[1]; old=D.with_name('公众号周刊-2026-12-14-真实渲染返工-v9'); S=D/'制作素材'; O=D/'封面'; FONT=D.parents[1]/'work/W128_MetaMuse质检返工/字体'; F=FONT/'NotoSansCJKsc-Bold.otf'; R=FONT/'NotoSansCJKsc-Regular.otf'; sc=2
legal=(D/'许可伴随件/CC-BY-SA-4.0-International-完整许可.txt').read_text()
uri='https://creativecommons.org/licenses/by-sa/4.0/'
credit='Optimus: Sikander Iqbal; Cybercab: Lcaa9 (Wikimedia Commons). Adapted by C03: masks refined, cropped, resized, lightly color-graded, composited with studio background, captions and attribution. This adapted artwork is offered under CC BY-SA 4.0, without endorsement or warranty. Industry illustration only, not a common scene or product test.'
refs='Optimus bot at Tesla showroom - 20251118 - 01.jpg: https://commons.wikimedia.org/wiki/File:Optimus_bot_at_Tesla_showroom_-_20251118_-_01.jpg\nTesla Cybercab Front Three-Quarter.jpg: https://commons.wikimedia.org/wiki/File:Tesla_Cybercab_Front_Three-Quarter.jpg'
def font(n,b=False):return ImageFont.truetype(str(F if b else R),round(n*sc))
def tx(d,x,y,t,n=30,c='white',b=True,anchor='lt'):
 d.text((round(x*sc),round(y*sc)),t,fill=c,font=font(n,b),anchor=anchor)
def bar(d,box,c):d.rectangle(tuple(round(z*sc) for z in box),fill=c)
def save(im,stem,licensed=False):
 out=im.convert('RGB').resize((900,383),Image.Resampling.LANCZOS)
 meta=PngImagePlugin.PngInfo()
 if licensed:
  meta.add_itxt('Author','Sikander Iqbal (Optimus); Lcaa9 (Cybercab); C03 compositing')
  meta.add_itxt('Copyright',credit);meta.add_itxt('License',uri);meta.add_itxt('LicenseText',legal);meta.add_itxt('Source',refs);meta.add_itxt('Disclaimer','CC BY-SA 4.0 Section 5; no endorsement.');meta.add_itxt('Modification',credit)
 for p,a in [(O/f'{stem}-封面-900x383.png',out),(O/f'{stem}-中央方裁-383x383.png',out.crop((258,0,641,383)))]:
  assert not p.exists();a.save(p,'PNG',pnginfo=meta,optimize=True);print(p.name,a.size,hashlib.sha256(p.read_bytes()).hexdigest())
# 01 and 02 retain local SceneKit PBR renders and screen textures; not photographs/product screens.
for i,t in [(1,'01-业务核验-写实场景-r3.png'),(2,'02-持续观察-写实场景-r3.png')]:
 im=Image.open(S/t).convert('RGB'); assert im.size==(1800,766)
 # Editorial vignette solely in open top field and outer wings: no subject or screen modification.
 a=np.array(im,dtype=np.float32); yy,xx=np.mgrid[0:766,0:1800]; envelope=(1-np.clip(yy/240,0,1))*.64; center=0.11*np.clip(abs(xx-900)/900,0,1)**2; alpha=np.clip(envelope+center,0,0.8)[...,None]; a=(1-alpha)*a+alpha*np.array([14,27,45]); im=Image.fromarray(a.astype(np.uint8));d=ImageDraw.Draw(im)
 if i==1:
  tx(d,282,16,'AI 越快越强',38);tx(d,282,61,'验收越要重做',38);tx(d,282,104,'业务任务核验示意',16,'#C7DEFB',False)
  save(im,'01-验收标准')
 else:
  # distinct hierarchy: single headline under a small editorial topic label
  tx(d,283,15,'实时 AI',24,'#C4EDE7',True);tx(d,282,48,'说话时仍在观察',40);tx(d,282,97,'画面变化与语音同时进行',16,'#C7DEFB',False)
  save(im,'02-持续观察')
# 03 recompose the actual licensed products; no geometry or product RGB redrawing.
robot=Image.open(S/'Optimus-人工精修-r2-RGBA.png').convert('RGBA'); car=Image.open(old/'制作素材/抠像/Cybercab-抠像-RGBA.png').convert('RGBA')
car.save(S/'Cybercab-已核验透明抠像.png'); robot=robot.crop(robot.getbbox()); car=car.crop(car.getbbox())
ww,hh=1800,766; yy,xx=np.mgrid[0:hh,0:ww];x=xx/sc;y=yy/sc
base=np.empty((hh,ww,3),np.float32);top=np.array([13,27,45]);mid=np.array([28,55,82]);t=np.clip(y/335,0,1);base[:]=top[None,None,:]*(1-t[...,None])+mid[None,None,:]*t[...,None];glow=np.exp(-(((x-445)/240)**2+((y-223)/100)**2));base+=glow[...,None]*np.array([9,21,37]);base-=np.clip((y-310)/73,0,1)[...,None]*np.array([13,24,35]);im=Image.fromarray(np.clip(base,0,255).astype('uint8'),'RGB').convert('RGBA')
# Keep both products inside x258..641 with a deliberate 20+ px margin. Complete display base preserved.
placements=[]
for src,height,px,by,sat in [(robot,199,280,326,0.96),(car,140,400,326,0.94)]:
 width=round(src.width*height/src.height); alpha=src.getchannel('A');rgb=ImageEnhance.Color(src.convert('RGB')).enhance(sat);rgb.putalpha(alpha); layer=rgb.resize((width*sc,height*sc),Image.Resampling.LANCZOS);placements.append((layer,px,by-height,width,height)); print('product extent',px,by-height,width,height)
assert all(x>=270 and x+w<=624 for _,x,y,w,h in placements)
sh=Image.new('RGBA',im.size);sd=ImageDraw.Draw(sh)
for layer,px,py,w,h in placements: sd.ellipse((round((px+7)*sc),round((py+h-9)*sc),round((px+w-7)*sc),round((py+h+5)*sc)),fill=(0,0,0,180))
im=Image.alpha_composite(im,sh.filter(ImageFilter.GaussianBlur(8*sc)))
for layer,px,py,w,h in placements: im.alpha_composite(layer,(px*sc,py*sc))
d=ImageDraw.Draw(im);tx(d,282,18,'从演示到交付',38);tx(d,282,64,'还有几道门槛',38);tx(d,282,109,'行业主题示意 · 非同场实测',15,'#C4D8F1',False)
# visible credit, modification, same license and standalone non-source license URI.
bar(d,(0,331,900,383),'#0B192C');tx(d,449.5,335,'Optimus：Sikander Iqbal  ·  Cybercab：Lcaa9',11.5,'#F5F7FB',False,'mt');tx(d,449.5,348,'Commons 实拍｜抠像、裁切、调色、合成',11.5,'#F5F7FB',False,'mt');tx(d,449.5,361,'改编图同许可 CC BY-SA 4.0 · 无担保 / 非背书',11,'#F5F7FB',False,'mt');tx(d,449.5,374,uri,9,'#C7DEFB',False,'mt')
save(im,'03-物理AI交付',True)
