# -*- coding: utf-8 -*-
from pathlib import Path
from datetime import datetime
import json, hashlib, shutil, zipfile, re, sys
import numpy as np
from PIL import Image, ImageChops
from lxml import html
R=Path(__file__).resolve().parent; ROOT=R.parent.parent; sys.path.insert(0,str(ROOT))
from opsloop.concrete_structure import validate_structure_review
from opsloop.wechat_weekly_versions import validate_reader_html
D=ROOT/'交付/公众号周刊-2026-12-14-真实渲染返工-v11'; V=D.with_name(D.name[:-2]+'10')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest(); read=lambda p:json.loads(p.read_text(encoding='utf8')); now=datetime.now().astimezone().isoformat()
def info(rel):
 p=D/rel; o={'file':str(rel),'bytes':p.stat().st_size,'sha256':sha(p)}
 if p.suffix.lower() in ('.png','.jpeg','.jpg'):
  with Image.open(p) as im: im.load(); o.update(width=im.width,height=im.height,mode=im.mode,format=im.format,decode='pass')
 return o
def txt(rel,s):
 with (D/rel).open('x',encoding='utf8') as f:f.write(s)
def js(rel,x):txt(rel,json.dumps(x,ensure_ascii=False,indent=2)+'\n')
def im(rel,base=D):
 with Image.open(base/rel) as a:a.load();return a.copy()
old=read(V/'文件清单.json'); spec=read(D/'版本登记规格.json'); anchor=read(D/'检查/v10与W370只读证据锚点.json')
def parentcheck():
 assert sha(V/'文件清单.json')==anchor['parent_manifest_sha256']=='a1d83676667eb4723a76f8ed4d6644ff8a6cdc8e0b9552b2f2d5390d82c50ee6'
 assert sha(V/'SHA256SUMS.txt')==anchor['parent_sha256sums_sha256']
 assert len([p for p in V.rglob('*') if p.is_file()])==84
 for e in old['files']:assert sha(V/e['file'])==e['sha256'] and (V/e['file']).stat().st_size==e['bytes']
 lines=(V/'SHA256SUMS.txt').read_text().splitlines();assert len(lines)==83
 for line in lines:
  h,n=line.split('  ',1);assert sha(V/n)==h
 for e in anchor['prior_reports']:assert sha(Path(e['file']))==e['sha256']
parentcheck()
names=[a['cover_source'] for a in spec['articles']]+[a['crop_source'] for a in spec['articles']]+[str(p.relative_to(D)) for p in sorted((D/'正文配图').glob('*.png'))];files=[info(n) for n in names]
assert [tuple((f['width'],f['height'])) for f in files]==[(900,383)]*3+[(383,383)]*3+[(1200,760)]*3 and all(f['format']=='PNG' and f['mode']=='RGB' for f in files)
for i in range(3): assert ImageChops.difference(im(names[i]).crop((258,0,641,383)),im(names[i+3])).getbbox() is None
for i,n in enumerate(names):assert (sha(V/n)==sha(D/n))==(i not in [2,5])
assert files[2]['sha256']=='1a45260eaf285c04b98291be62a49cf1faaa569735731888242ae21e901419cb' and files[5]['sha256']=='c230ef0d19b98d544f5064020c74613fe458e8a3fb001c892cc21e0217c1396e'
# Recalculate the actual final local images, not normalized viewer exports.
r2='制作素材/Optimus-人工精修-r2-RGBA.png';r4='制作素材/Optimus-人工精修-r4-RGBA.png'; source='原始素材/Optimus-showroom_960x1707.jpg'; car='原始素材/Cybercab_1280x852.jpg'
a=np.asarray(im(r2,V));b=np.asarray(im(r4));assert a.shape==b.shape==(1707,960,4);assert np.array_equal(a[:,:,:3],b[:,:,:3]);assert np.all(b[:,:,3]<=a[:,:,3]); delta=a[:,:,3]!=b[:,:,3];yy,xx=np.where(delta);assert len(xx)==1129 and (int(xx.min()),int(yy.min()),int(xx.max()+1),int(yy.max()+1))==(330,812,580,931)
points=[]
for x,y in [(332,823),(336,830),(337,835),(570,840),(571,845),(550,583),(555,600),(550,650),(545,695)]:points.append({'xy':[x,y],'old':int(a[y,x,3]),'new':int(b[y,x,3])})
assert [p['old'] for p in points[:5]]==[255]*5 and [p['new'] for p in points]==[0]*5+[1,0,0,0] and points[5:]==[dict(p,old=p['new']) for p in points[5:]]
assert sha(D/source)==sha(V/source) and sha(D/car)==sha(V/car) and sha(D/r2)==sha(V/r2)
c=np.asarray(im(names[2],V));d=np.asarray(im(names[2]));dy,dx=np.where(np.any(c!=d,axis=2));assert len(dx)==152 and (int(dx.min()),int(dy.min()),int(dx.max()+1),int(dy.max()+1))==(319,214,359,235)
# Verify previews are tied to actual final files.
previews=[]
for i in range(3):
 small=f'手机预览/单张-360px/{i+1:02d}-封面-360px.png'; body='手机预览/'+Path(names[i+6]).stem+'-600px实宽.png'
 for rel,n,size in [(small,names[i],(360,153)),(body,names[i+6],(600,380))]:
  assert ImageChops.difference(im(n).resize(size,Image.Resampling.LANCZOS),im(rel)).getbbox() is None,(rel,n);previews.append(info(rel))
 for rel,n,w,h in [('手机宽度合览.png',small,360,153),('手机预览/中央方裁原寸合览.png',names[i+3],383,383),('手机预览/正文图600px实宽合览.png',body,600,380)]:
  y=38+i*(h+40); assert ImageChops.difference(im(rel).crop((16,y,16+w,y+h)),im(n)).getbbox() is None,(rel,i)
# Local legal copyright notices and actual archives, not an external clearance.
legal='许可伴随件/CC-BY-SA-4.0-International-完整许可.txt';notice='许可伴随件/独立封面与方裁-分发条件.md';uri='https://creativecommons.org/licenses/by-sa/4.0/';zips=['许可伴随件/03-横版封面-许可完整伴随.zip','许可伴随件/03-中央方裁-许可完整伴随.zip'];comp=[info(x) for x in [legal,notice]+zips]
for n in [legal,notice]:assert sha(D/n)==sha(V/n)
for n,z in zip([names[2],names[5]],zips):
 with Image.open(D/n) as q, Image.open(V/n) as o:
  assert set(q.text)==set(o.text)=={'Author','Copyright','License','LicenseText','Source','Disclaimer','Modification'}
  assert all(q.text[k]==o.text[k] for k in ['Author','License','LicenseText','Source','Disclaimer']) and q.text['LicenseText']==(D/legal).read_text() and q.text['License']==uri
  assert 'V11:' in q.text['Copyright'] and 'V11:' in q.text['Modification'] and 'Sikander Iqbal' in q.text['Author'] and 'Lcaa9' in q.text['Author']
 with zipfile.ZipFile(D/z) as q:
  assert q.testzip() is None and len(q.namelist())==3 and q.read(Path(n).name)==(D/n).read_bytes() and q.read(Path(legal).name)==(D/legal).read_bytes() and q.read('署名与分发条件.md')==(D/notice).read_bytes()
# Current actual visual inspection evidence. No machine detection represented as visual assessment.
scene1='制作脚本/render_scenes_v10-r3.swift；制作素材/01-业务核验-写实场景-r3.png；通用屏幕、平板键盘、鼠标几何。'
scene2='制作脚本/render_scenes_v10-r3.swift；制作素材/02-持续观察-写实场景-r3.png；原创终端与几何物。'
robotref=source+'；'+r4+'；检查/left-源照-旧蒙版-新蒙版.png、检查/right-源照-旧蒙版-新蒙版.png、检查/Optimus-v11完整蒙版洋红底.png。'
carref=car+'；检查/Cybercab-v10实际完整蒙版洋红底.png（同一车抠像及原始三分之四视角，本轮再次打开）。'
def ob(n,k,e,r):return {'name':n,'kind':k,'checks':dict.fromkeys(('structure','proportion','perspective','connections'),'pass'),'evidence':e,'reference':r}
rows=[]
def row(i,e,objs=(),reason=None):
 q=dict(page=i,file=names[i-1],sha256=files[i-1]['sha256'],presence='present' if objs else 'none',evidence=e,objects=list(objs));
 if not objs:q['no_object_reason']=reason
 rows.append(q)
row(1,'900×383实际原图：两行大标题位于屏上，细副题与黑框不叠；左侧普通队列和右侧人工复核要求对照，红条关键错误拒收，构图清楚。360px大标题和红条可认，屏细字需方裁/正文。',[
 ob('显示器与支架','equipment','矩形面屏外黑边厚度清楚，屏体轻斜透视，银色竖支柱从屏下接脚座，脚座位于键盘后，未穿透桌面。',scene1),ob('键盘','product','深色多排键帽落在薄银底板，宽度小于屏，前缘与桌面平行，后部与脚座相邻而非穿入。',scene1),ob('鼠标','product','右下深色弧壳和接台底缘独立，远小于键盘，位于台面同一深度区域，未与其他物体相接。',scene1)])
row(2,'900×383实际原图：浅青实时AI短签、白标题与屏分开；A青柱左蓝块右、B蓝块左青柱右，语音条横跨两帧下方，前景物与B吻合；自拟场景非实测，360px主体和语音条清楚，内屏细字小。',[
 ob('持续观察终端与支架','equipment','深框矩形面屏上边略斜，屏内两帧和语音波形未出边，底部银色柱和扁平脚座连续；左前扬声器不是屏支脚。',scene2),ob('圆柱扬声器','product','左前深青立柱顶有青绿椭圆面，侧壁向下接桌面，低于屏，后方另有银色支座。',scene2),ob('前景蓝块','other','蓝方块显示顶与两侧，边不扭曲，底面贴白板，在青柱左侧且不相穿。',scene2),ob('前景青柱','other','青柱的椭圆顶面和直立侧面透视相符，底部落在白板右区，和蓝块之间有间隔。',scene2),ob('前景白托板','other','白薄板圆角和厚度可见，托住两物，前边随桌面方向延伸，不穿过前景柱。',scene2),ob('画面A内蓝块、青柱与托板','other','A帧左青圆柱右蓝方块，顶部及侧面方向一致，各自底与白板接合，白板独立承托；非实际屏摄。','制作素材/帧1.png 与本地原创物组几何。'),ob('画面B内蓝块、青柱与托板','other','B帧交换位置，左蓝块右青柱，三面与椭圆顶仍成立，白托板接触两物底面，与前景排列一致。','制作素材/帧2.png 与本地原创物组几何。')])
row(3,'900×383实际原图：双行标题与非同场实测限定完整，左机器人和展台、右车互不遮挡。本轮两腕腿间灰褐桥去除，依据原照和洋红诊断而非缩略图；署名条不碰主体，360px许可文字约4–5px很小。',[
 ob('Tesla Optimus','equipment','黑镜面头、白胸肩、肘部护甲、腕轴及白腕带和黑掌、髋与双腿脚连续。原照左拇指与腿投影近接保留，右拇指内侧开放缝延续到尖下；五背景采样alpha全0；未改RGB及机械轮廓，先前臂腰通空保留。',robotref),ob('Optimus 原展台及脚座支撑','other','多边平台金属正侧面、原铭牌都在；两脚落黑圆座，中部细黑竖杆是原展台支撑，横隔离绳来自原照片；未因去腕腿背景损伤底座。',robotref),ob('Tesla Cybercab','vehicle','源照车顶弧面、窗框、门板、灯带及底裙连续，近端前轮大、远端后轮小并落原轮拱；整车没有拉伸或与机器人相接，实际差分区域不在车辆上。',carref)])
row(4,'383×383实际方裁：标题两行完整、屏幕左右留边，人工复核和红条可读，键鼠及支撑完整，没有裁掉核心对照或盖字。',[
 ob('显示器与支架','equipment','裁区黑框四边完整，上下显示面保持矩形透视，银立柱从底框向下连横脚座，均在画面内。',scene1),ob('键盘','product','屏下前部可见多排暗键和银色薄底，左右完整而非截断，落桌且和屏支座分层。',scene1),ob('鼠标','product','键盘右侧另有暗色小弧体完整轮廓，前端圆润、底贴桌面，大小与键盘一致合理。',scene1)])
row(5,'383×383实际方裁：屏框、上方主标题、A/B帧、青语音条及前方两物完整；左右都留空间，扬声器和银支脚可区分，底部无裁断，非真实产品界面。',[
 ob('持续观察终端与支架','equipment','黑框左、右及上边均留在裁区，屏面斜边一致；银立柱在屏下接薄脚座，前景小物不穿屏。',scene2),ob('圆柱扬声器','product','裁区左下圆柱保全，青绿椭圆顶部与黑侧壁连续，底落台面，不与银脚座连成一体。',scene2),ob('前景蓝块','other','方块右下位于青柱左，顶面、正侧面可辨，底落白板，轮廓无切边。',scene2),ob('前景青柱','other','白托板最右青色圆柱有完整椭圆顶及侧面，底接白板，和旁边蓝块分开。',scene2),ob('前景白托板','other','薄白底盘完整可见前缘与右圆角，两物均在盘面上，无悬浮或穿透。',scene2),ob('屏内A帧物组','other','左帧白板上左青柱右蓝块都完整，底与板面相接，大小与同帧透视协调。','制作素材/帧1.png；本地几何渲染。'),ob('屏内B帧物组','other','右帧蓝块左、青柱右，白板相同承托关系，顶面和侧壁方向协调，与前景物序一致。','制作素材/帧2.png；本地几何渲染。')])
row(6,'383×383实际方裁：机器人左展台边约22px、车鼻右边约25px；双主体与三行许可条完整。两侧腕腿间局部通过实际高反差放大及原照核对，蓝背景开口连续，未扩大真实投影重叠。',[
 ob('Tesla Optimus','equipment','方裁保留头到两脚、实际肩肘腕轮廓及髋连杆。左掌内缘到大腿的源背景已去、真实拇指投影相邻保留；右腕带下拇指边与腿之间露蓝背景；洋红诊断逐点复核，手部没有被削成断裂。',robotref),ob('Optimus 展台、圆脚座及支撑','other','左下原多面金属台完整，黑圆脚座承托双脚，细杆下接原底座，隔离杆及铭牌仍在，方裁没有截去台角。',robotref),ob('Tesla Cybercab','vehicle','完整车鼻灯带、侧窗、车门与两可见轮；近前轮和远后轮在各自轮拱，比例与源照一致，右留边不变；未跟展台穿插。',carref)])
row(7,'1200×760实际原图和600px实宽：红色一票否决独立突出，后三层质量/成本/资源依序，双向箭头与成本质量收益同组，配色层级清楚，未引入权重或数据。底部说明可读。',reason='四层机制为纯文字色带、数字序号与关系箭头，不画具象物品。')
row(8,'1200×760原图与600px：A灰色假设和B绿色观察上下分区，箭头未穿字，状态节点顺序正确，语音输出条与持续观察条分明；原注明确非实测、感知不等于必然及时纠正。',reason='纯状态矩形、抽象界面占位与箭头，不描摹真实屏幕或设备。')
row(9,'1200×760原图与600px：四列操作、环境、可靠性、交付条件对应各自核验问题，红色不等号强调非商业交付，底注说明四类问题非评分；无数据，文字边距与间距正常。',reason='四列文字问题框架，无车辆、机械产品、人物或实际建筑。')
gate=validate_structure_review(rows,[f['sha256'] for f in files]);assert gate['passed']
# Verify all reader HTML and original formal source binding without touching originals.
binding=read(D/'证据/正式刊期文章与证据绑定.json'); formal=Path(binding['formal_root']); formal_hashes=[]
for x in binding['article_refs']:
 for fn,key in [('文章.json','article_json_sha256'),('标题摘要.json','title_summary_json_sha256'),('正文.md','body_md_sha256')]:
  p=formal/x['source_version']/fn;assert sha(p)==x[key];formal_hashes.append({'file':str(p),'sha256':sha(p)})
assert sha(formal/'交接前复核.json')==binding['formal_pre_handoff_evidence_sha256']
htmlrows=[]
for n in ['整期发布.html','整期预览.html']+[x['body_source'] for x in spec['articles']]:
 s=(D/n).read_text();s0=(V/n).read_text();assert s==(s0.replace('v10','v11') if n=='整期预览.html' else s0);validate_reader_html(s);assert not re.search(r'<a\s|href\s*=|<script|<!--|\son[a-z]+\s*=|https?://|AI参与说明|AI辅助写作',s,re.I)
 refs=html.fromstring(s).xpath('//img/@src');assert refs
 for r in refs:
  p=((D/n).parent/r).resolve();assert p.is_relative_to(D) and p.is_file() and str(p.relative_to(D)) in names
 htmlrows.append(dict(file=n,sha256=sha(D/n),old_sha256=sha(V/n),image_refs=refs,formal_content_unchanged=True,reader_html='pass'))
issues=[{'id':'B1','status':'v10_pass_unchanged_current_C03_rechecked_pending_C05','evidence':'两张01实图及360px重新实际检查，自拟业务场景、完整中央构图、原验收关系不变。'},{'id':'B2','status':'v10_pass_unchanged_current_C03_rechecked_pending_C05','evidence':'两张02实图重新查看，两原创帧/语音同屏、前景物对应、无线索人物；保持原作完整。'},{'id':'B3','status':'c03_fixed_pending_c05','evidence':'源照精确追踪双腕内缘与大腿之间背景，5个W370指定alpha点255→0，旧访客4点1/0/0/0保持，1129 alpha像素变化，RGB无改，实际横幅仅152 RGB像素变化，方裁逐像素一致。左拇指与大腿真实投影近接不制造假空洞，右侧连续背景缝已清除残片。','new_mask':info(r4),'points':points,'diagnostics':['检查/left-源照-旧蒙版-新蒙版.png','检查/right-源照-旧蒙版-新蒙版.png','检查/Optimus-v11完整蒙版洋红底.png','检查/腕腿蒙版像素核验.json','检查/封面局部像素复算.json']},{'id':'B4','status':'local_distribution_artifacts_completed_external_compliance_pending','evidence':'原许可全文、分发条件及像素告知保留，两张实际PNG七个iTXt字段核验、独立ZIP CRC及实际文件同字节，均绑定v11；公众号实际压缩、独立分发许可保留及条款仍unknown，由授权责任人和D01确认。'},{'id':'B5','status':'unknown_third_party_rights_pending','evidence':'原肖像问题随v10两张原创场景移除、实际两张03没有可识别访客；Tesla商标/外观与第三方权益独立于CC许可，未获适用地域、渠道、用途的权责确认。'}]
audit=dict(schema_version='1.1',work='W371',issue_id=spec['issue_id'],version='v11',parent_version='v10',source_quality_work='W370',checked_at=now,production_verdict='internal_candidate_pending_C05_rights_owner',structure_gate='pass',structure_review=rows,files=files,blocking_resolution=issues,visual_scope='实际逐张打开九张最终原图、360px合览、方裁原寸及600px正文合览、源照、r4实际蒙版、洋红底与局部对照；本地C03自审并非C05独立判决，程序仅确认字段与绑定。',publication_status='not_registered_not_activated_not_published',not_verified=['实际公众号压缩与独立分发渠道履约、平台条款','Tesla商标与产品外观等第三方权利','C05对v11独立复核与用户认可','本轮未联网重新核许可来源，继承W362已核页面和本地原件，其完整原始分辨率未重下'],observed_360px='360px实际横幅主标题和产品/机制可辨；01/02内屏细字小，03像素许可约4–5px，不舒适阅读，需保留原尺寸方裁、HTML文字告知、独立许可ZIP；实际渠道无法确保可访问许可不得发布。')
# Current license/source record, no new online verification claimed.
lic=read(V/'来源与许可.json');lic.update(work='W371',version='v11',parent_version='v10',checked_at=now,publication_status='internal_only_pending_C05_user_and_rights_owner',license_evidence_inherited_from='W362 verified source pages; W371 local byte/hash rechecks only; no live web re-fetch.')
for i,e in enumerate(lic['external_materials']):
 e['local']=info(e['local']['file']);e['outputs']=[files[2],files[5]];e['changes']=('继承原抠像与等比合成，v11仅精修双腕腿间地面背景alpha，机器人RGB和几何、位置不变。' if i==0 else '沿用v10原车抠像、位置与合成像素，未修改车辆。');e['release_assessment']='W362已核验来源页作者与许可，本次仅复核本地原件和既有证据字节，未联网复核。两图像素作者/改动/同许可/许可URI及七项iTXt、独立ZIP与官方完整许可本地核验；实际公众号渠道履约与Tesla第三方权益未知，授权责任人及D01待确认。'
lic['distribution_companions']=comp
assets=read(V/'素材清单.json');assets.update(version='v11',work='W371',parent_version='v10',external_materials=lic['external_materials'],original_scenes=lic['original_scenes'],original_diagrams=lic['original_diagrams'],final_images=files,derivative_assets=[info(p.relative_to(D)) for p in sorted((D/'制作素材').glob('*.png'))],license_companions=comp);assets['retired']+=['v10 03两张封面及r2机器人蒙版：旧版保留作只读历史；v11最终使用r4。']
report=dict(work='W371',mode='internal',version='v11',parent_version='v10',parent_v10_checksums_verified=83,formal_bindings=formal_hashes,formal_pre_handoff_evidence_sha256=binding['formal_pre_handoff_evidence_sha256'],html=htmlrows,images=files,central_crop_pixel_equal=True,seven_images_unchanged=True,previews=previews,preview_composites_exact=True,concrete_structure_schema_validation=gate,mask_pixel_changes=1129,mask_rgb_unchanged=True,mask_points=points,wide_rgb_changed_pixels=152,wide_rgb_changed_bbox=[319,214,359,235],license_companions=comp,license_zip_crc_and_contents='pass',png_license_metadata='pass',publication_status='pending independent C05, user approval and actual rights/channel verification')
# Prepare all payloads before writing; exclusive files protect existing results.
missing=['出图自审.json','逐图自审.md','来源与许可.json','来源与许可.md','素材清单.json','素材清单.md','README.md','检查/本地文件与HTML核验.json','检查/继承文件.json','检查/索引更新记录.json','制作脚本/核验与封包v11.py','文件清单.json','文件清单.md','SHA256SUMS.txt'];assert not any((D/n).exists() for n in missing)
# Record inherited file hashes in this assembled candidate, before adding current indexes.
inherit=[]
for p in sorted(D.rglob('*')):
 if p.is_file():
  n=str(p.relative_to(D));q=V/n
  if q.is_file():inherit.append({'file':n,'parent_sha256':sha(q),'current_sha256':sha(p),'identical':sha(q)==sha(p)})
# Record all unchanged copies rather than suggesting old judgments are current.
js('检查/继承文件.json',{'parent_version':'v10','source_manifest_sha256':anchor['parent_manifest_sha256'],'legacy83_hashes_rechecked':True,'same_relative_path_files_before_new_indexes':inherit,'old_reports_preserved':anchor['prior_reports']})
js('检查/索引更新记录.json',{'work':'W371','version':'v11','parent':'v10','reason':'W370 B3定向精修；新版本重绑实际图、蒙版、预览、许可证包及自审。','new_mask':info(r4),'new_cover_files':[files[2],files[5]],'changed_rgb_pixels':152,'inherited_unchanged_images':[f for i,f in enumerate(files) if i not in [2,5]],'new_index_files':missing,'parent_report_remains_unchanged':True,'status':'reference_only_not_registered'})
js('检查/本地文件与HTML核验.json',report);js('出图自审.json',audit);js('来源与许可.json',lic);js('素材清单.json',assets)
md='# W371 v11 逐图自审（C03，仅内部候选）\n\n九幅最终实际PNG逐幅打开，三组方裁逐像素一致；绑定实际文件SHA-256。结构记录完整性校验不代替视觉判断或C05。\n\n'
for r in rows:
 md+=f'## 第{r["page"]}页｜{r["file"]}\nSHA-256 `{r["sha256"]}`\n\n{r["evidence"]}\n'
 for o in r['objects']:md+=f'- {o["name"]}（{o["kind"]}）结构/比例/透视/连接＝pass/pass/pass/pass：{o["evidence"]} 核验依据：{o["reference"]}\n'
 if r['presence']=='none':md+='- '+r['no_object_reason']+'\n'
 md+='\n'
md+='## W370 阻断与边界\n'+'\n'.join(f'- {e["id"]}｜{e["status"]}：{e["evidence"]}' for e in issues)+'\n\n'+audit['observed_360px']+'\n';txt('逐图自审.md',md)
md='# v11 W371 来源与许可（仅内部证据）\n\n本轮不新选素材、不重新联网核验来源。沿用W362实核页面与原图，核对本地哈希。01/02为本地原创SceneKit/Metal场景，非实测、无真人；三张正文机制图字节不变。Noto Sans CJK 栅格化，字体许可文件在证据目录，字体不分发。\n\n'
for e in lic['external_materials']:md+=f'## {e["name"]}\n- 作者署名：{e["credit"]}，{e["license"]}；内部原页 {e["page_url"]}\n- 本地原图 `{e["local"]["file"]}` SHA-256 `{e["local"]["sha256"]}`。\n- 修改：{e["changes"]}\n- {e["release_assessment"]}\n\n'
md+='## 实际v11许可伴随文件\n'+'\n'.join(f'- `{f["file"]}` `{f["sha256"]}`' for f in [files[2],files[5],info(r4)]+comp)+'\n\n保留有效许可URI（非原件来源URL）、作者/改动/同许可、完整官方文本、PNG元数据及独立ZIP。内部证据不等于对外履约；B4渠道、B5第三方权益仍unknown，授权责任人+D01待确认。\n';txt('来源与许可.md',md)
md='# 素材清单｜W371 v11\n\n外部素材只继承两张已核实来源的Tesla实照；旧r2与旧试修为历史过程。本轮r4只改变alpha；车及其他7成品图字节继承。\n\n'+'\n'.join(f'- `{f["file"]}` {f.get("width","")}×{f.get("height","")} {f["bytes"]} bytes SHA-256 `{f["sha256"]}`' for f in [e['local'] for e in lic['external_materials']]+files+assets['derivative_assets']+comp)+'\n';txt('素材清单.md',md)
txt('README.md','# 公众号周刊真实渲染返工 v11｜W371\n\n刊期 ai-b2b-pilot-wechat-2026-12-14，基于v10与W370，仅修B3双腕—大腿源背景桥，非新主题、非发布版本。v10、v9、正式刊期、旧报告与交接全部只读保留。\n\n- 原照精修1129个alpha像素，5个指定位点255→0，RGB逐像素不变；最终03横幅实际仅152个RGB像素差异，中央方裁精确一致。左侧真实拇指投影近接保留，右侧背景缝打开。车鼻及其余7张实际图原样继承。\n- 封面/六张、正文配图/三张；整期发布.html及逐篇发布/三份逐字节继承，整期预览.html只更新两个内部版号；发布顺序、标题摘要、落位均保持原事实。\n- 检查/left-源照-旧蒙版-新蒙版.png、right对应图、完整洋红底、像素复算JSON可供C05独立检查；制作素材/Optimus-人工精修-r4-RGBA.png是本版实际蒙版。旧蒙版及脚本为历史过程，制作脚本从work/W371-v11-腕腿蒙版精修执行，不直接在成品目录重跑。\n- 出图自审.json绑定9个实际图SHA并逐页逐物记录；逐图自审.md、检查/本地文件与HTML核验.json、文件清单及SHA256SUMS为实际本版结果。手机360宽主标题可辨，03许可字很小，必须保留可访问的许可告知。\n- B4本地作者、改动、同许可、许可全文、PNG元数据及独立ZIP均核验，公众号实际压缩与独立分发条款未核，B5 Tesla商标/外观及其他独立权益待授权责任人和D01确认。尚未C05独立复核、用户认可、登记、激活、上传、发布。\n')
with (D/'制作脚本/核验与封包v11.py').open('xb') as f:f.write(Path(__file__).read_bytes())
# New manifest covers every actual file, including internal process assets; self indexes excluded.
exclusions=['文件清单.json','文件清单.md','SHA256SUMS.txt'];final=old['final_candidate_files']; entries=[]
for p in sorted(D.rglob('*')):
 if p.is_file():
  rel=str(p.relative_to(D));assert rel not in exclusions;entries.append(dict(info(rel),use='final_candidate' if rel in final else 'internal_evidence_or_process'))
manifest={'schema_version':'1.0','issue_id':spec['issue_id'],'work':'W371','version':'v11','parent_version':'v10','source_review':'W370','checked_at':now,'file_count_excluding_manifest_and_digest_indexes':len(entries),'file_count_total_including_indexes':len(entries)+3,'self_reference_exclusions':exclusions,'final_candidate_files':final,'files':entries,'publication_status':'internal_only_pending_C05_user_rights_owner_D01_not_registered'}
assert set(final)<=set(e['file'] for e in entries);js('文件清单.json',manifest)
txt('文件清单.md','# 文件清单｜W371 v11\n\n全部实际文件 '+str(len(entries)+3)+' 个；下列 '+str(len(entries))+' 项不含本清单JSON/MD及SHA索引。\n\n'+'\n'.join(f'- `{e["file"]}`｜{e["bytes"]} bytes'+(f'｜{e["width"]}×{e["height"]} {e["format"]} {e["mode"]}' if 'width' in e else '')+f'｜`{e["sha256"]}`' for e in entries)+'\n')
actual=[p for p in sorted(D.rglob('*')) if p.is_file()];txt('SHA256SUMS.txt',''.join(f'{sha(p)}  {p.relative_to(D)}\n' for p in actual))
assert len([p for p in D.rglob('*') if p.is_file()])==manifest['file_count_total_including_indexes'];assert len(actual)==len(entries)+2
for e in read(D/'文件清单.json')['files']:assert sha(D/e['file'])==e['sha256'] and (D/e['file']).stat().st_size==e['bytes']
for line in (D/'SHA256SUMS.txt').read_text().splitlines():h,n=line.split('  ',1);assert sha(D/n)==h
assert validate_structure_review(read(D/'出图自审.json')['structure_review'],[sha(D/n) for n in names])['passed'];parentcheck()
print('W371 complete',len(entries)+3,'files;',len(entries),'manifest rows;',len(actual),'digest rows; manifest=',sha(D/'文件清单.json')); print('r4:',sha(D/r4));print('self review:',sha(D/'出图自审.json'));print('license zips:',[(z,sha(D/z)) for z in zips]); print('parent unchanged; B4/B5 pending; no publication')
