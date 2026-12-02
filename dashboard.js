const byId = id => document.getElementById(id);
const names = {1:'Обычная закупка',2:'Дорогая доставка',3:'Не хватает бумаги',4:'Истекло КП'};
const order = ['2A','2B','1A','1B','3A','3B','4A','4B'];
const money = v => new Intl.NumberFormat('ru-RU').format(v)+' ₽';
const key = 'a4-series-v1';
let series = null;
let busy = false;

async function post(path, body) {
  const response = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if (!response.ok) throw new Error('Сервер приложения вернул HTTP '+response.status+'. Проверьте терминал запуска.');
  return await response.json();
}
function persist() { try { localStorage.setItem(key,JSON.stringify(series)); } catch {} }
function lock(value) {
  busy=value;
  for (const id of ['mode','start','diagnose']) byId(id).disabled=value;
}
function modeHint() {
  byId('hint').textContent=byId('mode').value==='replay'?'Учебные данные. Можно запустить сразу, ключ не требуется.':
    'Будут реальные обращения к GigaChat: до 12 запросов генерации за серию. Проверка соединения расходует один короткий запрос.';
}
function draw() {
  if (!series) return;
  const rows=series.rows;
  byId('report').hidden=false;
  byId('progress').value=rows.length;
  byId('download').disabled=!rows.length;
  byId('status').textContent=(series.mode==='replay'?'Симулятор':'GigaChat')+' · Проверено '+rows.length+' из 8. Совпало с ожидаемым решением: '+rows.filter(r=>r.passed).length+'. '+(series.message||'');
  byId('rows').replaceChildren();
  for (const r of rows) {
    const details=document.createElement('details'), summary=document.createElement('summary');
    const q=r.quotes.at(-1), verdict={recommend:'Можно одобрить',review:'Нужен закупщик',error:'Ошибка GigaChat',blocked:'Решение заблокировано'}[r.conclusion]||'Проверить результат';
    summary.textContent=r.case+' · '+names[r.case[0]]+' · '+verdict;
    const cost=document.createElement('small');cost.textContent=r.cost===null?'':money(r.cost);
    summary.append(cost);details.append(summary);
    const facts=document.createElement('p');
    facts.textContent='Заказ '+r.qty+' пачек · в наличии '+q.stock+' · лимит '+money(r.budget)+'. '+r.quotes.map(i=>'КП v'+i.version+' — '+money(i.total)+' (доставка '+money(i.shipping)+')').join(' → ')+'.';
    const events=document.createElement('ol');
    for (const e of r.events) {
      const item=document.createElement('li'), actor=document.createElement('b');
      actor.textContent=e.who+' · ';item.append(actor,document.createTextNode(e.text));events.append(item);
    }
    details.append(facts,events);details.open=!r.passed || (rows.length===1);byId('rows').append(details);
  }
  byId('start').textContent=series.mode===byId('mode').value && (rows.length<8 || rows.at(-1)?.conclusion==='error')?'Продолжить прогон':'Прогнать 8 закупок';
}
async function diagnose() {
  if(busy)return;lock(true);
  const el=byId('checkmsg');el.textContent='Проверяем OAuth и ответ модели…';
  try {
    const result=await post('/connection',{});
    el.textContent=result.message;el.className=result.ok?'muted':'alert';
    byId('ca').hidden=!/TLS|CA_FILE/.test(result.message);
  } catch(e) {el.textContent=e.message;el.className='alert';}
  finally{lock(false);}
}
async function execute() {
  if(busy)return;lock(true);
  const mode=byId('mode').value;
  if (!series || series.mode!==mode || (series.rows.length===8 && series.rows.at(-1)?.conclusion!=='error')) series={mode,rows:[],message:''};
  // Keep the failed case visible until the user explicitly retries.
  if(series.rows.at(-1)?.conclusion==='error')series.rows.pop();
  try{
    while(series.rows.length<8) {
      const code=order[series.rows.length];
      series.message='В работе: '+code+' · '+names[code[0]]+'…';draw();
      const row=await post('/simulate',{case:code,mode});series.rows.push(row);
      if(row.conclusion==='error'){
        series.message='Серия остановилась на ошибке. Устраните причину и продолжите с этой закупки.';
        break;
      }
      series.message='';persist();draw();
    }
  } catch(e){series.message=e.message;}
  finally{persist();draw();lock(false);}
}
byId('mode').onchange=()=>{modeHint();draw();};
byId('diagnose').onclick=diagnose;
byId('start').onclick=execute;
byId('download').onclick=()=>{
  const url=URL.createObjectURL(new Blob([JSON.stringify(series,null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='a4-'+series.mode+'-scenarios.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};
try{series=JSON.parse(localStorage.getItem(key));if(series)byId('mode').value=series.mode;}catch{series=null;}
modeHint();draw();
fetch('/comparison').then(r=>r.json()).then(data=>{byId('compare').textContent=data.message;}).catch(()=>{});
