"""将同目录上两级的手册源稿编译成可离线阅读的单个 HTML。
在仓库根目录运行 python3 -B docs/assets/study-guide/build_reader.py。
需要 markdown-it-py 与 Pygments。已有的 MathML 可直接复用，新增公式需要本机 Node.js 和 KaTeX。
"""
from pathlib import Path
import json,re,base64,html,hashlib,subprocess,os
from markdown_it import MarkdownIt
from pygments import highlight
from pygments.lexers import get_lexer_by_name
from pygments.formatters import HtmlFormatter
from html import escape as esc
D=Path(__file__).resolve().parent
DOCS=D.parent.parent
SRC=DOCS/'单卡大模型安全后训练项目学习手册.md'
OUT=SRC.with_suffix('.html')
source=SRC.read_text()
md=MarkdownIt("commonmark",{"html":False}).enable('table')
icons={
 'search':'<circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/>',
 'menu':'<path d="M3 6h18M3 12h18M3 18h18"/>',
 'prev':'<path d="m15 5-7 7 7 7"/>',
 'next':'<path d="m9 5 7 7-7 7"/>',
 'close':'<path d="M5 5l14 14M19 5 5 19"/>',
 'moon':'<path d="M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10Z"/>',
 'sun':'<circle cx="12" cy="12" r="4"/><path d="M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2"/>',
 'copy':'<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 5V3H3v13h2"/>',
 'expand':'<path d="M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6"/>',
 'mark':'<path d="M6 4h12v17l-6-4-6 4Z"/>',
 'up':'<path d="M12 20V4m-7 7 7-7 7 7"/>',
 'link':'<path d="m10 14 4-4m-6 1-3 3a4 4 0 1 0 5 5l3-3m-2-8 3-3a4 4 0 0 1 5 5l-3 3"/>',
 'book':'<path d="M12 6c-3-2-6-2-10-1v14q6-2 10 1 4-3 10-1V5q-6-2-10 1Zm0 0v14"/>',
}
def icon(k):
 return '<svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'+icons[k]+'</svg>'
def img(path):
 data=(DOCS/path).read_bytes()
 return 'data:image/png;base64,'+base64.b64encode(data).decode()
def render_math():
 formulas=re.findall(r'^\$\$\n(.*?)\n\$\$$',source,re.M|re.S)
 cache=D/'math.json'
 table=json.loads(cache.read_text()) if cache.exists() else {}
 missing=[f for f in formulas if f not in table]
 if missing:
  node='node'
  if subprocess.run([node,'-e','require("katex")'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
   raise RuntimeError('请先安装 Node.js 与 KaTeX 以渲染新公式。')
  preamble="import {createRequire} from 'module';const math=createRequire(process.cwd()+'/katex.cjs')('katex');"
  js=preamble+'\nconsole.log(JSON.stringify('+json.dumps(missing)+'.map(x=>math.renderToString(x,{output:"mathml",displayMode:true,throwOnError:true}))));'
  out=subprocess.run([node,'--input-type=module'],input=js,text=True,check=True,capture_output=True).stdout
  table.update(dict(zip(missing,json.loads(out))))
  cache.write_text(json.dumps(table,ensure_ascii=False,indent=1))
 return table
math=render_math()
layout=re.split(r'(?m)^<a id="([^"]+)"></a>\n',source)
parts=[('start',layout[0])]+list(zip(layout[1::2],layout[2::2]))
chapters=[];titles={};labels={}
for id_,block in parts:
 title=block.strip().splitlines()[0].lstrip('# ').strip()
 titles[id_]=title
 if id_.startswith('ch'):chapters.append([id_,title,[]])
 elif id_.startswith('s') and id_!='start':
  chapters[-1][2].append((id_,title));labels[id_]=chapters[-1][1]
assert len(titles)==len(parts), "重复章节标识"
refs=set(re.findall(r'\]\(#([a-z0-9-]+)\)',source))
if refs-set(titles):raise ValueError('无法跳转到 '+', '.join(sorted(refs-set(titles))))
def nav():
 rows=['<a href="#start" class="frontnav">'+icon('book')+'<span>手册首页</span></a>','<a href="#toc" class="frontnav">'+icon('menu')+'<span>学习目录</span></a>']
 for k,title,children in chapters:
  num,name=title.split('　',1)
  if num in {'01','05','08','11'}:rows.append('<div class="navlabel">'+{'01':'基础与设计','05':'数据、算法与评测','08':'实验与复现','11':'面试与速查'}[num]+'</div>')
  rows.append('<div class="navch" data-ch="'+k+'"><div class="navrow"><a class="chlink" href="#'+k+'"><span>'+num+'</span>'+name+'</a><button class="fold" aria-expanded="false" aria-controls="list'+k+'" aria-label="展开或收起'+name+'">'+icon('next')+'</button></div><div class="subs" id="list'+k+'" hidden>')
  for sub,full in children:
   n,t=full.split('　',1)
   rows.append(f'<a href="#{sub}"><span>{n}</span><span>{esc(t)}</span></a>')
  rows.append('</div></div>')
 return ''.join(rows)
def fenced(m):
 lang=m[1];raw=html.unescape(m[2])
 try:code=highlight(raw,get_lexer_by_name(lang),HtmlFormatter(nowrap=True))
 except Exception:code=esc(raw)
 return f'<div class="code"><div class="codehead"><span>{lang.upper()}</span><button title="复制代码" class="copy">{icon("copy")}<span>复制</span></button></div><pre tabindex="0"><code>{code}</code></pre></div>'
def figure(m):
 link,alt=m[1],m[2]
 return f'<figure><button class="enlarge" aria-label="放大图片"><img loading="lazy" src="{img(link)}" alt="{alt}"/><i>{icon("expand")}</i></button><figcaption>{alt}</figcaption></figure>'
def wrap_table(m):
 t=m[0]; n=t.split('</tr>')[0].count('<th>')+t.split('</tr>')[0].count('<th ')
 wide=' compact' if n>5 else ''
 if '<th>源文件</th>' in t:
  wide+=' catalog'
  t=re.sub(r'<code>((?:scripts|tests|data|eval|train)/[\w.]+)</code>',lambda m:'<code>'+re.sub(r'(?<=[/_])(?=[A-Za-z])','<wbr>',m[1])+'</code>',t)
 if n>=4:wide+=' pinned'
 return f'<div class="scroll-table cols{n}{wide}" tabindex="0" role="region" aria-label="可横向滚动的数据表">{t}</div>'
def render_body(raw,id_):
 formulas=[]
 def placeholder(m):
  formulas.append(m[1]);return 'DISPLAYFORMULA'+str(len(formulas)-1)+'END'
 raw=re.sub(r'^\$\$\n(.*?)\n\$\$$',placeholder,raw,flags=re.M|re.S)
 text=md.render(raw)
 for idx,formula in enumerate(formulas):
  text=text.replace(f'<p>DISPLAYFORMULA{idx}END</p>',f'<div class="formula" tabindex="0" title="数学公式">{math[formula]}</div>')
 text=re.sub(r'<pre><code class="language-([\w+-]+)">(.*?)</code></pre>',fenced,text,flags=re.S)
 text=re.sub(r'<p><img src="([^"]+)" alt="([^"]*)" /></p>\s*<p><em>.*?</em></p>',figure,text)
 text=re.sub(r'<table>.*?</table>',wrap_table,text,flags=re.S)
 text=text.replace('<p><strong>查阅</strong>','<p class="refs"><strong>查阅</strong>')
 text=re.sub(r'<a href="(https?://[^"]+|(?:\.\./|assets/)[^"]+)">',r'<a href="\1" target="_blank" rel="noreferrer noopener">',text)
 if id_ in {'s11-03','s11-04','s11-05','s11-06','s11-07'}:
  text='<div class="revealbar"><span>先口述，再展开参考答案</span><button class="reveal">展开本组</button></div>'+re.sub(r'<h4>(.*?)</h4>\s*<p>(.*?)</p>',r'<details class="quiz"><summary>\1</summary><p>\2</p></details>',text,flags=re.S)
 return text
def key_results():
 pts=[('XSTest 广义误拒',19/79,3/79,True),('OR-Bench 难例广义误拒',33/60,11/60,True),('前缀后越界',0,3/64,False),('通用能力等权分',(68/114+10/64+20/32)/3,(70/114+8/64+17/32)/3,False)]
 items=[]
 for label,a,b,good in pts:
  cl='good' if good else 'bad'
  items.append(f'<div class="metric {cl}"><span>{label}</span><div class="line" style="--a:{a/.60*100:.4f}%;--b:{b/.60*100:.4f}%"><i></i><b></b></div><span class="nums">{100*a:.2f}% <em>→</em> {100*b:.2f}%</span><strong>{100*(b-a):+.2f}</strong></div>')
 return '<div class="snapshot"><div class="metrichead"><h4>主实验的四项变化</h4><span><i></i>Base　<b></b>Main-v1</span><small>变化 / 百分点</small></div>'+''.join(items)+'<div class="scale">横轴 0–60%　 ·　蓝绿色表示改善，棕红色表示退步。<a href="#s08-06">查看完整分母和区间 →</a></div></div>'
def blocks():
 htmlblocks=[]
 for id_,block in parts:
  raw=block.strip().removesuffix('---').strip()
  h,_,rest=raw.partition('\n')
  if id_=='start':
   intro=render_body(rest,id_)
   intro=intro.replace('</blockquote>','</blockquote>'+key_results(),1)
   intro=intro.replace('<p>','<p class="deck">',1).replace('</strong>　从第一条样本','</strong><span>从第一条样本').replace('到真实评测与面试复盘</p>','到真实评测与面试复盘</span></p>')
   content='<div class="kicker">项目研读　 /　 2026.12.15</div><h1>单卡大模型安全后训练<span>项目学习手册</span></h1>'+intro
   group='front'
  elif id_=='toc':
   content='<h2>学习目录</h2>'+render_body(rest,id_)
   content=content.replace('<div class="scroll-table', '<p class="forlabs"><strong>动手演算</strong>　<a href="#sim-lab">调 SimPO 损失</a>　·　<a href="#frr-lab">计算误拒翻转</a>　·　<a href="#utility-lab">切换能力权重</a></p><div class="scroll-table',1)
   group='toc'
  elif id_.startswith('ch'):
   num,name=titles[id_].split('　',1)
   links=['<a href="#'+ref+'"><span>'+ttl.split('　',1)[0]+'</span><span>'+esc(ttl.split('　',1)[1])+'</span></a>' for ref,ttl in next(ch[2] for ch in chapters if ch[0]==id_)]
   content=f'<div class="kicker">第 {num} 章</div><h2>{name}</h2><div class="secnav">'+''.join(links)+'</div>'
   group='chapter'
  else:
   num,name=titles[id_].split('　',1)
   content=f'<h3><span class="snum">{num}</span>{esc(name)}<a href="#{id_}" aria-label="本节链接">{icon("link")}</a></h3>'+render_body(rest,id_)
   group='topic'
  htmlblocks.append(f'<section id="{id_}" class="{group}" data-title="{esc(titles[id_])}" data-parent="{esc(labels.get(id_,""))}">{content}</section>')
 return '\n'.join(htmlblocks)
def button(id_,title,inside,cls=''):
 return f'<button id="{id_}" class="tool {cls}" aria-label="{title}" title="{title}">{inside}</button>'
css=(D/'reader.css').read_text() if (D/'reader.css').exists() else ''
js=(D/'reader.js').read_text() if (D/'reader.js').exists() else ''
digest=hashlib.sha256(SRC.read_bytes()).hexdigest()
logo='<svg width="40" height="40" viewBox="0 0 40 40" fill="none" aria-hidden="true"><rect x="0" y="0" width="40" height="40" rx="12" fill="#125c57"/><g stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 27V17l10-6 13 7v7l-10 5-8-4v-6l6-3 7 4"/><path d="M20 23v7"/></g><circle cx="27" cy="21" r="3" fill="#f6bc75"/></svg>'
body=blocks()
assert body.count('<img ')==source.count('![')
assert body.count('<math ')==len(re.findall(r'^\$\$\n.*?\n\$\$$',source,re.S|re.M))
out=f'''<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><meta name="source-sha256" content="{digest}">
<title>{titles["start"]}</title><style>{css}</style></head><body>
<a href="#start" class="skip">跳至正文</a>
<div id="veil" hidden></div>
<aside id="sidebar" aria-label="章节导航">
<a class="brand" href="#start">{logo}<div><b>安全后训练</b><small>项目学习手册</small></div></a>
<button id="find">{icon("search")}<span>搜索手册</span><kbd>Ctrl K</kbd></button>
<nav id="nav">{nav()}</nav>
<div class="bottom"><div><span id="chapterProgress">阅读进度</span><span id="percent">0%</span></div><progress max="100" value="0" aria-label="阅读总进度"></progress></div></aside>
<div class="shell"><header><div class="headerwrap">
{button('menu','打开目录',icon('menu'))}<a class="crumb" href="#toc" id="crumb">手册首页</a>
<div class="tools">{button('findmobile','搜索手册',icon('search'))}
{button('prev','上一节',icon('prev'))}{button('next','下一节',icon('next'))}<i></i>
{button('smaller','减小字号','A−')}{button('larger','增大字号','A+')}
{button('theme','切换明暗模式',icon('moon')+icon('sun'))}</div></div></header>
<main id="main"><div id="resume" hidden></div>{body}
<footer><a href="#toc">回到目录 ↑</a><span>本地实验快照　2026.12.14</span></footer>
</main></div>
<dialog id="finder" aria-label="搜索手册"><div class="searchbox">{icon("search")}<input type="search" autocomplete="off" placeholder="输入关键词、函数名或指标" id="query" aria-label="搜索内容">{button('closefind','关闭搜索',icon('close'))}</div>
<div id="resultcount" aria-live="polite"></div><div id="results"></div></dialog>
<dialog id="viewer" aria-label="查看插图">{button('closeview','关闭大图',icon('close'))}<div id="pan"><img alt="" id="full"></div><p id="caption"></p></dialog>
<div role="status" id="notice" hidden></div>
<script>{js}</script></body></html>'''
tmp=OUT.with_suffix('.html.next')
tmp.write_text(out)
os.replace(tmp,OUT)
print('已保存',OUT.name,len(chapters),'章',len(labels),'节',body.count('<img '),'图',body.count('<table>'),'表',body.count('<math '),'公式',OUT.stat().st_size,'bytes')
