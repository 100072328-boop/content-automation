from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageChops
D=Path(__file__).resolve().parents[1]; old=D.with_name('公众号周刊-2026-12-14-真实渲染返工-v9')
# hand-traced from 2x inspected source crop (270,470,655,960), not painting any product RGB pixels.
# Right arm/torso gap follows the torso shell, exposed triangular hip link, right hip housing,
# thigh, wrist and inner arm. Left gap similarly removes back-screen/slivers.
right=[(593,113),(592,184),(595,250),(593,274),(588,303),(585,338),(585,366),(592,399),(601,427),(604,448),(603,488),(600,536),(601,573),(607,604),(611,629),(617,648),(613,672),(608,689),(606,712),(597,735),(587,748),(584,720),(581,683),(578,657),(580,635),(582,608),(582,581),(581,553),(575,540),(563,525),(547,515),(534,508),(515,500),(493,492),(470,485),(447,478),(438,466),(457,454),(481,435),(505,414),(523,393),(536,374),(542,350),(544,323),(547,296),(549,270),(552,246),(556,224),(561,204),(566,181),(573,160),(580,141)]
left=[(185,98),(190,120),(195,145),(199,175),(203,204),(207,234),(210,263),(211,292),(213,321),(217,348),(224,371),(240,395),(262,416),(288,439),(310,459),(303,476),(282,486),(259,492),(236,502),(213,513),(190,525),(171,542),(157,559),(158,583),(158,605),(153,625),(146,641),(141,665),(141,690),(143,715),(134,704),(122,697),(119,681),(118,657),(126,635),(136,612),(143,588),(147,558),(151,525),(155,495),(158,467),(160,439),(160,414),(165,388),(167,359),(170,333),(172,305),(169,280),(166,264),(166,248),(172,217),(176,191),(179,165),(183,139)]
# Convert crop-view coordinates to source pixel coordinates. Mask on 2x raster for edge precision.
orig=Image.open(old/'制作素材/抠像/Optimus-抠像-RGBA.png').convert('RGBA'); w,h=orig.size
mask=Image.new('L',(w*2,h*2),255); draw=ImageDraw.Draw(mask)
for ring in (right,left): draw.polygon([(540+x,940+y) for x,y in ring],fill=0)
mask=mask.resize((w,h),Image.Resampling.LANCZOS); alpha=ImageChops.multiply(orig.getchannel('A'),mask); orig.putalpha(alpha)
out=D/'制作素材/Optimus-人工精修-r2-RGBA.png'; assert not out.exists(); orig.save(out)
# retain unchanged source RGB for all surviving pixels; diagnostic pink test.
bg=Image.new('RGBA',orig.size,'#ff00ff');bg.alpha_composite(orig)
bg.crop((270,470,655,960)).resize((770,980),Image.Resampling.NEAREST).convert('RGB').save(D/'检查/Optimus-内臂局部-v10-r2洋红底.png')
for xy in [(550,583),(555,600),(550,650),(545,695)]: print(xy,'alpha',alpha.getpixel(xy))
print('mask bbox',alpha.getbbox())
