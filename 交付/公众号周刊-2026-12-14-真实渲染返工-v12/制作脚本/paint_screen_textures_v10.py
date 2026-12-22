from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
D=Path(__file__).resolve().parents[1]; O=D/'制作素材'; fonts=D.parents[1]/'work/W128_MetaMuse质检返工/字体'
B=fonts/'NotoSansCJKsc-Bold.otf'; R=fonts/'NotoSansCJKsc-Regular.otf'
def f(s,b=False):return ImageFont.truetype(str(B if b else R),s)
def text(d,xy,t,s=50,fill='#172940',b=False,anchor='lt'):d.text(xy,t,font=f(s,b),fill=fill,anchor=anchor)
# Original sample, no product UI, no real order or metric.
im=Image.new('RGB',(1488,810),'#F5F7FB');d=ImageDraw.Draw(im)
d.rectangle((0,0,1488,110),fill='#172940'); text(d,(48,25),'AI 任务验收',64,'white',True);text(d,(1430,38),'自拟场景',47,'#e8f0ff',False,'rt')
d.rectangle((34,150,723,611),fill='white',outline='#aebdce',width=3);d.rectangle((765,150,1454,611),fill='white',outline='#aebdce',width=3)
text(d,(70,178),'AI 输出',65,'#2563EB',True);text(d,(805,178),'原始要求',65,'#268A82',True)
for y in (272,381,490): d.line((70,y,680,y),fill='#DCE5F2',width=3);d.line((803,y,1410,y),fill='#DCE5F2',width=3)
text(d,(75,295),'高风险投诉',51,b=True);text(d,(807,295),'高风险投诉',51,b=True)
d.rounded_rectangle((70,405,677,485),radius=12,fill='#f9dce0');text(d,(91,417),'普通队列',52,'#b53446',True)
d.rounded_rectangle((805,405,1408,485),radius=12,fill='#d7eeeb');text(d,(824,417),'人工复核',52,'#15796e',True)
text(d,(75,528),'分流结果',48,'#64748B');text(d,(805,528),'必须满足',48,'#64748B')
d.rectangle((34,646,1454,779),fill='#D94856');text(d,(744,672),'关键错误 · 不予验收',74,'white',True,'mt')
im.save(O/'01-screen.png')
# Frame sequence + a live voice track; clear illustrative interface, not official product UI.
im=Image.new('RGB',(1254,708),'#172940');d=ImageDraw.Draw(im);text(d,(39,22),'持续观察',66,'white',True);text(d,(1214,33),'自拟场景',42,'#BFD6EF',False,'rt')
for i,x in enumerate((35,651)):
 frame=Image.open(O/f'帧{i+1}.png').convert('RGB').crop((150,112,478,326)).resize((564,368),Image.Resampling.LANCZOS);im.paste(frame,(x,115));d.rectangle((x,115,x+564,483),outline='#b5d9ee',width=4);d.rectangle((x,115,x+564,175),fill='#172940');text(d,(x+15,125),'画面 A' if i==0 else '画面 B',43,'white',True)
# Show the continuous voice track below the changing frames.
d.rounded_rectangle((35,518,1216,668),radius=16,fill='#268A82');text(d,(64,543),'语音输出中',74,'white',True)
for i,h in enumerate([35,75,49,98,58,82,39,69,93,50,70,36]):
 x=650+i*42;d.rounded_rectangle((x,593-h//2,x+20,593+h//2),radius=10,fill='#dff8f4')
im.save(O/'02-screen.png')
