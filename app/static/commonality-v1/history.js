(function () {
  'use strict';
  const C=window.VendingCommon;
  const visible=element=>Boolean(element&&!element.closest('[hidden]'));
  function loader({context,active=()=>true,onError=()=>{}}){
    const gate=C.scope(context,active);
    async function load(target,fetchSaved,render){
      const ticket=gate.begin(target);
      try{const saved=await fetchSaved();if(!gate.current(ticket))return false;render(saved);return true;}
      catch(error){if(gate.current(ticket))onError(error);return false;}
    }
    const invalidate=()=>gate.invalidate();
    document.addEventListener('vending-machine-selected',invalidate);
    const observer=new MutationObserver(records=>{if(!active()||records.some(record=>record.oldValue===null))invalidate();});
    for(const id of ['panel-sales','panel-history']){const panel=document.getElementById(id);if(panel)observer.observe(panel,{attributes:true,attributeFilter:['hidden'],attributeOldValue:true});}
    return {load,begin:target=>gate.begin(target),current:ticket=>gate.current(ticket),invalidate};
  }
  function recordRow({id,attribute,values,canceled=false}){
    const row=document.createElement('tr');row.dataset[attribute]=String(id);row.classList.toggle('is-canceled',canceled);
    for(const value of values){const cell=document.createElement('td');cell.textContent=value;row.append(cell);}return row;
  }
  function empty(body,message,columns){const row=document.createElement('tr'),cell=document.createElement('td');row.className='history-empty';cell.colSpan=columns;cell.textContent=message;row.append(cell);body.append(row);return row;}
  function revision({title,render,onError=()=>{}}){
    const detail=document.createElement('details'),summary=document.createElement('summary');summary.textContent=title;detail.append(summary);let rendered=false;
    detail.addEventListener('toggle',()=>{if(!detail.open||rendered)return;try{render(detail);rendered=true;}catch(error){[...detail.children].filter(child=>child!==summary).forEach(child=>child.remove());if(detail.isConnected&&visible(detail))onError(error);}});return detail;
  }
  // Shared latest-selection and scroll policy. Saved business values are only
  // rendered by adapters; this component never derives sale periods or totals.
  function History({list,detail,context,onError}){
    let selected=null;
    const active=()=>visible(list),gate=loader({context,active,onError:error=>onError(error.message)});
    function expanded(){list.querySelectorAll('[data-history-detail]').forEach(button=>button.setAttribute('aria-expanded',String(!detail.hidden&&button.dataset.historyDetail===String(selected))));}
    function clear(){detail.hidden=true;delete detail.dataset.recordId;delete detail.dataset.scrollTarget;detail.style.removeProperty('--history-top-gap');detail.querySelectorAll('tbody').forEach(body=>body.replaceChildren());}
    function reset(){gate.invalidate();selected=null;clear();list.setAttribute('aria-busy','false');expanded();}
    async function show(id,load,render,{scroll=true}={}){
      if(!active())return false;
      const ticket=gate.begin(id);selected=id;clear();expanded();list.setAttribute('aria-busy','true');
      try{
        const saved=await load();if(!gate.current(ticket))return false;
        const top=list.scrollTop,left=list.scrollLeft;render(saved);if(scroll)detail.dataset.scrollTarget='';detail.hidden=false;detail.dataset.recordId=String(id);list.scrollTop=top;list.scrollLeft=left;expanded();
        await new Promise(requestAnimationFrame);if(!gate.current(ticket))return false;
        if(scroll){let offset=12;document.querySelectorAll('body > header,[data-fixed-header]').forEach(header=>{const rect=header.getBoundingClientRect();if(['fixed','sticky'].includes(getComputedStyle(header).position)&&rect.top<=0&&rect.bottom>0)offset=Math.max(offset,rect.bottom+12);});detail.style.setProperty('--history-top-gap',offset+'px');window.scrollTo({top:Math.max(0,window.scrollY+detail.getBoundingClientRect().top-offset),behavior:'auto'});}return true;
      }catch(error){if(gate.current(ticket)){clear();onError(error.message);}return false;}
      finally{if(gate.current(ticket)){list.setAttribute('aria-busy','false');expanded();}}
    }
    function actions(id,load,render,extra=[]){
      const cell=document.createElement('td'),buttons=document.createElement('div');buttons.className='action-cell__buttons';
      for(const item of [{label:'詳細',click:()=>show(id,load,render),detail:true},...extra]){const button=document.createElement('button');button.type='button';button.textContent=item.label;button.className='table-button'+(item.danger?' table-button--danger':'');button.addEventListener('click',item.click);if(item.detail){button.dataset.historyDetail=id;button.setAttribute('aria-controls',detail.id);button.setAttribute('aria-expanded','false');}buttons.append(button);}cell.append(buttons);return cell;
    }
    document.addEventListener('vending-machine-selected',reset);
    const observer=new MutationObserver(records=>{if(!active()||records.some(record=>record.oldValue===null))reset();});
    for(const id of ['panel-sales','panel-history']){const panel=document.getElementById(id);if(panel)observer.observe(panel,{attributes:true,attributeFilter:['hidden'],attributeOldValue:true});}
    return {reset,show,actions,get selected(){return selected;}};
  }
  History.loader=loader;History.recordRow=recordRow;History.empty=empty;History.revision=revision;
  window.VendingHistory=History;
}());
