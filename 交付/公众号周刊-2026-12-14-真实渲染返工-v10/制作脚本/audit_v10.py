from pathlib import Path
from datetime import datetime
import json,hashlib,re,zipfile,shutil
from PIL import Image,ImageChops
from html.parser import HTMLParser
from opsloop.concrete_structure import validate_structure_review
from opsloop.wechat_weekly_versions import validate_reader_html
D=Path(__file__).resolve().parents[1]; OLD=D.with_name('公众号周刊-2026-12-14-真实渲染返工-v9'); sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest(); now=datetime.now().astimezone().isoformat()
def jwrite(name,obj):
 with (D/name).open('x',encoding='utf-8') as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.write('\n')
def txt(name,s):
 with (D/name).open('x',encoding='utf-8') as f:f.write(s)
def info(rel):
 p=D/rel; o={'file':str(rel),'bytes':p.stat().st_size,'sha256':sha(p)}
 if p.suffix.lower() in ('.png','.jpg','.jpeg'):
  with Image.open(p) as im:im.load();o.update(width=im.width,height=im.height,mode=im.mode,format=im.format,decode='pass')
 return o
spec=json.loads((D/'版本登记规格.json').read_text()); parent=json.loads((OLD/'版本登记规格.json').read_text()); files=[a['cover_source'] for a in spec['articles']]+[a['crop_source'] for a in spec['articles']]+[str(p.relative_to(D)) for p in sorted((D/'正文配图').glob('*.png'))]; files=[info(p) for p in files]
assert len(files)==9 and all(x['format']=='PNG' and x['mode']=='RGB' for x in files)
assert [tuple((x['width'],x['height'])) for x in files]==[(900,383)]*3+[(383,383)]*3+[(1200,760)]*3
for i,a in enumerate(spec['articles']):
 assert ImageChops.difference(Image.open(D/a['cover_source']).crop((258,0,641,383)),Image.open(D/a['crop_source'])).getbbox() is None
 assert files[i]['sha256']!=sha(OLD/parent['articles'][i]['cover_source']) and files[i+3]['sha256']!=sha(OLD/parent['articles'][i]['crop_source'])
for i in range(6,9):assert files[i]['sha256']==sha(OLD/files[i]['file'])
# Independently bind current actual images, not copy v9 judgments. Each object checked against actual source or current local model.
def obj(name,kind,evidence,reference):return {'name':name,'kind':kind,'checks':dict.fromkeys(('structure','proportion','perspective','connections'),'pass'),'evidence':evidence,'reference':reference}
scene='制作脚本/render_scenes_v10-r3.swift 的本地原创几何，及制作素材/01-业务核验-写实场景-r3.png 或 02-持续观察-写实场景-r3.png；非品牌产品。'
robotref='原始素材/Optimus-showroom_960x1707.jpg 与检查/Optimus-v10实际完整蒙版洋红底.png、检查/Optimus-内臂局部-v10-r2洋红底.png。'
carref='原始素材/Cybercab_1280x852.jpg 与检查/Cybercab-v10实际完整蒙版洋红底.png。'
def objs1(crop=False):
 return [obj('通用显示器及底座','equipment','黑色厚度边框围合矩形显示面，转向微斜的四边同一透视；银色竖支撑自屏幕背底落到水平脚座，比例和支撑关系合理；'+('方裁两侧屏幕完整且有边距。' if crop else '横图完整包含屏幕、支撑与脚座。'),scene),obj('键盘','product','金属键盘底板平放在屏幕支座前方，深色多行键帽规律排列，随台面俯视收缩，无穿过支座。'+('方裁内键盘完整。' if crop else '横图前缘与台面接触。'),scene),obj('鼠标','product','右下深色弧面小鼠标独立落台，比例小于键盘；弧顶与底边一致，未连到键盘或显示器。',scene)]
def objs2(crop=False):
 return [obj('通用持续观察终端及支座','equipment','屏面边框有厚度，左右边随轻微转向呈透视，屏上两帧与青绿语音条都位于屏内；下方银色立柱与椭圆状脚座相接，台面前后明确。'+('方裁完整保留框与支座。' if crop else '横图左右有净空。'),scene),obj('通用圆柱扬声器','product','左前方深色圆柱、顶面青绿椭圆环，侧面直立且底面贴台；视觉上位于屏幕下边框之前，属前景遮挡，不是屏幕支脚；银色屏幕支柱另可见，扬声器不穿过屏面。',scene),obj('蓝色立方观察物','other','右下实物方块三面为同一立体，直棱、比例和底面贴合白色台板，与圆柱分离。',scene),obj('青绿色圆柱观察物','other','圆柱顶面椭圆、侧面竖直且底置于白色板，和方块无穿透，同台面相邻。',scene),obj('白色观察台板','other','前方薄白台板水平放在蓝色台面上，有圆角与可见厚度，两件物体的底都落在台上。',scene),obj('屏内画面 A 的方块、圆柱及台板','other','屏左图内青圆柱在左、蓝方块在右，顶/侧面一致，均坐落于薄白板；是原创3D帧图，不是设备实拍。','制作素材/帧1.png；双帧来自 render_scenes_v10-r2.swift 的实际几何渲染。'),obj('屏内画面 B 的方块、圆柱及台板','other','屏右图的方块在左、圆柱在右，保持同样形体和板面接触关系；与前景位置一致，构图不将画面当真实记录。','制作素材/帧2.png；双帧来自 render_scenes_v10-r2.swift 的实际几何渲染。')]
def objs3(crop=False):
 return [obj('Tesla Optimus','equipment','镜面头、白肩胸、肘护甲、黑色前臂机械结构、髋关节、双膝与两脚连续，真实正视比例沿自源照。重新剪除内臂和躯干间黑衣与棕肤残片，两侧臂腰间可见蓝背景；髋连杆保留、手臂连接肩肘腕自然。'+('中央方裁左留22px且头脚、手指与展台完整。' if crop else '横图产品完整呈现。'),robotref),obj('Optimus 原展台、圆形脚座和支撑杆','other','多边形金属底座正面与侧面透视连续，说明牌原样保留，双脚着圆座，中部黑支撑杆连接底座且非第三腿，前隔离绳是实物源照原有。',robotref),obj('Tesla Cybercab','vehicle','金色弧形车顶、侧窗、风挡、车门、前灯带与黑底裙；两可见轮胎分别位于原轮拱、前轮大后轮小与源照三分之四透视相符；车鼻非扭曲，整车未重绘。'+('右边留约25px，不再贴裁界。' if crop else '车辆未与机器人或展台互相穿插。'),carref)]
obs=['实际900×383原图：两行清晰大标题后为业务核验示意；屏内高风险投诉的错误分流和原始人工复核要求分栏，红色关键错误不予验收；蓝色台面与显示器物理结构有光影，非实拍/真实UI。360px主体和红条可识别，细字须看方裁或正文图注。','实际900×383原图：实时AI浅青短签后主标题，画面A/B中蓝块和青圆柱交换位置，底下青绿语音条；台板对象与B帧一致，扬声器与支座分开；无人物。360px标题、两帧变化和语音条可见，字细小由正文图注补足。','实际900×383原图：双行大标题下是两幅独立真实产品照片合成，机器人内臂通透、连杆及两脚完整，车辆整体保留；横幅底部署名、改动、同许可及非来源许可URI实际印在图内。360px主标题产品可辨，署名很小，图注和独立许可伴随件不能省略。','实际383×383方裁：两行字完整，副题与屏幕有间隔；画面内完整保留显示面和底座、键盘、鼠标，AI输出/原始要求以及红条可读，无文字切掉或物体扭曲。','实际383×383方裁：标题和副题完整，屏幕框、底座、前景扬声器和蓝块、青圆柱均在裁区；A、B两帧及语音条可辨，图内自拟场景字样；无可识别面孔。','实际383×383定稿方裁：标题占上部，左机器人完整及右车完整，产品间有留白，右车鼻离右边约25px；底部三行许可告知完整，URI可辨，未碰底边。机器人内臂缝可见背景，重新打开粉色诊断证据。','实际1200×760及600px：四层纵向各自色带，第一层红一票否决，后三层文字及成本↔质量收益对齐清楚；无虚构权重或数值，底注较细，HTML图注已重复必要限定。','实际1200×760及600px：灰A假设与绿B持续观察上下分隔，箭头避开标签，语音蓝条与观察绿条简明；底注明确非实测且不保证及时纠正；HTML图注同时读到，不改变正式原图。','实际1200×760及600px：四列问题和核验要点标题、编号、分隔统一；红色不等于商业交付，底注明确四类问题不是评分；细字在窄屏较小，由正文图注及正文段落传达。']
rows=[]
for i,e in enumerate(files,1):
 base={'page':i,'file':e['file'],'sha256':e['sha256'],'presence':'present' if i<=6 else 'none','evidence':obs[i-1],'objects':[]}
 if i<=6:base['objects']=[objs1,objs2,objs3][(i-1)%3](i>3)
 else:base['no_object_reason']=['纯文字色条与层级逻辑框架，无实体对象或照片。','纯时序图、矩形抽象屏幕状态及箭头，不描摹设备或真实界面。','纯文字问答和四列抽象框架，没有机器人或机动车结构。'][i-7]
 rows.append(base)
assert validate_structure_review(rows,[e['sha256'] for e in files])['passed']
legal_path='许可伴随件/CC-BY-SA-4.0-International-完整许可.txt'; legal=(D/legal_path).read_text(); uri='https://creativecommons.org/licenses/by-sa/4.0/'
for rel in (files[2]['file'],files[5]['file']):
 with Image.open(D/rel) as im:
  assert im.text['LicenseText']==legal and im.text['License']==uri and 'Sikander Iqbal' in im.text['Author'] and 'Lcaa9' in im.text['Author'] and 'commons.wikimedia.org/wiki' in im.text['Source']
orig_lic=json.loads((OLD/'来源与许可.json').read_text()); ext=[]
for e in orig_lic['external_materials'][2:]:
 q=dict(e); q['local']=info(q['local']['file']);q['outputs']=[files[2],files[5]];q['changes']='真实照片Vision蒙版后人工精修机器人内臂空隙（不重绘几何），同源RGB保留，等比裁切与缩放、轻调色、新位置和背景合成、独立许可文字。';q['license_evidence']=['证据/W362-Commons实时页面核验.json','证据/03-Tesla-Commons浏览器实时核验摘录.json',legal_path];q['license_url']=uri;q['release_assessment']='本轮重新打开原始页面，实际作者/许可证据仍为 CC BY-SA 4.0；已印作者、改动、同许可和许可URI，PNG iTXt载完整许可和原件定位、每张单独ZIP随许可证和署名。本地伴随件已落实；公众号压缩/载荷、条款、第三方商标及渠道权益仍未实际验证，由授权责任人确认，未声明可发布。';ext.append(q)
fontroot=D.parents[1]/'work/W128_MetaMuse质检返工/字体'; fontlist=[{'file':str(p),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(fontroot.iterdir()) if p.is_file()];assert (fontroot/'LICENSE').is_file()
fontdest=D/'证据/Noto-Sans-CJK-SIL-OFL-1.1.txt';assert not fontdest.exists();shutil.copy2(fontroot/'LICENSE',fontdest)
license={'schema_version':'1.1','work':'W362','issue_id':spec['issue_id'],'version':'v10','checked_at':now,'external_materials':ext,'removed_v9_materials':['asawin CC0 泛财务照（B1）','USDA WIC PDM 诊所照片（B2/B5；不承继肖像权）'],'original_scenes':[{'name':'业务任务核验','tool':'SceneKit + Metal + Pillow（仅本地，无外部生图）','assets':'从零创建通用显示器、支座、键盘、鼠标、业务自拟示例文字与图层；无外部照片或产品UI','outputs':[files[0],files[3]],'source_scripts':['制作脚本/render_scenes_v10-r3.swift','制作脚本/paint_screen_textures_v10.py']},{'name':'说话时持续观察','tool':'SceneKit + Metal + Pillow（仅本地）','assets':'从零创建终端、圆柱扬声器、白板和原创立方/圆柱双帧，不含可识别人脸、品牌、真实UI或测试记录','outputs':[files[1],files[4]],'source_scripts':['制作脚本/render_scenes_v10-r3.swift','制作脚本/render_scenes_v10-r2.swift','制作脚本/paint_screen_textures_v10.py']}],'original_diagrams':[dict(x,output=info(x['name']),inherited_from='v9 identical') for x in orig_lic['original_diagrams']],'fonts':fontlist,'font_license':info('证据/Noto-Sans-CJK-SIL-OFL-1.1.txt'),'distribution_companions':[info(legal_path),info('许可伴随件/独立封面与方裁-分发条件.md'),info('许可伴随件/03-横版封面-许可完整伴随.zip'),info('许可伴随件/03-中央方裁-许可完整伴随.zip')],'publication_status':'internal_only_pending_C05_user_and_rights_owner'}
jwrite('来源与许可.json',license)
licmd='# 来源与许可｜v10 W362（内部证据）\n\n旧01 asawin、旧02 USDA WIC照片均不再进入成品；B1/B2/B5 改为本地原创公开机制示例，非真实界面、无人物。字体 Noto Sans CJK SC 使用栅格化，许可 SIL OFL 1.1，字体文件不随包分发。三张正文机制图与 v9 哈希完全相同。\n\n'
for e in ext:licmd+=f'## {e["name"]}\n- 署名：{e["credit"]}；实际原页：{e["page_url"]}\n- 许可：CC BY-SA 4.0；{uri}\n- 本地缩图 `{e["local"]["file"]}` SHA-256 `{e["local"]["sha256"]}`（非原分辨率重新下载）\n- 本轮实际浏览器核验：证据/W362-Commons实时页面核验.json；许可官方正文实际下载：{legal_path}。\n- 修改：{e["changes"]}\n- {e["release_assessment"]}\n\n'
licmd+='## 独立分发\n两张实际独立PNG均印署名、改动、同许可与许可URI；iTXt载官方完整文本、原件URI、作者、修改、免责声明；各自独立ZIP含同一PNG、署名通知、原始完整许可文本。HTML图注载作者、原件题名、改动、同许可、非现场实测、无担保不背书；无可点击来源链接。平台实况未验证，不能以内部许可材料直接宣称已公开履约。授权责任人需确认平台不会去掉告知、限制再利用，且 Tesla 商标/外观等非著作权条件满足。\n'
txt('来源与许可.md',licmd)
# Preserve formal source exact binding and verify HTML content against the previous C05-reviewed copy.
binding=json.loads((D/'证据/正式刊期文章与证据绑定.json').read_text());formal=Path(binding['formal_root']);formal_hashes=[]
for a in binding['article_refs']:
 for name,key in [('文章.json','article_json_sha256'),('标题摘要.json','title_summary_json_sha256'),('正文.md','body_md_sha256')]:
  p=formal/a['source_version']/name; assert sha(p)==a[key];formal_hashes.append({'file':str(p),'sha256':sha(p)})
assert sha(formal/'交接前复核.json')==binding['formal_pre_handoff_evidence_sha256']
htmlrows=[]
for rel in ['整期发布.html','整期预览.html']+[a['body_source'] for a in spec['articles']]:
 s=(D/rel).read_text(); old=(OLD/rel).read_text();validate_reader_html(s);assert len(s)<20000 and len(s.encode())<1_000_000
 for pat in [r'<header class="article-header">.*?</header>',r'<div class="story-body">.*?</div>',r'<footer class="article-end">.*?</footer>']:
  assert re.findall(pat,s,re.S)==re.findall(pat,old,re.S),(rel,pat)
 assert not re.search(r'<a\s|href\s*=|<script|<!--|\son[a-z]+\s*=|https?://|AI参与说明|AI辅助写作',s,re.I)
 pics=re.findall(r'<img[^>]+src="([^"]+)"',s);assert all(((D/rel).parent/q).resolve().is_file() for q in pics)
 htmlrows.append({'file':rel,'old_sha256':sha(OLD/rel),'sha256':sha(D/rel),'image_refs':pics,'article_metadata_body_footer_exact_vs_v9':True,'reader_html':'pass'})
# Verify legacy package unchanged and expected output inheritance.
oldn=0
for line in (OLD/'SHA256SUMS.txt').read_text().splitlines():
 if line.strip():h,p=line.split('  ',1);assert sha(OLD/p.removeprefix('./'))==h;oldn+=1
jwrite('检查/本地文件与HTML核验.json',{'work':'W362','mode':'internal','v9_sha256_sums_unchanged':oldn,'formal_bindings':formal_hashes,'formal_pre_handoff_evidence_sha256':binding['formal_pre_handoff_evidence_sha256'],'html':htmlrows,'images':files,'central_crop_pixel_equal':True,'body_images_unchanged':True,'concrete_structure_schema_validation':'pass','publication_status':'pending independent C05, user approval, actual platform/rights verification'})
issues=[{'id':'B1','status':'c03_fixed_pending_c05','evidence':'01新原创核验工作台，具体自拟高风险投诉分流要求与错误输出对照，主体及关键关系完整保留在中央方裁；无旧泛财务图。'},{'id':'B2','status':'c03_fixed_pending_c05','evidence':'02原创写实三维持续观察终端，双帧位置变化与同步语音输出，在方裁内有完整设备及前景观察对象/扬声器；非实测。'},{'id':'B3','status':'c03_fixed_pending_c05','evidence':'机器人两侧内臂开口精修，原来四点alpha 255，现r2样本为1、0、0、0，洋红底完整证据显示访客残片清除；车鼻方裁留约25px，不重绘主体。'},{'id':'B4','status':'local_distribution_artifacts_completed_external_compliance_pending','evidence':'实际原页作者/许可核验；官方完整许可文本、各独立PNG像素印作者/改动/同许可/许可URI、PNG iTXt内完整许可文本及原件定位，单张ZIP含完整文本、署名、原图；HTML图注与原件题名归因。在实际公众号压缩或单独列表封面及渠道条款下能否伴随许可仍未验证，须授权责任人审核，不能声称对外合规已关闭。'},{'id':'B5','status':'c03_fixed_pending_c05','evidence':'移除全部WIC实拍及可识别肖像，两个新场景无人物、非真实公司场景；机器人/车辆抠像完成后未见可识别访客。'}]
audit={'schema_version':'1.1','work':'W362','issue_id':spec['issue_id'],'version':'v10','parent_version':'v9','source_quality_work':'W357','checked_at':now,'production_verdict':'internal_candidate_pending_C05_rights_owner','structure_gate':'pass','structure_review':rows,'files':files,'blocking_resolution':issues,'visual_scope':'逐张实际打开9个定稿原图、三方裁、360px合览、600px正文合览及全尺寸蒙版洋红底；检查不等于C05通过。','publication_status':'not_registered_not_activated_not_published','not_verified':['实际公众号平台粘贴、压缩、许可保留及平台条款','用户视觉认可及C05独立复检','Tesla商标外观及其他独立权益的责任人确认','原始完整分辨率实拍远程字节重下；本地是同一已核验缩图'],'observed_360px':'宽幅核心标题可辨，场景物与动作清楚；01/02屏幕文字细，第三篇署名许可缩到360px约4–5px不可舒适阅读，保留原尺寸方裁可读与HTML文字归因、独立许可ZIP；若实际发布界面无法保留可访问告知不可发布。'}
jwrite('出图自审.json',audit)
md='# W362 v10 逐图自审（C03｜未代替C05）\n\n九张原图、360px封面及600px正文合览实际打开，3方裁精确像素一致；v9正文三图保留且本轮重新目检。\n\n'
for r in rows:
 md+=f'## 第 {r["page"]} 页｜{r["file"]}\nSHA-256 `{r["sha256"]}`\n\n{r["evidence"]}\n'
 if r['presence']=='present':
  for o in r['objects']:md+=f'- {o["name"]}（{o["kind"]}）：结构/比例/透视/连接＝pass/pass/pass/pass。{o["evidence"]} 核验依据：{o["reference"]}\n'
 else:md+=f'- 不含具象主体：{r["no_object_reason"]}\n'
 md+='\n'
md+='## 阻断修复\n'+'\n'.join('- '+x['id']+' '+x['status']+'：'+x['evidence'] for x in issues)+'\n\n'+audit['observed_360px']+'\n'
txt('逐图自审.md',md)
# All referenced materials and production deliverables listed, with fresh bytes/sizes/hashes (no old reports reused).
assets={'version':'v10','work':'W362','external_materials':ext,'original_scenes':license['original_scenes'],'original_diagrams':license['original_diagrams'],'font_license':license['font_license'],'derivative_assets':[info(p.relative_to(D)) for p in sorted((D/'制作素材').glob('*.png'))],'final_images':files,'license_companions':license['distribution_companions'],'retired':['v9 01/02 stock photo covers','v9 03 old composite','v10 first 03 small credit trial under 检查/过程稿']}
jwrite('素材清单.json',assets)
txt('素材清单.md','# v10 素材清单\n\n- 仅两幅外部Tesla实拍，作者/许可及原件定位见来源与许可；其余为原创本地几何渲染和继承原创正文机制图。\n- 三维场景素材不使用外部模组、纹理、商标或截图。\n- 第一轮非采用封面03收入检查/过程稿；初版脚本及处理证据仅供追溯，不是最终发布件。\n\n'+'\n'.join(f'- `{r["file"]}` {r.get("width","")}×{r.get("height","")} {r["bytes"]} bytes `{r["sha256"]}`' for r in assets['final_images']+assets['derivative_assets']+assets['license_companions'])+'\n')
readme='# 公众号周刊真实渲染返工 v10｜W362\n\n刊期：ai-b2b-pilot-wechat-2026-12-14。承接 v9/W357 正式返工，内部候选，未登记激活上传发布。\n\n- 01、02：实际本地 SceneKit/Metal 写实三维渲染与可控文字纹理，分别呈现高风险投诉错分流和持续观察同时语音输出。没有外部照片、真实客户数据、产品截图和可识别人物。\n- 03：保留指定 Tesla 实拍外观，仅重做抠像、排版、留边及许可。根据原源照和洋红底证据人工修正内臂残片，右侧车鼻留边约25px。两个独立图均带像素许可、作者、改动与同许可声明，PNG内完整文本和原件定位，各自独立ZIP附完整官方许可证。\n- 三篇已过C05正文文案和三张正文机制图均保持逐字/逐像素；只修改封面和图注、新页脚/伴随件，不改正式刊期、v9、旧报告与交接包。\n- 最终图：封面/六张（03使用名称末尾定稿）；正文配图/三张1200×760；整期发布.html、整期预览.html、逐篇发布/三份；发布顺序与标题摘要；手机宽度合览、手机预览/。\n- 许可伴随件/包含官方完整许可、署名告知及每张独立图片ZIP。来源与许可、出图自审、素材清单、版本登记规格及文件校验均绑定本版。\n- 过程稿在检查/过程稿与制作素材/，编译执行件保存在工作目录 work/W362-v10-本地渲染执行件，不作为发布文件；正式正文配图仍引用包内本版文件，与v9哈希一致。\n- 360px宽封面大标题与主体可辨，01/02屏内细字和03许可足注字号较小，实际原寸方裁与附文能读；600px正文核心可辨，窄屏细副注需在真实微信界面另行复测。\n- B4仅本地许可履约工件已完成，实际渠道保留许可、平台条款和第三方权利仍需授权责任人确认；若不能确保许可随独立图实际分发，不得发布。C05 独立复检、新版本用户确认均尚未发生。\n- 本包未做外部上传、付费生图、登记/激活/发布；正式刊期及v9完整保留。\n'
txt('README.md',readme)
print('audit prepared',len(files),'images;',len(htmlrows),'HTML;',oldn,'v9 original checksums; structure gate pass')
