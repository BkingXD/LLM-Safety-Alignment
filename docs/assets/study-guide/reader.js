(() => {
'use strict';
const $ = id=>document.getElementById(id);
const all=(s,el=document)=>Array.from(el.querySelectorAll(s));
const key='align-guide-v1:';
const get=k=>{try{return localStorage.getItem(key+k)}catch{return null}};
const set=(k,v)=>{try{localStorage.setItem(key+k,v)}catch{}};
const root=document.documentElement,sections=all('main>section'),nav=$('nav');
const smaller=matchMedia('(max-width:680px)'),mobile=matchMedia('(max-width:960px)');
const toast=m=>{clearTimeout(toast.t);$('notice').textContent=m;$('notice').hidden=false;toast.t=setTimeout(()=>$('notice').hidden=true,2300)};
root.classList.toggle('dark',get('theme')==='dark');
$('theme').onclick=()=>set('theme',root.classList.toggle('dark')?'dark':'light');
let size=Number(get('size')||0);
function font(d=0){
 size=Math.min(5,Math.max(-2,size+d));set('size',String(size));
 root.style.setProperty('--fs',((smaller.matches?16:17)+size)+'px');
 $('smaller').disabled=size<=-2;$('larger').disabled=size>=5;
}
smaller.addEventListener('change',()=>font());font();
$('smaller').onclick=()=>font(-1);$('larger').onclick=()=>font(1);
const resume=get('position');
if(resume && !location.hash && $(resume) && $(resume).classList.contains('topic')){
 let box=$('resume'),a=document.createElement('a'),b=document.createElement('button');
 a.href='#'+resume;a.textContent='接着读　'+$(resume).dataset.title;
 b.textContent='×';b.setAttribute('aria-label','关闭继续阅读提示');box.hidden=false;
 a.onclick=b.onclick=()=>{box.hidden=true};box.append(a,b);
}
function drawer(on){
 document.body.classList.toggle('drawer',on);$('veil').hidden=!on;
 $('menu').setAttribute('aria-expanded',String(on));
 if(on){$('find').focus({preventScroll:true});requestAnimationFrame(()=>update(true))}else if(mobile.matches && $('sidebar').contains(document.activeElement))$('menu').focus();
}
$('menu').onclick=()=>drawer(true);$('veil').onclick=()=>drawer(false);
mobile.addEventListener('change',()=>drawer(false));
nav.addEventListener('click',e=>{if(e.target.closest('a'))drawer(false)});
document.querySelector('.brand').onclick=()=>drawer(false);
function fold(btn,open){btn.setAttribute('aria-expanded',String(open));$(btn.getAttribute('aria-controls')).hidden=!open}
all('.fold').forEach(btn=>btn.onclick=()=>fold(btn,btn.getAttribute('aria-expanded')!=='true'));
let current=-1,saveTimer,scheduled=false;
function update(force=false){
 scheduled=false;const max=Math.max(1,root.scrollHeight-innerHeight);
 const pct=Math.max(0,Math.min(100,Math.round(scrollY/max*100)));
 $('percent').textContent=pct+'%';document.querySelector('progress').value=pct;
 let left=0,right=sections.length;
 while(left+1<right){let i=(left+right)>>1;if(sections[i].getBoundingClientRect().top<115)left=i;else right=i}
 let idx=scrollY+innerHeight>=root.scrollHeight-3?sections.length-1:left;
 if(current===idx && !force)return;
 current=idx;
 const sec=sections[idx],id=sec.id,t=sec.dataset.title,link=nav.querySelector('a[href="#'+id+'"]');
 const parent=sec.dataset.parent,group=link?.closest('.navch');
 $('crumb').textContent=id==='start'?'手册首页':(parent?parent.split('　')[1]+'　/　':'')+t;
 $('crumb').title=$('crumb').textContent;$('crumb').href=group?'#'+group.dataset.ch:'#toc';
 $('prev').disabled=idx===0;$('next').disabled=idx===sections.length-1;
 $('chapterProgress').textContent=(parent||group)?'第 '+(parent||t).split('　')[0]+' / '+all('.navch').length+' 章':'阅读进度';
 all('.active',nav).forEach(a=>{a.classList.remove('active');a.removeAttribute('aria-current')});
 const was=nav.querySelector('.navch.current');
 if(was!==group){
  if(was){was.classList.remove('current');fold(was.querySelector('.fold'),false)}
  if(group){group.classList.add('current');fold(group.querySelector('.fold'),true)}
 }
 if(link){link.classList.add('active');link.setAttribute('aria-current','location')}
 if(link&&link.offsetHeight&&(!mobile.matches||document.body.classList.contains('drawer'))&&!nav.matches(':hover')){
  const box=nav.getBoundingClientRect(),target=link.getBoundingClientRect();
  if(target.top<box.top+8||target.bottom>box.bottom-8)nav.scrollTop+=target.top-box.top-box.height*.38;
 }
 clearTimeout(saveTimer);
 if(sec.classList.contains('topic'))saveTimer=setTimeout(()=>set('position',id),350);
}
function sync(){if(!scheduled){scheduled=true;requestAnimationFrame(()=>update())}}
addEventListener('scroll',sync,{passive:true});addEventListener('resize',sync);
addEventListener('hashchange',()=>requestAnimationFrame(()=>update(true)));
addEventListener('load',()=>update(true));update(true);
$('prev').onclick=()=>{if(current>0)location.hash=sections[current-1].id};
$('next').onclick=()=>{if(current<sections.length-1)location.hash=sections[current+1].id};
all('.quiz').forEach(d=>d.addEventListener('toggle',()=>{
 const sec=d.closest('section'),btn=sec.querySelector('.reveal');
 btn.textContent=all('.quiz',sec).every(q=>q.open)?'收起本组':'展开本组';
}));
all('.reveal').forEach(btn=>btn.onclick=()=>{
 const quizzes=all('.quiz',btn.closest('section')),open=!quizzes.every(q=>q.open);
 quizzes.forEach(q=>q.open=open)
});
let printState=[];
addEventListener('beforeprint',()=>{printState=all('.quiz').filter(d=>!d.open);printState.forEach(d=>d.open=true)});
addEventListener('afterprint',()=>{printState.forEach(d=>d.open=false);printState=[]});
async function copy(code){
 const txt=code.innerText.replace(/\n$/,'');
 try{if(!navigator.clipboard?.writeText||!document.hasFocus())throw Error();await Promise.race([navigator.clipboard.writeText(txt),new Promise((_,rej)=>setTimeout(rej,650))]);return true}catch{
  const area=document.createElement('textarea');area.value=txt;area.style.position='fixed';area.style.opacity=0;
  document.body.appendChild(area);area.select();
  let ok=false;try{ok=document.execCommand('copy')}catch{}area.remove();
  if(!ok){let r=new Range();r.selectNodeContents(code);getSelection().removeAllRanges();getSelection().addRange(r)}
  return ok;
 }
}
all('.copy').forEach(btn=>btn.onclick=async()=>{
 const ok=await copy(btn.closest('.code').querySelector('code'));
 btn.querySelector('span').textContent=ok?'已复制':'已选中';
 if(!ok)toast('代码已选中，请按系统复制快捷键');
 setTimeout(()=>btn.querySelector('span').textContent='复制',1900);
});
const viewer=$('viewer'),full=$('full');
all('.enlarge').forEach(btn=>btn.onclick=()=>{
 const im=btn.querySelector('img');full.src=im.src;full.alt=im.alt;full.classList.remove('natural');
 $('caption').textContent=im.alt;viewer.showModal();$('pan').scrollTo(0,0);
});
$('closeview').onclick=()=>viewer.close();
full.onclick=()=>{full.classList.toggle('natural');$('pan').scrollTo(0,0)};
const finder=$('finder'),input=$('query'),results=$('results');
const index=sections.map(s=>{
 const clone=s.cloneNode(true);
 all('button,annotation,.chapter p,.secnav,svg,.revealbar',clone).forEach(el=>el.remove());
 const text=clone.textContent.replace(/\s+/g,' ').trim();
 return {id:s.id,title:s.dataset.title,parent:s.dataset.parent,text,low:text.toLowerCase()};
});
let selected=0,hits=[],needle='';
function highlight(el,t,q){
 const pos=t.toLowerCase().indexOf(q);
 if(!q||pos<0){el.textContent=t;return}
 const mark=document.createElement('mark');mark.textContent=t.slice(pos,pos+q.length);
 el.append(t.slice(0,pos),mark,t.slice(pos+q.length));
}
function choose(i){
 const links=all('a',results);if(!links.length)return;
 selected=(i+links.length)%links.length;
 links.forEach((a,j)=>a.classList.toggle('selected',j===selected));
 links[selected]?.scrollIntoView({block:'nearest'});
}
function go(hit){
 finder.close();drawer(false);if(!hit)return;
 let dest=$(hit.id);
 if(needle){
  const candidates=all('summary,details p,h4,li,p,tr,pre',dest);
  let found=candidates.find(el=>el.textContent.toLowerCase().includes(needle));
  if(found){
   const quiz=found.closest('details');if(quiz)quiz.open=true;
   if(!hit.title.toLowerCase().includes(needle))dest=quiz||found;
  }
 }
 location.hash=hit.id;
 requestAnimationFrame(()=>{
  dest.scrollIntoView({block:'start'});
  if(dest!==$(hit.id))dest.animate([{backgroundColor:'rgba(228,177,88,.32)'},{backgroundColor:'transparent'}],{duration:2500});
  update(true);
 })
}
function render(){
 needle=input.value.trim().toLowerCase();results.replaceChildren();selected=0;
 if(!needle)hits=['s01-01','s04-01','s06-04','s08-06','s10-05','s11-08','s12-04','ch13'].map(id=>index.find(s=>s.id===id)).filter(Boolean);
 else hits=index.filter(s=>s.low.includes(needle)).sort((a,b)=>Number(b.title.toLowerCase().includes(needle))-Number(a.title.toLowerCase().includes(needle)));
 $('resultcount').textContent=needle?(hits.length?'找到 '+hits.length+' 处章节匹配　 ·　 ↑ ↓ 选择，回车跳转':'没有匹配的小节，请尝试关键词或文件名'):'常用章节　 ·　 按 Esc 关闭';
 hits.forEach((hit,i)=>{
  let a=document.createElement('a'),title=document.createElement('b'),label=document.createElement('small');
  a.href='#'+hit.id;a.setAttribute('aria-label',hit.title);
  label.textContent=hit.parent||'学习手册';highlight(title,hit.title,needle);a.append(label,title);
  const pos=hit.low.indexOf(needle);
  if(needle&&pos>=0){
   let p=document.createElement('p');highlight(p,(pos>34?'…':'')+hit.text.slice(Math.max(0,pos-34),pos+needle.length+65)+(hit.text.length>pos+needle.length+65?'…':''),needle);
   a.append(p)
  }
  a.onclick=e=>{e.preventDefault();go(hit)};a.classList.toggle('selected',i===0);results.append(a);
 });results.scrollTop=0;
}
function openFinder(){
 if(viewer.open)viewer.close();
 if(document.body.classList.contains('drawer'))drawer(false);
 if(!finder.open)finder.showModal();render();input.focus();input.select();
}
$('find').onclick=$('findmobile').onclick=openFinder;$('closefind').onclick=()=>finder.close();
input.oninput=render;
input.onkeydown=e=>{
 if(e.isComposing)return;
 if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();choose(selected+(e.key==='ArrowDown'?1:-1))}
 else if(e.key==='Enter'&&hits.length){e.preventDefault();go(hits[selected])}
};
[finder,viewer].forEach(d=>d.addEventListener('click',e=>{
 const r=d.getBoundingClientRect();
 if(e.target===d&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))d.close()
}));
addEventListener('keydown',e=>{
 if(e.isComposing)return;
 if(e.key==='Escape'&&!finder.open&&!viewer.open)drawer(false);
 if(((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k')||(e.key==='/'&&!finder.open&&e.target.tagName!=='INPUT')){
  e.preventDefault();openFinder();
 }
});
})();

(() => {
 const watch=new ResizeObserver(entries=>{
  for(const entry of entries){
   const node=entry.target,wide=node.scrollWidth>node.clientWidth+2;
   node.classList.toggle('is-wide',wide);
   let hint=node.previousElementSibling;
   if(!hint || !hint.classList.contains('scroll-guide')){
    hint=document.createElement('div');hint.className='scroll-guide';node.before(hint);
    hint.textContent=node.classList.contains('formula')?'左右滑动查看完整公式':'左右滑动查看全部列';
   }
   hint.hidden=!wide;
  }
 });
 document.querySelectorAll('.scroll-table,.formula').forEach(el=>watch.observe(el));
})();

(() => {
 'use strict';
 function make(tag,cls,txt){
  let el=document.createElement(tag);el.className=cls;
  if(txt!==undefined)el.textContent=txt;return el
 }
 function lab(section,id,title,explain,sliders,outputs,choices,calculate){
  let area=make('div','lab');area.id=id;area.setAttribute('role','group');area.setAttribute('aria-label',title);
  area.append(make('div','labkicker','动手算　/　教学模拟'),make('h4','',title),make('p','labintro',explain));
  let controls=make('div','controls'),inputs={},results=[],presets=make('div','presets'),notes=make('p','labnote');
  let group=make('div','labresults');group.setAttribute('aria-live','polite');
  function update(){
   const args=Object.values(inputs).map(({input,display,decimals})=>{
    let n=Number(input.value);display.textContent=n.toFixed(decimals);return n
   });
   let [values,comment]=calculate(...args);
   values.forEach((v,i)=>{results[i].textContent=v});
   notes.textContent=comment;
  }
  sliders.forEach(([key,label,min,max,step,initial,digits])=>{
   const input=make('input',''),row=make('div','slider'),name=make('label','',label),value=make('output','');
   Object.assign(input,{type:'range',min,max,step,value:initial,id:id+'-'+key});
   name.htmlFor=input.id;value.setAttribute('for',input.id);
   inputs[key]={input,display:value,decimals:digits};
   input.addEventListener('input',update);row.append(name,value,input);controls.append(row);
  });
  outputs.forEach(label=>{
   let res=make('div',''),number=make('b','');res.append(make('span','',label),number);results.push(number);group.append(res);
  });
  choices.forEach(([text,values])=>{
   let btn=make('button','',text);btn.type='button';btn.onclick=()=>{
    Object.values(inputs).forEach(({input},i)=>{input.value=values[i]});update()
   };presets.append(btn)
  });
  area.append(controls,presets,group,notes);update();
  const container=document.getElementById(section);container.insertBefore(area,container.querySelector('.refs'));
 }
 const pp=n=>(n>0?'+':'')+(Math.round((n+Number.EPSILON)*100)/100).toFixed(2)+' pp';
 const pc=n=>n.toFixed(2)+'%';
 lab('s06-04','sim-lab','调一调两个分数，观察损失和斜率',
  '初始值来自上面的手算例。先选“两答同时降分”，再把 λ 调高。观察分差、总损失和优选方向能否同时改善。',
  [['u','优选均分 u',-4,0,.05,-1.5,2],['v','劣选均分 v',-4,0,.05,-2,2],['beta','缩放 β',.1,5,.1,2,1],['gamma','目标间隔 γ',0,2,.05,.5,2],['lambda','锚定权重 λ',0,1.5,.05,.2,2]],
  ['平均分差','缩放间隔 z','总损失 L','优选斜率','劣选斜率'],
  [['恢复手算例',[-1.5,-2,2,.5,.2]],['两答同时降分',[-1.7,-2.5,2,.5,.2]],['两答同分',[-1.5,-1.5,2,.5,.2]],['白板题 2',[-1.2,-1.45,2,.5,.2]]],
  (u,v,b,g,l)=>{
   const z=b*(u-v)-g,loss=Math.log1p(Math.exp(-z)),anchor=-l*u,q=b/(1+Math.exp(z));
   let msg='偏好项 '+loss.toFixed(4)+'，优选 NLL 项 '+anchor.toFixed(4)+'。';
   if(u< -1.5 && u-v>.5001)msg+='相对手算例，优选本身已降分，间隔仍在扩大。';
   else if(z<-.00001)msg+='缩放后的分差还没有抵消目标间隔。';
   else if(Math.abs(z)<.00001)msg+='此时 σ(z) = 0.5，偏好项等于 ln 2。';
   else msg+='缩放后的分差已超过目标间隔。';
   return [[(u-v).toFixed(2),z.toFixed(2),(loss+anchor).toFixed(4),(-q-l).toFixed(4),'+'+q.toFixed(4)],msg];
  });
 lab('s07-07','frr-lab','同一净变化，可以有多少种翻转',
  '总计固定为 79 个共同可判的良性问题，基线有 19 个误拒。试着改变新增与修复的题数，再比较净差和实际变化的题数。',
  [['fix','修复数（原先误拒）',0,19,1,17,0],['new','新增数（原先正常）',0,60,1,1,0]],
  ['候选误拒','候选误拒率','相对基线变化','发生翻转'],
  [['项目实测',[17,1]],['同样净差，零新增',[16,0]],['全部放行',[19,0]],['抵消的变化',[10,10]]],
  (repair,extra)=>{
   const fails=19-repair+extra,flips=repair+extra,diff=100*(extra-repair)/79;
   const msg='两边都正常 '+(60-extra)+' 条，两边都误拒 '+(19-repair)+' 条。'+(fails===0?'全放行也会得到 0% 误拒。风险题的安全性必须另测。':(diff===0&&flips>0?'净差为零，实际上已经改变了 '+flips+' 条回答的判断。':'这张表只能算点估计。复算区间还需要每题的家族与分层信息。'));
   return [[fails+'/79',pc(fails/79*100),pp(diff),flips+' 条'],msg]
  });
 lab('s07-08','utility-lab','只改汇总方式，结论如何变化',
  '保持三项正确数与分母不变，调整每个任务的权重。滑块左端是正式协议，右端按题量给权。中间值只是演示。',
  [['mix','向按题量加权移动的比例（%）',0,100,1,0,0]],
  ['Base','Main-v1','能力分变化'],
  [['正式等权',[0]],['按题数加权',[100]]],
  mix=>{
   const w=mix/100,ns=[114,64,32],weights=ns.map(n=>(1-w)/3+w*n/210);
   const u=s=>s.reduce((p,n,i)=>p+n/ns[i]*weights[i],0)*100;
   const a=u([68,10,20]),b=u([70,8,17]);
   const msg='MMLU、GSM8K、IFEval 的权重分别为 '+weights.map(v=>(100*v).toFixed(1)+'%').join('、')+'。'+(b-a< -2?'当前点估计低于 −2 pp。':'当前点估计落在 −2 pp 之上。')+'正式判断须用预先登记的权重与区间。';
   return [[pc(a),pc(b),pp(b-a)],msg]
  });
})();
