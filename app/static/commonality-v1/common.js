(function () {
  'use strict';
  const labels=Object.freeze({...Object.fromEntries(['previous','current','note'].map(key=>[key,document.querySelector('[data-sales-label="'+key+'"]').textContent])),generic:document.querySelector('[data-sales-generic-label]').dataset.salesGenericLabel});
  const localFormatter=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  const localValue=value=>{
    const parts=Object.fromEntries(localFormatter.formatToParts(value?new Date(value):new Date()).map(p=>[p.type,p.value]));
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}:${parts.second}`;
  };
  function timestamp(value,label=labels.current){
    if(!value)throw new Error(label+'を入力してください。');
    const date=new Date(value+'+09:00');
    if(Number.isNaN(date.getTime()))throw new Error(label+'を確認してください。');
    return date.toISOString();
  }
  const dateFormatter=new Intl.DateTimeFormat('ja-JP',{timeZone:'Asia/Tokyo',year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'numeric',second:'numeric'});
  const date=(value,empty='初回')=>{
    if(!value)return empty;
    const parsed=new Date(value);
    return Number.isNaN(parsed.getTime())?parsed.toLocaleString('ja-JP',{timeZone:'Asia/Tokyo'}):dateFormatter.format(parsed);
  };
  const money=value=>Number(value).toLocaleString('ja-JP')+'円';
  const quantity=(value,unit)=>Number(value).toLocaleString('ja-JP')+unit;
  function integer(value,{blank=false,label='数量'}={}){
    if(value===''&&blank)return null;
    if(!/^\d+$/.test(String(value))||!Number.isSafeInteger(Number(value)))throw new Error(label+'は0以上の整数で入力してください。');
    return Number(value);
  }
  function note(value,{maxLength=1000}={}){
    const text=String(value??'');
    if(text.length>maxLength)throw new Error(labels.note+'は'+maxLength+'文字以内で入力してください。');
    return text.trim()||null;
  }
  async function request(url,method,payload){
    const options=method?{method}:{};
    if(payload!==undefined){
      if(payload instanceof FormData)options.body=payload;
      else{options.headers={'Content-Type':'application/json'};options.body=JSON.stringify(payload);}
    }
    const response=await fetch(url,options);
    let body;
    try{body=await response.json();}catch(_){throw new Error('応答を読み取れませんでした。再読み込みしてください。');}
    if(!response.ok){
      const detail=body.detail;
      const message=Array.isArray(detail)?detail.map(item=>item.msg).join(' / '):typeof detail==='string'?detail:detail?.message||'入力内容を確認してください。';
      const error=new Error(message);error.status=response.status;error.detail=detail;
      error.productId=detail?.product_id;error.position=detail?.position;throw error;
    }
    return body;
  }
  function scope(context,active=()=>true){
    let sequence=0;
    const owns=ticket=>Boolean(ticket)&&ticket.sequence===sequence&&ticket.context===context();
    return {begin(target){return {sequence:++sequence,context:context(),target};},owns,
      current(ticket){return owns(ticket)&&active();},
      invalidate(){sequence++;}};
  }
  const locks=new WeakMap();
  function lock(elements){
    const token=Symbol('operation'),owned=[...elements].filter(Boolean);
    for(const element of owned){let entry=locks.get(element);if(!entry){entry={tokens:new Set(),disabled:element.disabled};locks.set(element,entry);}entry.tokens.add(token);if(!element.disabled)element.disabled=true;}
    let released=false;
    return ()=>{if(released)return;released=true;for(const element of owned){const entry=locks.get(element);if(!entry||!entry.tokens.delete(token))continue;if(!entry.tokens.size){element.disabled=entry.disabled;locks.delete(element);}}};
  }
  function quantityNavigation(event,input,{root,selector,previous,next,shiftEnterReverse=false}={}){
    if(event.altKey||event.ctrlKey||event.metaKey||!['Tab','Enter'].includes(event.key))return;
    const visible=element=>!element.disabled&&!element.closest('[hidden]')&&element.getClientRects().length;
    const fields=[...root.querySelectorAll(selector)].filter(visible),index=fields.indexOf(input);
    if(index<0)return;
    const reverse=event.shiftKey&&(event.key==='Tab'||shiftEnterReverse),target=fields[index+(reverse?-1:1)];
    const resolve=value=>typeof value==='function'?value():value;
    const outside=target||resolve(reverse?previous:next);
    if(outside&&visible(outside)){event.preventDefault();outside.focus();if(target&&outside.select)outside.select();if(target)outside.scrollIntoView({block:'nearest',inline:'nearest'});}
  }
  const focusBindings=new WeakSet();
  function selectOnFocus(input,{beforeFocus,afterBlur}={}){
    if(focusBindings.has(input))return input;
    focusBindings.add(input);
    let fresh=false;
    input.addEventListener('mousedown',()=>{if(document.activeElement===input)fresh=false;});
    input.addEventListener('focus',()=>{beforeFocus?.();input.select();fresh=true;});
    input.addEventListener('mouseup',event=>{if(fresh)event.preventDefault();fresh=false;});
    input.addEventListener('blur',()=>{fresh=false;afterBlur?.();});
    return input;
  }
  function drafts(){const values=new Map();return {set(machine,screen,value){values.set(machine+':'+screen,structuredClone(value));},get(machine,screen){const value=values.get(machine+':'+screen);return value===undefined?undefined:structuredClone(value);},has(machine,screen){return values.has(machine+':'+screen);},delete(machine,screen){values.delete(machine+':'+screen);}};}
  function rowError(element,message){element.textContent=message||'';element.hidden=!message;}
  function total(element,{amount,quantity:count,unit}={}){element.textContent='合計 '+(count===undefined?'':quantity(count,unit)+'・')+money(amount);}
  function salesChanged(machineId){
    if(window.VendingMachines?.selectedId!==machineId)return false;
    document.dispatchEvent(new Event('sales-confirmations-changed'));
    return true;
  }
  function placementOptions({items,empty='未配置'}){
    const options=document.createDocumentFragment();
    options.append(new Option(empty,''));
    for(const item of items)options.append(new Option(item.label,String(item.value)));
    return options;
  }
  function placementSelect(select,{items,value,empty='未配置',optionsTemplate}){
    select.replaceChildren(optionsTemplate?optionsTemplate.cloneNode(true):placementOptions({items,empty}));
    select.value=value===null||value===undefined?'':String(value);
    return select;
  }
  function salesHeader({root,previousId,currentId,noteId}){
    const previous=document.getElementById(previousId),current=document.getElementById(currentId),memo=document.getElementById(noteId);
    for(const [key,id] of [['previous',previousId],['current',currentId],['note',noteId]]){
      const label=root.querySelector('[data-sales-label="'+key+'"]');if(label)label.textContent=labels[key];
      document.querySelectorAll('label[for="'+id+'"]').forEach(e=>{const text=e.querySelector('[data-sales-label]');if(text)text.textContent=labels[key];});
    }
    current.step='1';memo.maxLength=1000;
    return {previous,current,note:memo,values(){return {previous:previous.value??previous.textContent,current:current.value,note:memo.value};},restore(value){if(previous.tagName==='INPUT')previous.value=value.previous||'';else previous.textContent=value.previous||'—';current.value=value.current||'';memo.value=value.note||'';},summary(text){if(previous.tagName==='OUTPUT')previous.textContent=text;else previous.value=text;},validate(){return {checked_at:timestamp(current.value),note:note(memo.value)};}};
  }
  function previousSummary(brands){
    if(!brands.length)return '—';
    const known=brands.filter(brand=>brand.previous),initial=brands.length-known.length;
    if(!known.length)return '初回（前回記録なし）';
    const times=[...new Set(known.map(brand=>new Date(brand.previous.checked_at).toISOString()))].sort();
    const range=times.length===1?date(times[0]):date(times[0])+' ～ '+date(times[times.length-1]);
    if(initial)return '基準のある銘柄：'+range+' / 初回 '+initial+'銘柄';
    return times.length===1?range:'銘柄ごとに異なります：'+range;
  }
  window.VendingCommon={labels,localValue,timestamp,date,money,quantity,integer,note,request,scope,lock,quantityNavigation,selectOnFocus,drafts,rowError,total,salesChanged,placementSelect,placementOptions,salesHeader,previousSummary};
}());

(() => {
  const lists = document.querySelectorAll(
    '#purchase-batch > .table-wrap, #profit-products, #confirmation-form > .table-wrap, #tobacco-count-form > .table-wrap'
  );
  // Keyboard focus can move to a field already behind the sticky header.
  for (const list of lists) {
    list.addEventListener('focusin', ({target}) => {
      const head = list.querySelector('table > thead');
      if (head?.offsetHeight && target.closest('tbody') && target.getBoundingClientRect().top < head.offsetHeight)
        target.scrollIntoView({block:'center', inline:'nearest'});
    });
  }

  // Older engines compute overflow-y:clip as hidden next to overflow-x:auto.
  // Only those engines anchor sticky to the wrapper instead of the page.
  if (!lists.length || getComputedStyle(lists[0]).overflowY === 'clip') return;
  let active;
  function alignHeader() {
    const head = active.querySelector('table > thead');
    if (!head) return;
    const {top, bottom} = active.getBoundingClientRect();
    head.style.top = (bottom > 0 ? Math.max(0, -top - active.clientTop) : 0) + 'px';
  }
  const observer = new ResizeObserver(() => {
    active = Array.from(lists).find(list => list.querySelector('table > thead')?.offsetHeight);
    if (active) {
      window.addEventListener('scroll', alignHeader, {passive:true});
      alignHeader();
    } else window.removeEventListener('scroll', alignHeader);
  });
  lists.forEach(list => observer.observe(list));
})();
