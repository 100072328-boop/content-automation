# -*- coding: utf-8 -*-
from pathlib import Path
from PIL import Image,ImageDraw,ImageChops
import numpy as np,json,hashlib
R=Path(__file__).resolve().parent; V=R.parent.parent/'交付/公众号周刊-2026-12-14-真实渲染返工-v10'
source=V/'原始素材/Optimus-showroom_960x1707.jpg'; old=V/'制作素材/Optimus-人工精修-r2-RGBA.png'
orig=Image.open(old).convert('RGBA');src=Image.open(source).convert('RGB'); assert orig.size==src.size==(960,1707)
# Source-coordinate contour tracing, using actual 5x and 9x pixel views. Left gap closes naturally where palm/thumb projects in front of thigh near y854: do not carve into the actual thumb.
# Left: from the cuff's inner right edge, follow black palm diagonally right to near thigh edge.
L=[(330.7,812),(330.8,817),(330.7,820),(331.4,823),(331.7,825),(332.4,827),(333.4,830),(335.9,835),(338.5,840),(340.2,845),(341.7,850),(342.5,853),(343.3,853),(343.0,849),(342.8,845),(342.5,840),(342.0,835),(341.9,830),(341.9,825),(341.8,820),(342.0,815),(342.2,812)]
# Right: from thigh outer edge through the background between thigh and palm, then the slim open gap beside thumb, continuing into already transparent floor beneath thumb. Preserve bright thigh lip and white thumb edge.
Q=[(563.5,814),(563.5,820),(563.8,825),(563.8,830),(563.7,835),(563.8,840),(564.0,845),(564.0,850),(564.0,855),(564.0,860),(564.1,865),(564.2,870),(564.2,875),(563.9,880),(563.8,885),(563.7,890),(563.5,895),(563.0,900),(562.7,905),(562.0,910),(561.9,915),(561.5,920),(561.1,925),(560.7,930),(575.0,930),(577,902),(575,900),(570.5,900),(568.1,898),(567.8,895),(567.4,890),(567.1,885),(567.3,880),(567.4,875),(568.3,870),(569.6,865),(570.6,860),(570.6,855),(570.5,850),(572.25,845),(574.0,840),(576.1,835),(579.0,830),(579.5,825),(578.7,820),(576.9,817),(575.0,814)]
mask=Image.new('L',(960*8,1707*8),255);d=ImageDraw.Draw(mask)
for poly in (L,Q):d.polygon([(round(x*8),round(y*8)) for x,y in poly],fill=0)
mask=mask.resize(orig.size,Image.Resampling.BOX);oa=orig.getchannel('A');na=ImageChops.multiply(oa,mask)
img=orig.copy();img.putalpha(na);a=np.asarray(oa);b=np.asarray(na);ys,xs=np.where(a!=b);assert len(xs)>0;assert np.all(b<=a);assert np.array_equal(np.asarray(img)[:,:,:3],np.asarray(orig)[:,:,:3]);print('changes',len(xs),'bbox',(int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1)))
points=[(332,823),(336,830),(337,835),(570,840),(571,845),(550,583),(555,600),(550,650),(545,695)]
for xy in points:print(xy,oa.getpixel(xy),na.getpixel(xy))
# Work-only trial; all originals are read-only.
out=R/'r4定向试修';out.mkdir(exist_ok=False);img.save(out/'Optimus-人工精修-r4-RGBA.png')
def pink(im):
 bg=Image.new('RGBA',im.size,'#ff00ff');bg.alpha_composite(im);return bg.convert('RGB')
for name,box in [('left',(285,780,369,940)),('right',(535,790,634,940))]:
 w,h=box[2]-box[0],box[3]-box[1];res=Image.new('RGB',(w*5*3,h*5));
 for j,im in enumerate([src,pink(orig),pink(img)]):res.paste(im.crop(box).resize((w*5,h*5),Image.Resampling.NEAREST),(j*w*5,0))
 res.save(out/f'{name}-源照-旧蒙版-新蒙版.png')
pink(img).save(out/'Optimus-v11完整蒙版洋红底.png');pink(img).crop((270,470,655,960)).resize((770,980),Image.Resampling.NEAREST).save(out/'Optimus-v11内臂局部洋红底.png')
report={'source':str(source),'old':str(old),'new':str(out/'Optimus-人工精修-r4-RGBA.png'),'method':'hand-traced alpha-only source contours; 8x raster box antialias; no RGB editing; do not widen physical projected overlap','changed_alpha_pixel_count':int(len(xs)),'changed_bbox':[int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1)],'source_rgb_unchanged':True,'alpha_never_increased':True,'points':[{'xy':list(xy),'before':oa.getpixel(xy),'after':na.getpixel(xy),'source_rgb':src.getpixel(xy)} for xy in points],'contours':{'left':L,'right':Q}}
(out/'腕腿蒙版像素核验.json').open('x',encoding='utf8').write(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
