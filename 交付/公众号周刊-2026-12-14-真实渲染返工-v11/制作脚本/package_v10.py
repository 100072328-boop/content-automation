from pathlib import Path
import json, hashlib, re, zipfile, html
from PIL import Image, ImageDraw, ImageFont, ImageChops
D=Path(__file__).resolve().parents[1]; OLD=D.with_name('公众号周刊-2026-12-14-真实渲染返工-v9'); new=lambda p,t:(D/p).open('x',encoding='utf-8').write(t); sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
# Preserve official body bytes and article metadata: only replace hero alt and caption, and its 03 image name.
spec=json.loads((OLD/'版本登记规格.json').read_text());spec.update(version_id='v10',work='W362',status='reference_only_not_registered',parent_version='v9',review_target='W357 B1–B5')
spec['articles'][2]['cover_source']='封面/03-物理AI交付-封面-900x383-定稿.png';spec['articles'][2]['crop_source']='封面/03-物理AI交付-中央方裁-383x383-定稿.png'
spec['license_distribution']={'required':True,'assembly':'许可伴随件/独立封面与方裁-分发条件.md','cover_archive':'许可伴随件/03-横版封面-许可完整伴随.zip','crop_archive':'许可伴随件/03-中央方裁-许可完整伴随.zip','status':'local_assets_prepared_pending_platform_and_rights_owner_confirmation'}
new('版本登记规格.json',json.dumps(spec,ensure_ascii=False,indent=2)+'\n')
hero=[('封面：AI越快越强，验收越要重做。写实三维核验工作台上，显示器对照自拟AI分流输出和业务验收要求，标记关键错误。','封面｜本地原创的业务任务核验场景。自拟高风险投诉分流案例：AI输出误入普通队列，与必须人工复核的业务要求不符，因此关键错误不予验收。仅为本文机制示意，非真实企业记录、系统截图或模型实测。'),('封面：说话时仍在观察。写实三维终端显示两个发生变化的观测画面和同步语音输出提示；前方台面有相同蓝色方块、青绿色圆柱与扬声器。','封面｜原创场景示意：蓝色方块与青绿色圆柱的位置变化进入连续观察画面，同时显示语音输出。不是任何真实产品界面或测试记录，不代表能够及时纠正或测得时延、准确率。'),('封面：从演示到交付还有几道门槛。Tesla Optimus展台与Cybercab公开许可实拍精修后合成，完整产品和署名许可位于中央区域。','封面｜Tesla Optimus 与 Tesla Cybercab 两张公开许可展陈实拍，分别来自 Wikimedia Commons 的 Optimus bot at Tesla showroom - 20251118 - 01.jpg（摄影：Sikander Iqbal）与 Tesla Cybercab Front Three-Quarter.jpg（摄影：Lcaa9）；裁切、抠像、调色、合成，改编封面与方裁均按 CC BY-SA 4.0 提供，图内载有许可 URI，并随独立图附完整许可文本。行业主题视觉，非同场或本文企业实测，不表示 Tesla 产品的路测、量产或交付结果；无担保、不暗示背书。')]
for file in [Path('整期发布.html'),Path('整期预览.html')]+[Path(a['body_source']) for a in spec['articles']]:
 s=(OLD/file).read_text();count=[0]
 def sub(m):
  x=m.group(0); k=re.search(r'封面/(0[123])-',x);assert k;k=int(k.group(1))-1;count[0]+=1;alt,caption=hero[k];x=re.sub(r'alt="[^"]*"','alt="'+html.escape(alt,quote=True)+'"',x,1);x=re.sub(r'<figcaption>.*?</figcaption>','<figcaption>'+html.escape(caption,quote=False)+'</figcaption>',x,1,flags=re.S)
  if k==2:x=x.replace('03-物理AI交付-封面-900x383.png','03-物理AI交付-封面-900x383-定稿.png')
  return x
 s=re.sub(r'<figure class="hero">.*?</figure>',sub,s,flags=re.S);assert count[0]==(1 if file.parent.name=='逐篇发布' else 3);s=s.replace('v9','v10').replace('真实渲染返工 v9','真实渲染返工 v10')
 # No changes to authoritative text or body mechanism graphics; only hero caption and internal preview label.
 new(file,s)
# Recreate actually distributed images' previews. Resizes preserve aspect ratio and are explicitly not release PNGs.
font=ImageFont.truetype(str(D.parents[1]/'work/W128_MetaMuse质检返工/字体/NotoSansCJKsc-Regular.otf'),15)
prev=D/'手机预览';(prev/'单张-360px').mkdir(exist_ok=False)
wide=[];square=[];body=[]
for i,a in enumerate(spec['articles'],1):
 for k in ['cover_source','crop_source']:
  img=Image.open(D/a[k]);img.load();assert img.mode=='RGB';
  if k=='cover_source':
   assert img.size==(900,383); x=img.resize((360,153),Image.Resampling.LANCZOS);x.save(prev/'单张-360px'/f'{i:02d}-封面-360px.png');wide.append(x)
  else:assert img.size==(383,383);square.append(img.copy());assert ImageChops.difference(Image.open(D/a['cover_source']).crop((258,0,641,383)),img).getbbox() is None
for p in sorted((D/'正文配图').glob('*.png')):
 im=Image.open(p);im.load();assert im.size==(1200,760) and im.mode=='RGB'; p600=im.resize((600,380),Image.Resampling.LANCZOS);p600.save(prev/f'{p.stem}-600px实宽.png');body.append(p600)
def board(rows,width,cellheight,name):
 img=Image.new('RGB',(width+32,16+len(rows)*(cellheight+40)),'#F5F7FB');dr=ImageDraw.Draw(img)
 for i,im in enumerate(rows): y=16+i*(cellheight+40);dr.text((16,y),f'{i+1:02d}  实际缩放预览',font=font,fill='#172940');img.paste(im,(16,y+22))
 img.save(name)
board(wide,360,153,D/'手机宽度合览.png');board(square,383,383,prev/'中央方裁原寸合览.png');board(body,600,380,prev/'正文图600px实宽合览.png')
# Actual legal-code file, independently carried with each original-sized distribution PNG.
license_text=D/'许可伴随件/CC-BY-SA-4.0-International-完整许可.txt';legal=license_text.read_text();assert 'Section 3' in legal and 'Section 8' in legal and 'Creative Commons' in legal
notice='''# 第三篇封面及中央方裁：对外分发伴随条件（不属于文章正文）\n\n摄影及作品：Sikander Iqbal（Optimus bot at Tesla showroom - 20251118 - 01.jpg）与 Lcaa9（Tesla Cybercab Front Three-Quarter.jpg），Wikimedia Commons。原件均采用 Creative Commons Attribution-ShareAlike 4.0 International。许可 URI：https://creativecommons.org/licenses/by-sa/4.0/ 。\n\n改动：精修内臂开窗蒙版、抠像、等比裁切与缩放、克制调色、摄影棚背景合成、文字及许可证排版；方裁来自横幅中心。本改编封面及方裁**均采用 CC BY-SA 4.0**，无附加许可条件。保留作者、修改声明、许可和无担保/不背书告知。完整官方许可文本见本伴随件文本；PNG 的 Author/Copyright/License/LicenseText/Source/Disclaimer/Modification iTXt 同样载明完整条件及两原件定位 URI。图片像素内另有作者、修改、同许可和许可 URI（不是资料来源链接），即使部分元数据被剥离也保留核心信息。独立分发优先使用随附完整许可文本及署名的逐图 ZIP；第三篇正文图注带作者、准确原件题名和许可同许可声明。\n\n无担保；不暗示许可人、摄影者或 Tesla 的背书，不代表同场照片、不表示本文案例属于 Tesla 或任何 Tesla 测试、量产、交付结果。CC BY-SA 不授权他人商标、专利、第三方肖像与隐私权。分发者不得给此改编图加限制下游合法行使许可权利的条款/技术措施。\n\n**渠道责任**：公众号实际上传、压缩、方裁、平台条款和原生标识并未测试。发布责任人需在实际渠道确认图内署名/许可可辨及许可条件随图可访问、无额外限制；如平台去除/裁掉告知、无法携带或平台条款与 BY-SA 冲突，不得发布该图，需另获授权或更换素材。未获 C05 及用户认可，本版只是内部审阅候选。\n'''
new('许可伴随件/独立封面与方裁-分发条件.md',notice)
for k,n in [('cover_source','03-横版封面-许可完整伴随.zip'),('crop_source','03-中央方裁-许可完整伴随.zip')]:
 p=D/spec['articles'][2][k]; zip_path=D/'许可伴随件'/n
 with zipfile.ZipFile(zip_path,'x',compression=zipfile.ZIP_DEFLATED) as z:
  z.write(p,p.name);z.write(license_text,license_text.name);z.write(D/'许可伴随件/独立封面与方裁-分发条件.md','署名与分发条件.md')
 with zipfile.ZipFile(zip_path) as z: assert z.testzip() is None and hashlib.sha256(z.read(p.name)).hexdigest()==sha(p) and z.read(license_text.name)==license_text.read_bytes()
 print(n,sha(zip_path))
print('HTML 5 documents and 3 actual preview boards created')
