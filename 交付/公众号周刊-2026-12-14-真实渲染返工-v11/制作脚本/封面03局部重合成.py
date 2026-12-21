# -*- coding: utf-8 -*-
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageFilter,ImageEnhance,PngImagePlugin,ImageChops
import numpy as np,hashlib,json
R=Path(__file__).resolve().parent;V=R.parent.parent/'交付/公众号周刊-2026-12-14-真实渲染返工-v10';W=R/'r4定向试修';O=R/'封面03-v11实际渲染';F=V.parents[1]/'work/W128_MetaMuse质检返工/字体';sc=2
wide='03-物理AI交付-封面-900x383-定稿.png';sq='03-物理AI交付-中央方裁-383x383-定稿.png'
old=Image.open(V/'封面'/wide);old.load();meta=old.text.copy();orig=old.convert('RGB')
# Recreate exact v10 03 composition from already verified source assets, changing only robot alpha.
def render(robot_path):
 robot=Image.open(robot_path).convert('RGBA');car=Image.open(V/'制作素材/Cybercab-已核验透明抠像.png').convert('RGBA');robot=robot.crop(robot.getbbox());car=car.crop(car.getbbox());ww,hh=1800,766;yy,xx=np.mgrid[0:hh,0:ww];x=xx/sc;y=yy/sc
 base=np.empty((hh,ww,3),np.float32);top=np.array([13,27,45]);mid=np.array([28,55,82]);t=np.clip(y/335,0,1);base[:]=top[None,None,:]*(1-t[...,None])+mid[None,None,:]*t[...,None];glow=np.exp(-(((x-445)/240)**2+((y-223)/100)**2));base+=glow[...,None]*np.array([9,21,37]);base-=np.clip((y-310)/73,0,1)[...,None]*np.array([13,24,35]);im=Image.fromarray(np.clip(base,0,255).astype('uint8'),'RGB').convert('RGBA')
 placements=[]
 for src,height,px,by,sat in [(robot,199,280,326,0.96),(car,140,400,326,0.94)]:
  width=round(src.width*height/src.height);alpha=src.getchannel('A');rgb=ImageEnhance.Color(src.convert('RGB')).enhance(sat);rgb.putalpha(alpha);layer=rgb.resize((width*sc,height*sc),Image.Resampling.LANCZOS);placements.append((layer,px,by-height,width,height))
 sh=Image.new('RGBA',im.size);d=ImageDraw.Draw(sh)
 for layer,px,py,w,h in placements:d.ellipse((round((px+7)*sc),round((py+h-9)*sc),round((px+w-7)*sc),round((py+h+5)*sc)),fill=(0,0,0,180))
 im=Image.alpha_composite(im,sh.filter(ImageFilter.GaussianBlur(8*sc)))
 for layer,px,py,w,h in placements:im.alpha_composite(layer,(px*sc,py*sc))
 return im.convert('RGB').resize((900,383),Image.Resampling.LANCZOS),[(px,py,w,h) for _,px,py,w,h in placements]
a,oldplace=render(V/'制作素材/Optimus-人工精修-r2-RGBA.png');b,newplace=render(W/'Optimus-人工精修-r4-RGBA.png');assert oldplace==newplace
# V10 typography/credits and all other pixels are copied byte-for-byte as decoded. Replace only actual changed pixels from the two compositing runs.
A=np.asarray(a);B=np.asarray(b);C=np.asarray(orig);mask=np.any(A!=B,axis=2);ys,xs=np.where(mask);bbox=(int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1));print('changed bbox',bbox,'pixels',len(xs),'placements',newplace)
assert bbox[0]>305 and bbox[2]<370 and bbox[1]>205 and bbox[3]<240
assert np.array_equal(A[mask],C[mask]),'Reconstructed v10 differs in target region; must investigate.'
new=np.array(C);new[mask]=B[mask];im=Image.fromarray(new,'RGB');assert np.array_equal(np.asarray(im)[~mask],C[~mask]);O.mkdir(exist_ok=False)
# Keep 7 required iTXt keys; explicitly record the additional bilateral wrist matte revision in Modification and Copyright.
for key in ['Copyright','Modification']:meta[key]+=' V11: manually refined bilateral wrist/thigh background alpha only; original product RGB and geometry unchanged.'
metadata=PngImagePlugin.PngInfo()
for k,v in meta.items():metadata.add_itxt(k,v)
for name,z in [(wide,im),(sq,im.crop((258,0,641,383)))]:z.save(O/name,'PNG',pnginfo=metadata,optimize=True)
assert ImageChops.difference(Image.open(O/wide).crop((258,0,641,383)),Image.open(O/sq)).getbbox() is None
crop=(303,205,373,240);oldnew=Image.new('RGB',(crop[2]-crop[0])*10 and ((crop[2]-crop[0])*10,(crop[3]-crop[1])*5),'white')
for j,z in enumerate([orig,im]):oldnew.paste(z.crop(crop).resize(((crop[2]-crop[0])*5,(crop[3]-crop[1])*5),Image.Resampling.NEAREST),(j*(crop[2]-crop[0])*5,0))
oldnew.save(O/'03-横版腕腿局部-v10-v11像素对比.png')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();rep={'prior_reference':str(V/'封面'/wide),'old_sha256':sha(V/'封面'/wide),'new_sha256':sha(O/wide),'new_crop_sha256':sha(O/sq),'changed_rgb_pixel_count':int(mask.sum()),'changed_bbox':bbox,'outside_delta_pixels_identical':True,'old_local_reconstruction_exact':True,'placements_unchanged':newplace,'exact_crop':True,'metadata_keys':list(meta)};(O/'封面局部像素复算.json').open('x',encoding='utf8').write(json.dumps(rep,ensure_ascii=False,indent=2)+'\n'); print(rep)
