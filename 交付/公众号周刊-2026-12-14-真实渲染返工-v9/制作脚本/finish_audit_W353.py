#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""W353 completion: preserve existing artwork, write evidence and checks only.

The visual observations are authored by C03 after opening the nine actual PNGs.
Machine verification is separate, and is not an independent quality verdict.
All writes are exclusive; rerunning cannot overwrite the completed records.
"""
from pathlib import Path
from datetime import datetime
from hashlib import sha256, sha1
from html.parser import HTMLParser
import json, re, sys
from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
WS = ROOT.parents[1]
sys.path.insert(0, str(WS))
from opsloop.wechat_weekly_versions import validate_reader_html

ISSUE = 'ai-b2b-pilot-wechat-2026-12-14'
FORMAL = Path.home()/'Library/Application Support/ContentWechatWeekly/data/wechat-weekly/issues'/ISSUE
V4 = WS/'work/wechat-2026-12-14-cover-rework-v4'
INPUT = WS/'work/wechat-2026-12-14-visual-rework-v9-input'
BACKUP = WS/'work/wechat-2026-12-14-visual-rework-v9-backup-1702'
NOW = datetime.now().astimezone().isoformat(timespec='seconds')

def dump(path, value):
    with (ROOT/path).open('x', encoding='utf-8') as out:
        json.dump(value, out, ensure_ascii=False, indent=2); out.write('\n')

def text(path, value):
    with (ROOT/path).open('x', encoding='utf-8') as out: out.write(value.rstrip()+'\n')

def h(p): return sha256(p.read_bytes()).hexdigest()

def info(path):
    p = ROOT/path
    d = {'file':str(path), 'bytes':p.stat().st_size, 'sha256':h(p)}
    if p.suffix.lower() in ('.jpg','.jpeg','.png'):
        with Image.open(p) as im:
            im.verify()
        with Image.open(p) as im:
            im.load(); d.update(width=im.width,height=im.height,mode=im.mode,format=im.format,decode='pass')
    return d

def check(condition, message):
    if not condition: raise ValueError(message)

ORDER = json.loads((ROOT/'发布顺序与标题摘要.json').read_text())
ARTS=ORDER['articles']
F = [json.loads((FORMAL/f'article-0{i}-v1/文章.json').read_text()) for i in range(1,4)]
META = [json.loads((FORMAL/f'article-0{i}-v1/标题摘要.json').read_text()) for i in range(1,4)]

class CheckHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.images=[]; self.forbidden=[]; self.stories=[]; self.story=None; self.capture=None; self.buffer=[]
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag in ('a','script','iframe','object','embed','link','form') or 'href' in a or any(k.startswith('on') for k in a): self.forbidden.append((tag, a))
        if tag=='img': self.images.append(a.get('src'))
        if tag=='article': self.story={'order':int(a['data-publish-order']), 'title':None, 'summary':None, 'author':None, 'sections':[]}; self.stories.append(self.story)
        if self.story is not None:
            if tag in ('h1','h2') or (tag=='p' and a.get('class') in ('summary','byline')) or (tag=='p' and a.get('class') not in ('attribution','kicker')):
                self.capture=tag; self.buffer=[]; self.cls=a.get('class')
    def handle_data(self, data):
        if self.capture: self.buffer.append(data)
    def handle_endtag(self, tag):
        if self.capture==tag and self.story is not None:
            s=''.join(self.buffer)
            if tag=='h1': self.story['title']=s
            elif tag=='h2': self.story['sections'].append({'heading':s,'text':None})
            elif self.cls=='summary': self.story['summary']=s
            elif self.cls=='byline': self.story['author']=s
            elif self.story['sections']: self.story['sections'][-1]['text']=s
            self.capture=None
        if tag=='article': self.story=None

def verify_files():
    rows=[]
    for a in ARTS:
        cover,crop,body=map(info,[a['cover'],a['cover_square'],a['inline_figure']])
        check((cover['width'],cover['height'],cover['mode'],cover['format'])==(900,383,'RGB','PNG'), 'cover spec')
        check((crop['width'],crop['height'],crop['mode'],crop['format'])==(383,383,'RGB','PNG'), 'square spec')
        check((body['width'],body['height'],body['mode'],body['format'])==(1200,760,'RGB','PNG'), 'body spec')
        with Image.open(ROOT/a['cover']) as c,Image.open(ROOT/a['cover_square']) as s:
            check(ImageChops.difference(c.crop((258,0,641,383)),s).getbbox() is None,'crop mismatch')
        rows.append({'order':a['order'],'cover':cover,'crop':crop,'crop_box':[258,0,641,383],'crop_pixel_equal':True,'body':body})
    html_rows=[]
    for rel,expected in [(a['publish_html'],[i]) for i,a in enumerate(ARTS)]+[('整期发布.html',list(range(3))),('整期预览.html',list(range(3)))]:
        p=ROOT/rel; s=p.read_text(); visible=validate_reader_html(s)
        q=CheckHTML(); q.feed(s); q.close()
        check(not q.forbidden and not re.search(r'https?://|<\s*a\b|\bhref\s*=',s,re.I),f'forbidden markup {rel}')
        check(len(q.stories)==len(expected),f'story count {rel}')
        check(len(s)<20000 and p.stat().st_size<1_000_000,f'HTML size {rel}')
        for story,i in zip(q.stories,expected):
            a=F[i]; m=META[i]; order=ARTS[i]
            check(story['order']==i+1==m['publish_order']==order['order'],f'order {rel}')
            for key in ('title','summary','author'):
                check(story[key]==a[key]==m[key]==order[key],f'formal meta {rel} {key}')
            check(story['sections']==[{k:p[k] for k in ('heading','text')} for p in a['paragraphs']],f'formal body {rel}')
        paths=[]
        for src in q.images:
            check(src and not Path(src).is_absolute() and '://' not in src,f'nonlocal src {rel}')
            path=(p.parent/src).resolve(); check(path.is_relative_to(ROOT.resolve()) and path.is_file(),f'bad src {rel}')
            paths.append(str(path.relative_to(ROOT)))
        check(paths==[path for i in expected for path in (ARTS[i]['cover'],ARTS[i]['inline_figure'])],f'images incorrect {rel}')
        check('资料归因：' in visible, f'missing attribution {rel}')
        html_rows.append({**info(rel),'characters':len(s),'orders':[i+1 for i in expected],'formal_title_summary_author_body_exact':True,'reader_html_validator':'pass','no_url_link_source_heading_ai_notice':'pass','local_images':paths,'local_image_count':len(paths),'rendered_browser_layout':'not_verified_in_W353'})
    for i,a in enumerate(ARTS):
        check(a['position']==META[i]['position'] and a['role']==META[i]['role'],'position/role')
    return rows,html_rows

def permission_evidence():
    raw=V4/'授权原件/三件素材-Commons实时核验.json'
    prev=json.loads(raw.read_text())
    pages=[p for p in prev['query']['pages'] if ('Journey-achievement' in p['title'] or 'WIC, Seattle' in p['title'])]
    check(len(pages)==2,'missing prior evidence')
    dump('证据/01-02-Commons已核验原始元数据.json',{'record_type':'subset_of_actual_prior_api_response','source_path':str(raw),'source_sha256':h(raw),'captured_on':'2026-12-21 (v4)','query':{'pages':pages}})
    flickr=V4/'授权原件/02-wic-flickr-original-page.html'
    s=flickr.read_text()
    snippets={}
    for key,pattern in [('public_domain_mark',r'https?[^"\s<>]*creativecommons\.org/publicdomain/mark/1\.0/[^"\s<>]*'),('agency',r'U\.S\. Department of Agriculture'),('description',r'WIC staff member with headset looks at computer screen in WIC clinic in Seattle, WA')]:
        m=re.search(pattern,s,re.I); check(m is not None,f'Flickr evidence missing {key}'); snippets[key]=s[max(0,m.start()-80):min(len(s),m.end()+80)]
    dump('证据/02-USDA-Flickr核验摘录.json',{'record_type':'excerpt_from_saved_public_page','original_page':'https://www.flickr.com/photos/usdagov/54294330137','saved_source_path':str(flickr),'saved_source_sha256':h(flickr),'excerpts':snippets})
    tesla=[
        {'name':'Tesla Optimus','file':'原始素材/Optimus-showroom_960x1707.jpg','input_file':'Tesla-Optimus-showroom.jpg','input_author':'Solomon203','input_license':'CC BY-SA 4.0','page_title':'File:Optimus bot at Tesla showroom - 20251118 - 01.jpg','page_url':'https://commons.wikimedia.org/wiki/File:Optimus_bot_at_Tesla_showroom_-_20251118_-_01.jpg','original_url':'https://upload.wikimedia.org/wikipedia/commons/4/46/Optimus_bot_at_Tesla_showroom_-_20251118_-_01.jpg','author':'Sikander','credit':'Sikander Iqbal','license':'CC BY-SA 4.0','license_url':'https://creativecommons.org/licenses/by-sa/4.0/deed.en','date':'18 November 2025, 18:49:33','description':'Optimus bot at Tesla showroom','original_dimensions':[2268,4032],'original_page_sha1':'6021a8f40ab540638574ee0fed085a6a25f3c1da','camera':'Google Pixel 7 Pro','observed_at':'2026-12-21 16:17–16:47 +08:00, W352 browser observation; later page reopened 16:46','evidence':'Summary: Source Own work; Author Sikander; Licensing: Attribution-Share Alike 4.0 International; Attribution: Sikander Iqbal; You are free to share and remix; conditions attribution, link to license, indicate changes, share alike and no endorsement. Page lists a 960 × 1707 derivative.','correction':'输入作者 Solomon203 错误；采用实际页要求署名 Sikander Iqbal。'},
        {'name':'Tesla Cybercab','file':'原始素材/Cybercab_1280x852.jpg','input_file':'Tesla-Cybercab.jpg','input_author':'Kogamuka','input_license':'CC BY-SA 3.0','page_title':'File:Tesla Cybercab Front Three-Quarter.jpg','page_url':'https://commons.wikimedia.org/wiki/File:Tesla_Cybercab_Front_Three-Quarter.jpg','original_url':'https://upload.wikimedia.org/wikipedia/commons/c/c3/Tesla_Cybercab_Front_Three-Quarter.jpg','author':'Lcaa9','credit':'Lcaa9','license':'CC BY-SA 4.0','license_url':'https://creativecommons.org/licenses/by-sa/4.0/deed.en','date':'5 December 2026, 18:17:54','description':'Tesla Cybercab','original_dimensions':[4592,3056],'camera':'SONY NEX-5','observed_at':'2026-12-21 16:19 +08:00, W352 browser_open, archived part 9 #3353','evidence':'Summary: Source Own work; Author Lcaa9; Licensing: Attribution-Share Alike 4.0 International; You are free to share and remix; attribution, link to license, identify changes, share alike and no endorsement; file history current 12 December 2026 by Lcaa9.','correction':'输入作者 Kogamuka、CC BY-SA 3.0 均与页面不符；采用 Lcaa9 / CC BY-SA 4.0。'}]
    original_input=json.loads((INPUT/'参考素材清单.json').read_text())
    for t,orig in zip(tesla,original_input):
        t['local']=info(t['file']); t['input_sha256']=orig['sha256']; check(t['local']['sha256']==orig['sha256'],'Tesla local source sha mismatch')
        check(h(INPUT/t['input_file'])==t['local']['sha256'],'input file differs')
        t['local_is_resized_reference_not_full_original']=True
        t['visual_match_to_page_and_source']='原实图与页面主体/文件题名一致；本地输入哈希与参考清单/实际文件一致；完整原始分辨率文件未重新下载验证。'
    dump('证据/03-Tesla-Commons浏览器实时核验摘录.json',{'record_type':'C03 transcription of actual browser snapshots, not raw API response','date':'2026-12-21','records':tesla,'warning':'curl API未成功；本记录来自实际打开 Commons 页面，与输入清单冲突以页面为准。'})
    materials=[]
    prev_meta=json.loads((V4/'素材来源与许可.json').read_text())['素材']
    for i,(x,file) in enumerate(zip(prev_meta[:2],['原始素材/01-asawin-CC0-original.jpg','原始素材/02-usda-wic-PDM-original.jpg'])):
        local=info(file); check(local['sha256']==x['原件']['SHA-256'],'licensed photo hash')
        page=next(p for p in pages if p['imageinfo'][0]['descriptionurl']==x['原始页面'])
        check(sha1((ROOT/file).read_bytes()).hexdigest()==page['imageinfo'][0]['sha1'],'Commons original SHA1 mismatch')
        materials.append({'name':x['主题'],'author':x['原作者'],'page_url':x['原始页面'],'publisher_original_page':x.get('原始发布页',x.get('Credit')),'original_file_url':x['原始文件地址'],'license':x['许可'],'license_url':x['许可地址'],'license_evidence':['证据/01-02-Commons已核验原始元数据.json']+(['证据/02-USDA-Flickr核验摘录.json'] if i==1 else []),'local':local,'commons_original_sha1':page['imageinfo'][0]['sha1'],'source_reverified':'v4 真实核验原件，与本地 SHA-1/SHA-256 一致；W353 未重拉远程原件','changes':'等比裁切、缩放、克制冷色调色、文字图层（01：深海军蓝标题区；02：羽化暗角）','not_a_reported_scene':True,'attribution_required':False,'release_assessment':('CC0 公开领域贡献可改编、商用；API Copyrighted=True 但明确 UsageTerms=CC0、AttributionRequired=false；不等于获得肖像、商标等独立权利。' if i==0 else '美国联邦政府职务作品，Commons 公有领域/Flickr PDM 标记，版权层面可使用、改编；照片可识别人脸，未发现肖像授权，限非背书的编辑用途，实际渠道权益仍需核对。'),'outputs':[info(ARTS[i]['cover']),info(ARTS[i]['cover_square'])]})
    for t in tesla:
        materials.append({k:t[k] for k in ('name','author','credit','page_title','page_url','original_url','license','license_url','local','correction','visual_match_to_page_and_source')}|{'license_evidence':['证据/03-Tesla-Commons浏览器实时核验摘录.json'],'changes':'Vision 前景蒙版、抠像（Optimus 展台保留）、等比缩放、轻度调色、原创虚拟摄影棚背景与接触阴影、两张独立实拍合成；未重绘产品几何。','outputs':[info(ARTS[2]['cover']),info(ARTS[2]['cover_square'])],'derivative_license':'CC BY-SA 4.0','release_assessment':'许可允许商业使用和改编，但分发时需署名、说明修改、附许可文本或链接、同许可提供改编图且不得暗示背书；目前 HTML 有作者、改动、许可名与同许可声明，但无许可文本或链接，故发布履约仍未证实。Tesla 商标/外观与其他第三方权利并非 CC 许可所授。'})
    body_materials=[]
    for a in ARTS:
        body_materials.append({'name':a['inline_figure'],'kind':'本地原创机制示意','external_image':False,'tool':'Pillow / NumPy 本地绘制；Noto Sans CJK SC 字体栅格化','output':info(a['inline_figure']),'rights':'C03 本地原创排版/抽象图示；未使用外部照片或真实产品UI。字体文件未随包分发；字体许可文件及发布渠道合规性由项目既有资产记录核验。'})
    data={'schema_version':'1.1','work':'W353','issue_id':ISSUE,'version':'v9','checked_at':NOW,'external_materials':materials,'original_diagrams':body_materials,'status':'source_licenses_identified_public_release_conditions_pending','blocking_condition':'CC BY-SA 4.0 改编图对外传播须满足有效许可文本/链接及署名同许可条件；当前不得出现可见来源URL/链接，尚未落实对外许可文本或其他合规呈现方式。02 可识别人脸的公有领域著作权不排除其他权益；不作为已获肖像授权。','reader_visible':'仅非链接机构归因、署名、许可名、改动说明与事实限定；内部记录保留 URL。'}
    dump('来源与许可.json',data)
    lines=['# 来源与许可｜v9（内部证据）','','W353；以下链接仅用于内部核对，不是发布正文。','']
    for m in materials:
        lines.extend([f"## {m['name']}",f"- 作者／署名：{m['author']}"+(f"／{m['credit']}" if m.get('credit') else ''),f"- 原始页面：{m['page_url']}",f"- 许可：{m['license']}；许可文本入口：{m['license_url']}",f"- 本地素材：{m['local']['file']}；SHA-256 `{m['local']['sha256']}`",f"- 改动：{m['changes']}",f"- 核验：{m['release_assessment']}"])
        if m.get('correction'): lines.append('- 纠正输入：'+m['correction'])
        lines.extend(['- 证据：'+ '；'.join(m['license_evidence']),''])
    lines += ['## 对外分发的未决条件','',data['blocking_condition'],'第三篇完整署名建议（非链接版，已在图注安排作者与改动）：Optimus：Sikander Iqbal；Cybercab：Lcaa9；两张原件均来自 Wikimedia Commons；CC BY-SA 4.0，裁切、调色、抠像、合成；本改编图采用同一许可。若独立传播封面或方裁，必须让对应署名、改动说明与许可条件伴随图像；仅内部记录不足以证明对外履约。不得把产品展陈照片解释成实际路测、量产或交付。','','三张正文图是原创关系、机制和四维问题示意，无外部照片及真实产品界面。']
    text('来源与许可.md','\n'.join(lines))
    dump('素材清单.json',{'schema_version':'1.0','issue_id':ISSUE,'work':'W353','external_materials':materials,'original_diagrams':body_materials,'intermediate_assets':[info(p.relative_to(ROOT)) for p in sorted((ROOT/'制作素材').rglob('*.png'))]})
    return data

def obj(name,kind,evidence,reference):
    return {'name':name,'kind':kind,'checks':{'structure':'pass','proportion':'pass','perspective':'pass','connections':'pass'},'evidence':evidence,'reference':reference,'scope':'仅画面可见部分；被自然裁切的区域不从像素推断其形态。'}

def visual_audit():
    r1='原始素材/01-asawin-CC0-original.jpg；实际打开真实手持笔摄影。'; r2='原始素材/02-usda-wic-PDM-original.jpg；实际打开 USDA 真实办公摄影。'; rr='原始素材/Optimus-showroom_960x1707.jpg；Commons 真实 Tesla 展示机器人，正面。'; rc='原始素材/Cybercab_1280x852.jpg；Commons 真实 Tesla 展示车辆左前 3/4 视图。'
    observations=[
      (ARTS[0]['cover'],'封面01 横版', '上方深海军蓝、白色两行主标题和浅蓝副题；标题同左缘，照片在下方，文字与手部不重叠，先读验收再看实景。','360px 主标题清楚，副题细小；手、笔与报表可见，但画面仍属于纸质财务式核阅隐喻，并非 AI 业务验收真实工作流。', [obj('持笔手及前臂','human','可见拇指与食指/中指自然夹握笔杆，手掌与腕部连续接前臂及袖口，指节无错连；手、笔在近处，前臂向右上延展，比例和前后关系与原片相同。',r1),obj('金属笔与纸面','object','笔杆笔尖轴线连续，手指在笔杆前后包握；笔尖接近下缘纸面，未漂浮或穿透，报表与桌面斜线保持原片透视。',r1),obj('桌面、窗框及局部文件','scene','窗框横向延伸、文件叠放于桌面，右侧身体被自然裁边；无额外几何生成或错误连接。',r1)],'needs_revision','主题贴合度有限：仍是用户此前指出的报表/握笔语义；非直接 AI 应用验收。'),
      (ARTS[0]['cover_square'],'封面01 方裁','主标题、副题均完整；照片由下部进入，手掌和笔杆保留，左侧指尖与笔尖被边框自然裁掉，尚能读作核阅。','原寸方裁主标题清楚，副题可读；不能作为无遮挡完整手势，图本身仍偏普通审表。',[obj('员工作业的手腕与持笔手可见部分','human','可见食指/拇指夹握、手掌与腕部到袖口连贯，指尖在左边缘自然离画，并非额外或畸形手指；前臂斜向与实图一致。',r1),obj('笔杆、纸面与窗框可见部分','object','笔杆斜向连续、握持自然；笔尖在左下边界之外，纸面及窗台原始透视未发生拉伸，裁切不等于部件缺失。',r1)],'needs_revision','方裁裁掉笔尖/部分手指，主题仅靠标题和可见动作，非完整审阅场景。'),
      (ARTS[1]['cover'],'封面02 横版','照片满幅，文字在偏左暗区，右侧人物朝左看显示器；标题与眼睛隔开，话筒斜向嘴边不遮主标题；屏幕不带可读客户资料。','360px 双行短标题清楚，副题较细；可读眼睛、耳麦和屏幕，静态闭口不证明在说话或同时感知。',[obj('WIC工作人员侧脸','human','可见眼睑、鼻梁、嘴唇与下颌自然侧视轮廓，耳麦覆盖耳部；眼睛朝左屏幕、肤色和发际线自然，颈部与头部连贯，未造面部或变形。',r2),obj('头戴式耳麦及话筒','device','头梁在头顶部延伸至圆形耳罩，麦杆从耳罩斜向嘴旁，末端完整且未刺入鼻口；耳罩圆形受视角影响、比例与实图一致。',r2),obj('显示器及背景办公环境','device','左下屏幕边框矩形、失焦画面连贯，显示器与人物保持前后关系；柜体/墙面不见错接，显示器底部在画布外。',r2)],'needs_revision','仍是 WIC 诊所日常办公照，不是当代实时 AI 视觉交互画面；主标题弥补了静态照片语义。'),
      (ARTS[1]['cover_square'],'封面02 方裁','标题完整、屏幕保留，面部位于最右边缘；眼睛、鼻口轮廓与麦杆末端可辨，但耳罩已出画。','383px 原寸和手机合览能读标题和眼睛对屏幕的朝向，完整耳麦不在方裁，观察—发声关系比横幅弱。',[obj('工作人员可见侧脸','human','眼睑、鼻尖、嘴唇、下颌呈原片同一侧脸轮廓；头部右侧被边界自然裁掉，未拉伸，脸部比例与横图精确裁切一致。',r2),obj('耳麦麦杆可见部分','device','麦杆末端在嘴旁，向右上延伸出画，没有错误断裂或穿脸；耳罩及头梁在裁区外，完整连接可在同版横图及原片核对，方图不推断不可见部分。',r2),obj('失焦电脑显示器可见部分','device','上边框与屏幕右缘仍是正常平直透视，人在右、屏幕在左；下框出画，无异常变形。',r2)],'needs_revision','脸位于最右侧、耳罩缺于裁区，主视觉不够独立完整；没有伪造结构。'),
      (ARTS[2]['cover'],'封面03 横版','深蓝虚拟摄影棚，Optimus 左、Cybercab 右，白色标题与副题在顶部；两个产品互不遮挡，真实金色车身和机器人黑白材质保留；阴影分别落在底部，标题不侵入产品。','360px 主标题可读，两件实物形态可辨；副题较细，机器人较小；并排尺度为编辑合成，不代表真实同场尺度。',[obj('Tesla Optimus','robot','正面黑色镜面头部连颈、白胸壳与肩关节对称；左右上臂—肘—前臂—双手连贯，盆骨—两腿—膝—小腿—脚连接自然；保留原片支撑杆和展台，脚在底座上，未改机器人比例。',rr),obj('Tesla Cybercab','vehicle','金色车身、连续弧形车顶/玻璃、车门侧面、细长前灯带、前后可见轮胎均对应原片；近前轮大、远后轮小，轮胎位于原轮拱，车窗与车身边线相接自然；后轮区域边缘有摄影抠像细小不整齐，但未破坏部件连接。',rc),obj('机器人实拍展台与支撑杆','exhibit','原片中央黑支撑杆自两腿之间延至圆形脚座；底部多边形展台与说明牌完整，顶面/侧面透视匹配原片。底座并非机器人脚部变形。',rr)],'pass','仅独立照片合成，不是实际同场拍摄；不得暗示 Tesla 交付。'),
      (ARTS[2]['cover_square'],'封面03 方裁','标题完整、机器人含原底座在左，Cybercab 左前侧在右；车鼻前缘贴近右边界，主体仍辨认，最外侧少量车鼻/阴影靠边；没有标题压主体。','原寸方裁主标题清楚，产品辨识优于手机横幅；边缘留量偏紧。',[obj('Tesla Optimus','robot','黑头、白胸、双肩双肘、手指轮廓、两腿和脚及支撑杆可见，头到脚保持原片正面比例；底座下缘完整。',rr),obj('Tesla Cybercab','vehicle','车顶、侧门、前灯条与前后可见轮胎保持原图相接，前轮较大对应原图近大远小；车鼻贴右界是精确横图裁切，轮胎及车身关系未扭曲。',rc),obj('Optimus 展台','exhibit','脚落在圆台，支架自两腿之间延至脚座，前牌位于台座前端，台面与侧面保留原透视。',rr)],'pass','车鼻接近边缘，视觉留量偏紧；需 C05 判断方裁是否满足完整性。'),
      (ARTS[0]['inline_figure'],'正文01','标题与副题在上，四条验收层纵向编号并统一左缘；关键错误红徽章在第一层右侧，第四层成本收益同排右侧，未压字；图注在独立底部。','600px 看到四层标题、每项分解和红门槛，底注较小但清楚；无外部图形或数值。',[],'pass','关键错误是一票否决，后三层权衡；无虚构权重、分数或比例。'),
      (ARTS[1]['inline_figure'],'正文02','A 灰色假设与 B 青绿持续观察分区自上而下；帧间箭头位于留白；B 观察横带的箭头在两段文字间，竖标记在界面新状态右缘，不穿文字；蓝语音条单独分层。','600px 比较两方案、箭头和双条语义清楚，脚注较细；“官方描述≠实测”“感知基础≠必然及时纠正”均可读。',[],'pass','原抽象界面仅占位，不是实际 UI。W352 已修复导线穿字；W353 原样检查修正版。'),
      (ARTS[2]['inline_figure'],'正文03','四列分别为操作方式/自主程度、环境适配、运行可靠性、实际交付条件；同样的问答层级、分隔线和内边距；各段文字无跨列、错指、叠压。','600px 主要维度与重点结论可读，底部声明较小；四列不是分值或序列达成状态。',[],'pass','“分别核对证据”“不等于商业交付”，没有替换正式原文企业案例或制造成绩。'),
    ]
    images=[]; structure=[]
    for idx,(f,label,layout,mobile,objects,result,risk) in enumerate(observations,1):
        row=info(f); row.update(order=idx,kind=label,opened_original=True,layout_observation=layout,mobile_observation=mobile,theme_and_crop_verdict=result,remaining_risk=risk,structure_review={'presence':'present' if objects else 'none','objects':objects,'result':'pass' if objects else 'not_applicable_no_concrete_subject','reason':'逐张实看；真实照片对应可见主体的结构、比例、透视、连接；不把裁出画框的区域写为已观察。' if objects else '实际原图仅含文字、卡片、几何线条、抽象界面占位，不存在真实人体、车辆、建筑或设备实体。'})
        images.append(row); structure.append({'order':idx,'file':f,'sha256':row['sha256'],'presence':row['structure_review']['presence'],'objects':objects,'result':row['structure_review']['result']})
    report={'schema_version':'1.1','work':'W353','issue_id':ISSUE,'reviewer':'C03 跨行业内容图文 Bot','reviewed_at':NOW,'scope':'打开九张发布候选 PNG 原图、真实素材、360px 封面合览与600px 正文合览；本次不重新设计，非 C05。','production_verdict':'needs_revision_for_release','concrete_structure_review':'pass','concrete_structure_scope':'逐图可见面积与原片对照；并不表示方裁主视觉完整性或出版许可通过。','structure_review':structure,'images':images,'publication_blockers':['01/02 为既有许可摄影重新排版，主题视觉仍较通用；01/02 方裁削弱完整动作/耳麦。W353 指定仅收尾不重做，留总控及 C05 独立评价。','03 CC BY-SA 对外有效许可文本/链接及独立分发署名安排尚未落实；不得把内部证据等同公开履约。'],'no_external_publication':True}
    dump('出图自审.json',report)
    lines=['# 逐图自审｜C03 v9 / W353','','本轮九幅发布候选图均逐张打开原图，并查看手机宽度（封面360、正文600）、真实参考。机器校验与视觉判断分开；未获 C05 或用户认可。','']
    for row in images:
        lines += [f"## {row['order']}｜{row['kind']}",f"文件：`{row['file']}`；{row['width']}×{row['height']}；{row['bytes']} bytes；SHA-256 `{row['sha256']}`",f"- 布局/层级/位置/间距/指向/阅读顺序：{row['layout_observation']}",f"- 手机可读性/方裁：{row['mobile_observation']}",f"- 对题与方裁结论：{row['theme_and_crop_verdict']}；{row['remaining_risk']}",'- 真实具象主体：']
        if row['structure_review']['objects']:
            for o in row['structure_review']['objects']: lines += [f"  - {o['name']}：结构/比例/透视/连接 = pass/pass/pass/pass。{o['evidence']} 依据：{o['reference']}；{o['scope']}"]
        else: lines.append('  - 无；原创抽象机制图，不适用实体四项。')
        lines.append('')
    lines += ['## 自审总评','', '可见具象结构按原片比对未发现变形、错误连接或穿模；不等于整体视觉达标。01/02 主题与方裁局限、03 对外许可履约仍需处置。当前是本地审阅候选，不授予发布资格。']
    text('逐图自审.md','\n'.join(lines))
    return report

def main():
    machine,htmls=verify_files()
    # W353 must not change any W352 existing package file; compare against full backup.
    original_files=[p for p in BACKUP.rglob('*') if p.is_file()]; unchanged=[]
    for p in original_files:
        f=p.relative_to(BACKUP); check((ROOT/f).is_file() and h(ROOT/f)==h(p),f'W352 file changed {f}'); unchanged.append(str(f))
    permissions=permission_evidence()
    review=visual_audit()
    formal_evidence=json.loads((FORMAL/'交接前复核.json').read_text())
    formal_refs=[]
    for i,(a,m) in enumerate(zip(F,META),1):
        d=FORMAL/f'article-0{i}-v1'; formal_refs.append({'order':i,'title':a['title'],'source_version':'article-0%d-v1'%i,'article_json_sha256':h(d/'文章.json'),'title_summary_json_sha256':h(d/'标题摘要.json'),'body_md_sha256':h(d/'正文.md'),'paragraph_claim_refs':[{'heading':p['heading'],'refs':p['refs']} for p in a['paragraphs']]})
    dump('证据/正式刊期文章与证据绑定.json',{'issue_id':ISSUE,'formal_root':str(FORMAL),'article_refs':formal_refs,'formal_pre_handoff_evidence_sha256':h(FORMAL/'交接前复核.json'),'formal_pre_handoff_evidence':formal_evidence,'scope':'只读复制既有证据引用与哈希，W353 未重新核验全部外部新闻事件。'})
    previews=[info(p.relative_to(ROOT)) for p in sorted((ROOT/'手机预览').rglob('*.png'))]+[info('手机宽度合览.png')]
    # Not the C05 verdict. This is the deterministic subset, plus separate production findings.
    dump('检查/本地文件与HTML核验.json',{'schema_version':'1.0','checked_at':NOW,'work':'W353','deterministic_result':'pass','images':machine,'html':htmls,'mobile_previews':previews,'old_w352_files_unchanged_count':len(unchanged),'old_w352_files_unchanged':unchanged,'backup':str(BACKUP),'formal_content_match':'pass','concrete_structure_review':'pass','overall_production_status':'local_candidate_needs_review_or_revision','c05_status':'not_reviewed','unverified':['公众号后台粘贴及实际移动端渲染','正式公开许可履约','用户视觉认可','C05独立质检']})
    dump('版本登记规格.json',{'issue_id':ISSUE,'version_id':'v9','work':'W353','full_issue_source':'整期发布.html','articles':[{'body_source':a['publish_html'],'cover_source':a['cover'],'crop_source':a['cover_square'],**{k:f[k] for k in ['title','author','summary','role','word_count','cover_line']}} for a,f in zip(ARTS,F)],'require_concrete_structure':True,'status':'reference_only_not_registered'})
    text('正文配图规划与落位.md','''# 正文配图落位｜v9

- 01 第五节「建立四层业务验收框架」之后：四层业务验收图，明确关键错误一票否决，后三层一起权衡，不虚构数值。配图为正文框架的复述与视觉结构化。
- 02 第三节「用一次屏幕操作理解差别」之后：A 只看开口前一帧是假设，B 说话期间持续观察为官方功能描述指向的机制；图注保留非实测、不等于及时纠错的限定。
- 03 第四节「建立多维度的部署评价标准」之后：四列呈现四类证据问题，强调分别核验，不是评分、排名或实际达成结果。

实际 1200×760 PNG 由对应逐篇及整期 HTML 以相对路径引用，600px 宽合览用于内部预检。各篇开头另有封面及事实/许可图注。所有标题、摘要、作者、正文段落逐字比对正式刊期，不更改原事实。''')
    text('README.md',f'''# 公众号周刊真实渲染返工 v9｜W353 收尾交付

- 刊期：{ISSUE}；制作由 W352 完成，W353 仅核验并补齐交接材料；截至 {NOW} 为本地内部候选，不是 C05 通过稿、已登记稿、用户认可稿或已发布稿。
- 读者浏览：`整期发布.html`、`整期预览.html`、`逐篇发布/` 三篇 HTML；`发布顺序与标题摘要.json` 记录头条、次条、次条-2。3 横版 900×383，3 方裁 383×383 精确取 (258,0,641,383)，3 正文图 1200×760；`手机宽度合览.png`、`手机预览/` 用于阅读检查。
- 内部文件：`来源与许可.json/.md`、`素材清单.json/.md`、`证据/`、`出图自审.json` 与 `逐图自审.md`、`检查/本地文件与HTML核验.json`、`文件清单.json/.md` 与 `SHA256SUMS.txt`、`版本登记规格.json`。最后三者仅供总控后续合法登记，不是登记结果。
- 制作路线：01/02 基于已核验许可的实拍重新取景、冷色排版；01 仍是普通报表核阅隐喻，02 真实耳麦/显示器但不是 AI 使用现场。03 使用真实 Optimus 和 Cybercab 实拍抠像，在原创深蓝虚拟摄影棚合成，非同场实拍，不改产品几何。三张机制图为原创抽象示意。未用 Canva、外部生图、付费服务。
- SHA-256 与实际图：九张候选 PNG 可解码、RGB、尺寸符合；中央方裁逐像素相同。五个 HTML 的文章正文、摘要、题名、作者、顺序与正式刊期逐字一致；本地资源存在；无可点击链接、来源 URL、来源分节或 AI 参与说明，资料机构、日期和必要事实/许可归因保留。未验证公众号编辑器粘贴或后台手机渲染。
- 重要许可纠正：实际 Commons 署名 Optimus 为 Sikander Iqbal（Sikander），Cybercab 为 Lcaa9，均 CC BY-SA 4.0；不是输入中的 Solomon203、Kogamuka/3.0。已核验原始页面、作者及许可；当前公开分发若需完整许可文本/链接，必须先解决与读者可见无 URL 规则的兼容及独立封面署名，不得将内部证据当作对外履约。02 肖像等独立权益未确认，不暗示其使用 AI 或背书。
- 自审：可见真实主体按实际图及原片逐项结构比对，未见变形/错误连接；01/02 通用核阅及办公摄影的题意、方裁主体完整性仍有限，03 车鼻近方裁边缘；这些问题与许可条件留作未决项，当前不作全项合格结论。由总控决定进一步处置并交 C05 复查，未经独立复核和用户认可不得进入人工发布。
- 版本保护：W353 验证 W352 已有 {len(unchanged)} 个文件与独立完整备份逐字节一致，未覆盖任何现有成品。备份 `{BACKUP}`；此前检查点 `work/wechat-2026-12-14-visual-rework-v9-backup-1658/`；试稿目录 `work/wechat-2026-12-14-visual-rework-v9-working/`。正式刊期、旧交接和其他历史版本均未写；无提交、激活、发布。''')
    # Human-readable material list generated from exact per-file records.
    ms=json.loads((ROOT/'素材清单.json').read_text()); lines=['# 素材清单｜v9 / W353','','|用途|本地文件|尺寸|字节|SHA-256|许可/性质|','|---|---|---|---:|---|---|']
    for m in ms['external_materials']:
        p=m['local']; lines.append(f"|{m['name']}|`{p['file']}`|{p['width']}×{p['height']}|{p['bytes']}|`{p['sha256']}`|{m['license']}|")
    for m in ms['original_diagrams']:
        p=m['output']; lines.append(f"|正文机制图|`{p['file']}`|{p['width']}×{p['height']}|{p['bytes']}|`{p['sha256']}`|原创示意|")
    for p in ms['intermediate_assets']: lines.append(f"|制作中间素材|`{p['file']}`|{p['width']}×{p['height']}|{p['bytes']}|`{p['sha256']}`|实拍派生蒙版/抠像；仅内部|")
    text('素材清单.md','\n'.join(lines))
    # Complete inventory except the self-referential manifest and digest index.
    files=[info(p.relative_to(ROOT)) for p in sorted(ROOT.rglob('*')) if p.is_file()]
    dump('文件清单.json',{'schema_version':'1.0','issue_id':ISSUE,'work':'W353','version':'v9','checked_at':NOW,'file_count_excluding_manifest_and_digest_indexes':len(files),'file_count_total_including_indexes':len(files)+3,'self_reference_exclusions':['文件清单.json','文件清单.md','SHA256SUMS.txt'],'files':files})
    lines=['# 文件校验清单｜v9 / W353','',f'实测 {len(files)} 个文件；另 3 个索引文件。清单自身无法在自身记录中包含自身 SHA-256；SHA256SUMS 另绑定 JSON/MD 两份清单，不自签。','', '|相对路径|尺寸/模式（图像）|字节|SHA-256|','|---|---|---:|---|']
    for p in files: lines.append(f"|`{p['file']}`|{str(p['width'])+'×'+str(p['height'])+' '+p['mode'] if 'width' in p else '—'}|{p['bytes']}|`{p['sha256']}`|")
    text('文件清单.md','\n'.join(lines))
    text('SHA256SUMS.txt','\n'.join(f"{p['sha256']}  {p['file']}" for p in files)+f"\n{h(ROOT/'文件清单.json')}  文件清单.json\n{h(ROOT/'文件清单.md')}  文件清单.md")
    print('W353:',len(files)+3,'files total | exact formal articles 3 | HTML 5 | final publication PNG 9 | crop exact 3 | preserved',len(unchanged))

if __name__=='__main__': main()
