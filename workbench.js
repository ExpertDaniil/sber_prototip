const $=id=>document.getElementById(id);
const fmt=new Intl.NumberFormat('ru-RU');
const rub=n=>n==null?'—':fmt.format(n)+' ₽';
const sec=n=>n==null?'—':fmt.format(Math.round(n*10)/10)+' с';
const mode=t=>t.mode==='manual'?'Вручную':'С GigaChat';
const names={N:'Северная бумага',O:'Офисный склад',T:'Тираж',review:'На уточнение'};
const key='a4-procurement-exercise';
let pair=null, busy=false;
function node(tag,text){const e=document.createElement(tag);if(text!=null)e.textContent=text;return e}
function section(title){const s=node('section');s.append(node('h2',title));$('body').append(s);return s}
function button(parent,title,fn,primary=false){const b=node('button',title);b.type='button';b.onclick=fn;if(primary)b.className='primary';parent.append(b)}
function table(parent,headers,rows){const d=node('div');d.className='scroll';const tbl=node('table');const tr=node('tr');headers.forEach(h=>tr.append(node('th',h)));tbl.append(tr);rows.forEach(row=>{const r=node('tr');row.forEach(v=>r.append(node('td',v)));tbl.append(r)});d.append(tbl);parent.append(d)}
function evidence(parent,rows){table(parent,['Поставщик','Расчёт, ₽','Итого','Проверка'],rows.map(r=>[r.supplier,r.formula,rub(r.total),r.issues.join(', ')||'Все обязательные условия выполнены']))}
async function request(path,body){const res=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});const data=await res.json();if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'Проверьте поля и повторите.');return data}
async function job(task,message='Сохраняем…'){if(busy)return;busy=true;$('error').textContent='';$('status').textContent=message;
 document.querySelectorAll('button').forEach(b=>b.disabled=true);
 try{pair=await task();localStorage.setItem(key,pair.id);draw()}catch(e){$('error').textContent=e.message}
 finally{busy=false;$('status').textContent='';document.querySelectorAll('button').forEach(b=>b.disabled=false)}}
function act(action,fields={}){const automatic=action==='begin' && pair.trials[pair.current].mode==='gigachat';
 job(async()=>{const r=await request('/exercises/'+pair.id,{rev:pair.rev,action,...fields});
 if(!automatic)return r;
 pair=r;draw();
 return request('/exercises/'+r.id,{rev:r.rev,action:'agent'})},action==='agent'||automatic?'GigaChat читает КП. Платформа проверяет поля и тарифы…':undefined)}
function exportPair(){const url=URL.createObjectURL(new Blob([JSON.stringify(pair,null,2)],{type:'application/json'}));const a=node('a');a.href=url;a.download='закупка-'+pair.id.slice(0,8)+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
$('example').ontoggle=async()=>{
 if(!$('example').open || $('example-body').childNodes.length)return;
 const target=$('example-body');target.append(node('p','Загружаем пример…'));
 try{const x=await request('/worked-example');target.replaceChildren(node('h3','Условия до переговоров'));evidence(target,x.before);
 target.append(node('p','У «Офисного склада» уже есть допустимое предложение. У «Северной бумаги» закупщик уточняет, можно ли удешевить доставку и уложиться в три дня.'),node('p',x.reply.doc+' · '+x.reply.text));evidence(target,x.after);
 target.append(node('p','После уточнения «Северная бумага» предлагает 78 000 ₽, на 1 200 ₽ дешевле доступной альтернативы. Разница 4 000 ₽ относится только к двум версиям её собственного КП. Эффект автоматизации измеряется отдельно.'))}
 catch(e){target.textContent=e.message}
};
function timeline(parent,t){const d=node('details');d.append(node('summary','Журнал действий · '+t.events.length));const list=node('ol');for(const e of t.events)list.append(node('li',sec(e.at)+' · '+e.who+' · '+e.text));d.append(list);parent.append(d)}
function report(){const s=section('Итог закупщика и агента');const [m,g]=['manual','gigachat'].map(m=>pair.trials.find(t=>t.mode===m));const ts=[m,g];
 const comparable=ts.every(t=>t.result.verified) && g.agent_table && !g.errors;
 s.append(node('h3',comparable?'Обе закупки прошли проверку':'По этому прогону нельзя оценить выигрыш во времени'));
 for(const t of pair.trials){
   const r=t.result, why=[];
   if(t.mode==='gigachat' && !t.agent_table)why.push('агент не подготовил сравнение');
   if(t.errors)why.push('ошибок обработки: '+t.errors);
   if(r.supplier==='review')why.push('закупщик передал заявку на уточнение');
   else if(r.entered!==r.actual)why.push('введено '+rub(r.entered)+', по письму '+rub(r.actual));
   const row=r.comparison.find(x=>x.code===r.supplier);
   if(row?.issues.length)why.push(row.issues.join(', '));
   s.append(node('p',mode(t)+' · '+(why.length?why.join('. '):names[r.supplier]+' за '+rub(r.actual))+'. Лучший допустимый вариант: '+r.best_supplier+' за '+rub(r.benchmark)+'.'));
 }
 table(s,['Показатель','Вручную','С GigaChat'],[
 ['Заявка',...ts.map(t=>t.variant)],['Решение',...ts.map(t=>names[t.result.supplier])],['Сумма в решении',...ts.map(t=>rub(t.result.entered))],
 ['Цена по КП',...ts.map(t=>rub(t.result.actual))],['Доплата к лучшему допустимому КП',...ts.map(t=>rub(t.result.premium))],
 ['Условия и арифметика',...ts.map(t=>t.result.verified?'Подтверждены':'Есть расхождение или уточнение')],
 ['Время до решения',...ts.map(t=>sec(t.result.wall))],['Паузы участника',...ts.map(t=>sec(t.paused))],
 ['Ожидание обработчика модели',...ts.map(t=>sec(t.wait))],['Рабочее окно без пауз и ожидания модели',...ts.map(t=>sec(t.result.work))],
 ['Сбои модели',...ts.map(t=>String(t.errors))]]);
 const good=ts.every(t=>t.result.verified) && g.agent_table && !g.errors;
 s.append(node('p',good?'Разница рабочего окна (вручную минус с агентом): '+sec(m.result.work-g.result.work)+'. Изменение доплаты к лучшему КП: '+rub(g.result.premium-m.result.premium)+'. Одна учебная пара.':'Пара требует разбора. Для вывода о выигрыше нужны два корректных решения и успешная обработка писем моделью.'));
 s.append(node('p','Рабочее окно — оценка по таймеру. Неотмеченные перерывы входят в него. Одна пара показывает результат этих двух попыток.'));
 for(const t of pair.trials){const box=section(mode(t)+' · заявка '+t.variant);evidence(box,t.result.comparison);box.append(node('p','Лучшее достижимое после уточнения: '+t.result.best_supplier+' · '+rub(t.result.benchmark)+'.'));if(t.result.note)box.append(node('p','Комментарий: '+t.result.note));timeline(box,t)}
 const out=section('Отчёт эксперимента');button(out,'Сохранить JSON с письмами и решениями',exportPair,true);button(out,'Печать / PDF',()=>print());
 button(out,'Начать новую пару',()=>{localStorage.removeItem(key);location.reload()})}
function draw(){const area=$('body');area.replaceChildren();$('setup').hidden=true;
 $('example').hidden=true;if(pair.trials.every(t=>t.status==='done')){report();return}
 const t=pair.trials[pair.current],s=section('Часть '+(pair.current+1)+' из 2 · '+mode(t)+' · заявка '+t.variant);
 s.append(node('p',pair.brief));
 if(t.status==='ready'){s.append(node('p','Отсчёт начнётся при открытии входящих писем. На время перерыва нажмите «Пауза».'));button(s,t.mode==='gigachat'?'Начать замер и поручить сравнение агенту':'Прочитать три предложения и выбрать поставщика',()=>act('begin'),true);return}
 if(t.status==='paused'){button(s,'Продолжить замер',()=>act('resume'),true);return}
 button(s,'Пауза',()=>act('pause'));const inbox=section('Входящие предложения'),grid=node('div');grid.className='letters';inbox.append(grid);
 for(const d of t.letters){const c=node('article');c.className='card';c.append(node('small','КП '+d.doc),node('h3',d.supplier),node('p',d.text));grid.append(c)}
 if(!t.revised)button(inbox,'Запросить у «Северной бумаги» цену и дату попутного рейса',()=>act('freight'));
 if(t.mode==='gigachat'){const agent=section('Подготовка сравнения');const err=t.events.at(-1);if(err?.who==='Ошибка обработки')agent.append(node('p',err.text));
 if(t.agent_table){evidence(agent,t.agent_table);const best=t.agent_table.filter(r=>!r.issues.length).sort((a,b)=>a.total-b.total)[0];agent.append(node('p','Рекомендация: '+best.supplier+', '+rub(best.total)+'. Поля проверены. Модель: '+t.model))}
 else button(agent,'Поручить агенту прочитать письма и сравнить условия',()=>act('agent'),true)}
 const decision=section('Ваше решение');
 const last=t.events.at(-1);if(last?.who==='Проверка решения'){const warning=node('p',last.text);warning.setAttribute('role','alert');warning.style.color='#882f1d';decision.append(warning);requestAnimationFrame(()=>decision.scrollIntoView({block:'center'}))}
 decision.append(node('p','Выберите поставщика и укажите сумму за все 200 пачек вместе с доставкой.'));
 const form=node('form');form.className='actions';const select=node('select');const empty=new Option('Выберите поставщика','');select.add(empty);Object.entries(names).forEach(([k,v])=>select.add(new Option(v,k)));select.required=true;
 const total=node('input');total.type='number';total.min=0;total.step=1;total.required=true;const note=node('input');note.maxLength=400;
 for(const [name,input] of [['Поставщик',select],['Полная цена с доставкой, ₽',total],['Основание решения',note]]){const l=node('label',name);l.append(input);form.append(l)}
 select.onchange=()=>{total.required=select.value!=='review';total.disabled=!total.required;note.required=!total.required};
 form.append(node('button','Зафиксировать решение'));form.onsubmit=e=>{e.preventDefault();act('finish',{supplier:select.value,total:select.value==='review'?null:Number(total.value),note:note.value})};decision.append(form);timeline(decision,t)}
$('new').onsubmit=e=>{e.preventDefault();job(()=>request('/exercises',Object.fromEntries(new FormData(e.target))))};
const current=localStorage.getItem(key);if(current)job(async()=>{try{return await request('/exercises/'+current)}catch(e){localStorage.removeItem(key);throw e}});
