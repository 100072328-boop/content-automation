# -*- coding: utf-8 -*-
from pathlib import Path
import json,hashlib,shutil,zipfile
from PIL import Image,ImageChops
R=Path(__file__).resolve().parent;V=R.parent.parent/'交付/公众号周刊-2026-12-14-真实渲染返工-v10';D=V.with_name('公众号周刊-2026-12-14-真实渲染返工-v11');W=R/'r4定向试修';O=R/'封面03-v11实际渲染';sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();old=json.loads((V/'文件清单.json').read_text(encoding='utf8'))
assert not D.exists();assert sha(V/'文件清单.json')=='a1d83676667eb4723a76f8ed4d6644ff8a6cdc8e0b9552b2f2d5390d82c50ee6'
for x in old['files']:assert (V/x['file']).stat().st_size==x['bytes'] and sha(V/x['file'])==x['sha256']
for l in (V/'SHA256SUMS.txt').read_text(encoding='utf8').splitlines():
 h,n=l.split('  ',1);assert sha(V/n)==h
wide='封面/03-物理AI交付-封面-900x383-定稿.png';sq='封面/03-物理AI交付-中央方裁-383x383-定稿.png';prev='手机预览/单张-360px/03-封面-360px.png';zipw='许可伴随件/03-横版封面-许可完整伴随.zip';zips='许可伴随件/03-中央方裁-许可完整伴随.zip';notice='许可伴随件/独立封面与方裁-分发条件.md';license='许可伴随件/CC-BY-SA-4.0-International-完整许可.txt'
replace={wide,sq,prev,zipw,zips,'手机宽度合览.png','手机预览/中央方裁原寸合览.png','整期预览.html','README.md','来源与许可.json','来源与许可.md','版本登记规格.json','素材清单.json','素材清单.md','出图自审.json','逐图自审.md','发布顺序与标题摘要.json','发布顺序与标题摘要.md','正文配图规划与落位.md','检查/本地文件与HTML核验.json','检查/索引更新记录.json','检查/继承文件.json','文件清单.json','文件清单.md','SHA256SUMS.txt'}
D.mkdir(exist_ok=False)
def copy(src,rel):
 dest=D/rel;dest.parent.mkdir(parents=True,exist_ok=True);assert not dest.exists();shutil.copy2(src,dest);assert sha(src)==sha(dest)
def text(rel,t):
 p=D/rel;p.parent.mkdir(parents=True,exist_ok=True);p.open('x',encoding='utf8').write(t)
def jwrite(rel,v):text(rel,json.dumps(v,ensure_ascii=False,indent=2)+'\n')
for p in sorted(V.rglob('*')):
 if p.is_file():
  rel=p.relative_to(V).as_posix()
  if rel not in replace:copy(p,rel)
# Previous work product and checksum records preserved in original read-only directory, not as a competing v11 manifest.
for p in (wide,sq):copy(O/Path(p).name,p)
copy(W/'Optimus-人工精修-r4-RGBA.png','制作素材/Optimus-人工精修-r4-RGBA.png')
for n in ['left-源照-旧蒙版-新蒙版.png','right-源照-旧蒙版-新蒙版.png','Optimus-v11完整蒙版洋红底.png','Optimus-v11内臂局部洋红底.png','腕腿蒙版像素核验.json']:copy(W/n,'检查/'+n)
for n in ['03-横版腕腿局部-v10-v11像素对比.png','封面局部像素复算.json']:copy(O/n,'检查/'+n)
for n in ['精修双腕间隙-r4.py','封面03局部重合成.py','组装v11候选.py']:copy(R/n,'制作脚本/'+n)
# unchanged text/credit content, adjust only internal preview version label.
s=(V/'整期预览.html').read_text(encoding='utf8');assert s.count('v10')==2;text('整期预览.html',s.replace('v10','v11'))
for rel in ['发布顺序与标题摘要.json','发布顺序与标题摘要.md','正文配图规划与落位.md']:
 s=(V/rel).read_text(encoding='utf8');text(rel,s.replace('v10','v11'))
# New companion archives include the actual v11 PNG, byte-identical official legal code and notice.
for n,p in [(zipw,wide),(zips,sq)]:
 with zipfile.ZipFile(D/n,'x',compression=zipfile.ZIP_DEFLATED) as z:
  for f,name in [(p,Path(p).name),(license,Path(license).name),(notice,'署名与分发条件.md')]:z.write(D/f,name)
 with zipfile.ZipFile(D/n) as z:assert z.testzip() is None and z.read(Path(p).name)==(D/p).read_bytes() and z.read(Path(license).name)==(D/license).read_bytes() and z.read('署名与分发条件.md')==(D/notice).read_bytes()
a=Image.open(D/wide).convert('RGB');b=Image.open(D/sq).convert('RGB');assert ImageChops.difference(a.crop((258,0,641,383)),b).getbbox() is None
small=a.resize((360,153),Image.Resampling.LANCZOS);small.save(D/prev)
for rel,z,cell in [('手机宽度合览.png',small,153),('手机预览/中央方裁原寸合览.png',b,383)]:
 im=Image.open(V/rel).convert('RGB');im.paste(z,(16,16+2*(cell+40)+22));im.save(D/rel)
# New edition's registration reference only; no state change.
spec=json.loads((V/'版本登记规格.json').read_text(encoding='utf8'));spec.update(version_id='v11',work='W371',parent_version='v10',review_target='W370 B3 only; B4/B5 remain pending rights owner and D01');spec['license_distribution']['status']='local_assets_prepared_pending_platform_and_rights_owner_confirmation';jwrite('版本登记规格.json',spec)
# Preserve original review reports externally, copy explicit prior manifest+sha as historical reference hashes rather than ambiguous old active indexes.
ref=V.with_name('公众号周刊-2026-12-14-C05独立复核报告-v10-W370');jwrite('检查/v10与W370只读证据锚点.json',{'parent_version':'v10','parent_dir':str(V),'parent_manifest_sha256':sha(V/'文件清单.json'),'parent_sha256sums_sha256':sha(V/'SHA256SUMS.txt'),'parent_actual_files':len(list(x for x in V.rglob('*') if x.is_file())),'parent_manifest_entries_verified':len(old['files']),'prior_reports':[{'file':str(p),'sha256':sha(p)} for p in sorted(ref.iterdir()) if p.is_file()],'historical_replaced':[{'file':str(V/x),'sha256':sha(V/x)} for x in sorted(replace) if (V/x).is_file()]})
print('v11 assembly created',D)
