# Render source record for the completed 03 credit legibility revision.
# The initial stage is preserved at 检查/过程稿/; never overwrite current final files.
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
D=Path(__file__).resolve().parents[1]; stem='03-物理AI交付'; p=D/'检查/过程稿'/f'{stem}-封面-900x383.png'
im=Image.open(p); data=im.text.copy(); a=im.convert('RGB'); fpath=D.parents[1]/'work/W128_MetaMuse质检返工/字体/NotoSansCJKsc-Regular.otf'
foot=Image.new('RGB',(1800,110),'#0B192C');d=ImageDraw.Draw(foot)
rows=[('Optimus：Sikander Iqbal  ·  Cybercab：Lcaa9',13,4),('Commons｜裁切、抠像、调色、合成｜改编同许可 CC BY-SA 4.0',11,21),('https://creativecommons.org/licenses/by-sa/4.0/',12.5,37)]
for t,size,y in rows:
 f=ImageFont.truetype(str(fpath),round(size*2));assert d.textlength(t,font=f)<730;d.text((900,round(y*2)),t,fill='#F5F7FB',font=f,anchor='mt')
a.paste(foot.resize((900,55),Image.Resampling.LANCZOS),(0,328));meta=PngImagePlugin.PngInfo()
for k,v in data.items():meta.add_itxt(k,v)
# Explicit separate output directory supplied by operator if rerendering; never write to final dir.
if __name__=='__main__':
 import sys
 out=Path(sys.argv[1]);out.mkdir(exist_ok=False)
 for name,img in [(f'{stem}-封面-900x383-定稿.png',a),(f'{stem}-中央方裁-383x383-定稿.png',a.crop((258,0,641,383)))]:img.save(out/name,'PNG',pnginfo=meta,optimize=True)
