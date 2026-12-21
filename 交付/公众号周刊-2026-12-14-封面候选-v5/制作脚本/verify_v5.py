#!/usr/bin/env python3
"""Local integrity checks for the v5 candidate package. Writes 文件校验.json once."""
from __future__ import annotations
import hashlib, json, re, subprocess, sys
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from PIL import Image

ROOT = Path('/Users/luoxiaorong/Desktop/内容自动化')
V5 = ROOT / '交付/公众号周刊-2026-12-14-封面候选-v5'
OUT = V5 / '文件校验.json'
if OUT.exists():
    raise FileExistsError(OUT)

def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()

final = [
    ('01-先过闸门再谈分-封面.png','cover_wide_01'), ('01-先过闸门再谈分-中央方裁.png','cover_square_01'),
    ('02-说话时仍在看-封面.png','cover_wide_02'), ('02-说话时仍在看-中央方裁.png','cover_square_02'),
    ('03-过了演示还有四道门-封面.png','cover_wide_03'), ('03-过了演示还有四道门-中央方裁.png','cover_square_03'),
    ('手机宽度合览.png','phone_review_sheet'),
    ('正文配图/01-四层业务验收框架.png','inline_01'), ('正文配图/02-持续观察与语音时序.png','inline_02'),
    ('正文配图/03-物理AI部署四维评价.png','inline_03'),
]
images=[]; by_name={}
for rel,role in final:
    p=V5/rel
    with Image.open(p) as im:
        im.load()
        fmt=im.format; size=list(im.size); mode=im.mode
    item={'file':rel,'role':role,'format':fmt,'width':size[0],'height':size[1],'mode':mode,'bytes':p.stat().st_size,'sha256':sha(p)}
    assert fmt=='PNG' and mode=='RGB'
    if role.startswith('cover_wide'): assert size==[900,383]
    if role.startswith('cover_square'): assert size==[383,383]
    if role.startswith('inline'): assert size==[1200,760]
    if role=='phone_review_sheet': assert size==[800,1336]
    images.append(item); by_name[rel]=item

# cover crop equality: square == wide.crop((258,0,641,383))
crop_checks=[]
for i in ('01','02','03'):
    pref=[r for r,_ in final if r.startswith(i+'-') and '中央方裁' not in r][0]
    sq=[r for r,_ in final if r.startswith(i+'-') and '中央方裁' in r][0]
    with Image.open(V5/pref) as w, Image.open(V5/sq) as s:
        ok = w.convert('RGB').crop((258,0,641,383)).tobytes()==s.convert('RGB').tobytes()
    assert ok, (pref,sq)
    crop_checks.append({'编号':i,'wide':pref,'square':sq,'square_equals_wide_crop_258_0_641_383':ok})

# phone sheet content byte-match against LANCZOS resizes at the known positions
sheet_path=V5/'手机宽度合览.png'
with Image.open(sheet_path) as sh:
    sheet=sh.convert('RGB')
phone_checks=[]
for i,(label,wide,sq) in enumerate([
    ('01', '01-先过闸门再谈分-封面.png','01-先过闸门再谈分-中央方裁.png'),
    ('02', '02-说话时仍在看-封面.png','02-说话时仍在看-中央方裁.png'),
    ('03', '03-过了演示还有四道门-封面.png','03-过了演示还有四道门-中央方裁.png'),
]):
    y=102+i*420
    with Image.open(V5/wide) as w, Image.open(V5/sq) as s:
        wthumb=w.convert('RGB').resize((360,153), Image.Resampling.LANCZOS)
        sthumbs=s.convert('RGB').resize((360,360), Image.Resampling.LANCZOS)
        w_ok=sheet.crop((38,y,398,y+153)).tobytes()==wthumb.tobytes()
        s_ok=sheet.crop((440,y,800,y+360)).tobytes()==sthumbs.tobytes()
    assert w_ok and s_ok, (label,w_ok,s_ok)
    phone_checks.append({'编号':i,'wide_at_360x153_match':w_ok,'square_at_360x360_match':s_ok})

# preview HTML: only v5 local images, all present; banned reader-visible copy absent
HTML=V5/'正文预览.html'
s=HTML.read_text(encoding='utf-8')
class P(HTMLParser):
    def __init__(self): super().__init__(); self.imgs=[]; self.h2=[]; self.anchors=[]; self._in_h2=False; self._buf=''
    def handle_starttag(self,t,a):
        d=dict(a)
        if t=='img': self.imgs.append(d.get('src',''))
        if t=='a': self.anchors.append(d.get('href',''))
        if t=='h2': self._in_h2=True; self._buf=''
    def handle_endtag(self,t):
        if t=='h2' and self._in_h2: self.h2.append(self._buf.strip()); self._in_h2=False
    def handle_data(self,d):
        if self._in_h2: self._buf+=d
parser=P(); parser.feed(s)
assert len(parser.imgs)==6 and len(parser.h2)==14, (len(parser.imgs),len(parser.h2))
for src in parser.imgs:
    assert not src.startswith(('http','//'))
    p=V5/src; assert p.is_file(), src
    assert '检查' not in src and '候选比较' not in src
assert not any(h=='参考来源' or h=='来源' for h in parser.h2), parser.h2
for banned in ('AI辅助','AI 辅助','AI参与','AI 参与','<script','javascript:'):
    assert banned not in s, banned
links=[x for x in parser.anchors if x.startswith('http')]
assert len(links)==11 and len(set(links))==11, len(links)
preview={'file':'正文预览.html','bytes':HTML.stat().st_size,'sha256':sha(HTML),'img_count':len(parser.imgs),'img_srcs':parser.imgs,'linked_files_exist':True,'all_imgs_in_v5_final_assets':True,'external_image_refs':False,'h2_visible':parser.h2,'reader_visible_参考来源_heading':False,'source_links':len(links),'article_count':s.count('<article '),'reader_visible_AI_process_statement':False}

# formal issue read-only snapshot
snap_path=ROOT/'work/wechat-2026-12-14-cover-rework/原刊期只读校验.json'
snap=json.loads(snap_path.read_text(encoding='utf-8'))
formal_root=Path(snap['root']); bad=[]; ok=0
for rel,h in snap['files'].items():
    p=formal_root/rel
    if not p.is_file() or sha(p)!=h: bad.append(rel)
    else: ok+=1
assert not bad, bad[:3]
assert len(snap['files'])==39, len(snap['files'])

# v4 root seven final artifacts still match v4 recorded hashes
v4_path=ROOT/'work/wechat-2026-12-14-cover-rework-v4/v4文件校验.json'
v4=json.loads(v4_path.read_text(encoding='utf-8'))
v4bad=[]; v4ok=0
for name,meta in v4['文件'].items():
    p=ROOT/'work/wechat-2026-12-14-cover-rework-v4'/name
    if not p.is_file() or sha(p)!=meta['SHA-256']: v4bad.append(name)
    else: v4ok+=1
assert not v4bad, v4bad
assert v4ok==7, v4ok

# project status
status=subprocess.check_output([sys.executable,'-B','-m','opsloop.project_control','status'],cwd=ROOT,text=True).strip()
status_obj=json.loads(status)
assert status_obj.get('mode')=='running', status_obj
assert (ROOT/'work/wechat-2026-12-14-cover-rework-v4').is_dir()

out={
 'schema_version':'1.0',
 '生成时间':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),
 '项目':'内容自动化',
 '刊期':'ai-b2b-pilot-wechat-2026-12-14',
 '版本':'v5 内部审阅候选包',
 '成品目录':str(V5),
 '图片数':len(images),
 'images':images,
 '检查':{
   'PNG实际解码':'通过（10/10）',
   '封面横图_900x383_RGB':True,
   '中央方裁_383x383_RGB':True,
   '正文配图_1200x760_RGB':True,
   '方裁与横版中央裁剪逐像素一致':crop_checks,
   '手机宽度合览':{'尺寸':[800,1336],'对照':phone_checks},
   '正文预览':preview,
   '严格逐张人工查看':'已查看最终10张（其中3张正文图另见600px实宽合览；3张封面另见手机360px合览）；仅为制作自审，不代替C05',
 },
 '正式刊期只读校验':{'快照':str(snap_path),'快照文件数':len(snap['files']),'核对一致':ok,'缺失或变更':bad,'一致':not bad},
 'v4留存只读校验':{'依据':str(v4_path),'核对文件数':v4ok,'缺失或变更':v4bad,'一致':not v4bad,'范围说明':'仅核验v4根目录7个最终交付图与手机合览仍与v4登记哈希一致；未改动v4目录或其过程文件。'},
 '项目状态':status_obj,
 '检查边界':'本文件是C03制作侧完整性检查，不是C05质检报告，不代表可发布。',
 '总判定':'pass' if not bad and not v4bad else 'fail',
}
with OUT.open('x',encoding='utf-8') as f:
    json.dump(out,f,ensure_ascii=False,indent=2); f.write('\n')
print(json.dumps({'out':str(OUT),'images':len(images),'preview':preview,'formal_ok':ok,'v4_ok':v4ok,'status':status_obj,'总判定':out['总判定']},ensure_ascii=False))
