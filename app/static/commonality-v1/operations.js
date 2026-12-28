(function () {
  "use strict";
  const el = (id) => document.getElementById(id);
  const C=window.VendingCommon;
  const header=C.salesHeader({root:el("confirmation-form"),previousId:"confirmation-previous",currentId:"confirmation-current",noteId:"confirmation-note"});
  const state = { editor:null, editBusy:false, editSequence:0, resetNormalStart:false, machineId: null, machines:[], products: [], internal: [], display: [], previous: null,
    historical:false, pastRows:null, pastPeriod:null, normalPeriod:null, pastSequence:0, normalSequence:0, lastCarried:new Map(), drafts:{normal:new Map()}, ready: false, inputMachineId:null, saving: false, generation: 0 };
  const historyView=window.VendingHistory({list:el('beverage-history-list'),detail:el('confirmation-detail'),context:()=>state.machineId+':'+state.generation,onError:message=>status(message,'error')});
  const machineDrafts=C.drafts(),machineLocks=new Set();
  const historyActive=()=>!el('beverage-history-list').closest('[hidden]');
  const editorLoader=window.VendingHistory.loader({context:()=>state.machineId+':'+state.generation,active:historyActive,onError:error=>status(error.message,'error')});
  const revisionLoader=window.VendingHistory.loader({context:()=>state.machineId+':'+state.generation,active:()=>historyActive()&&el('history-revisions').open,onError:error=>status(error.message,'error')});
  const historyMutation=window.VendingHistory.loader({context:()=>state.machineId,active:historyActive});
  const inputActive=()=>!el('confirmation-form').closest('[hidden]'),inputMutation=C.scope(()=>state.machineId,inputActive),committedInputs=new Set(),pendingInputRelease=new Map();
  let revisionTarget=null,historyOwner=null;
  const committedEditors=new WeakSet(),pendingHistoryRefresh=new Map();let historyCommitSequence=0,historyRefreshOwner=null;
  const historyRefreshLoader=window.VendingHistory.loader({context:()=>state.machineId+':'+state.generation+':'+(pendingHistoryRefresh.get(state.machineId)||0),active:historyActive});
  function clearCommittedEditor(){if(historyActive()&&state.editor&&committedEditors.has(state.editor)){state.editor=null;el('history-editor').hidden=true;delete el('history-editor').dataset.recordId;}}
  function salesCommitted(mid){pendingHistoryRefresh.set(mid,++historyCommitSequence);C.salesChanged(mid);refreshHistoryIfNeeded();}
  function invalidateHistoryRefresh(){historyRefreshLoader.invalidate();historyRefreshOwner?.release();historyRefreshOwner=null;}
  async function refreshHistoryIfNeeded(){
    const mid=state.machineId;if(!historyActive()||state.editBusy||state.saving||!pendingHistoryRefresh.has(mid))return;
    if(historyRefreshOwner&&historyRefreshLoader.current(historyRefreshOwner.ticket))return;
    const ticket=historyRefreshLoader.begin(mid),version=pendingHistoryRefresh.get(mid),release=C.lock(el('panel-history').querySelectorAll('button,input,select,textarea')),owner={ticket,release};historyRefreshOwner=owner;
    try{const records=await request('/api/sales-confirmations?vending_machine_id='+mid);if(!historyRefreshLoader.current(ticket))return;clearCommittedEditor();renderHistory(records);if(pendingHistoryRefresh.get(mid)===version)pendingHistoryRefresh.delete(mid);}
    catch(error){if(historyRefreshLoader.current(ticket))status('保存済みの履歴を更新できませんでした。履歴を再読み込みしてください。 '+error.message,'error');}
    finally{release();if(historyRefreshOwner===owner)historyRefreshOwner=null;}
  }
  function invalidateHistory(){editorLoader.invalidate();revisionLoader.invalidate();historyMutation.invalidate();revisionTarget=null;el('history-revisions').open=false;el('history-revisions').hidden=true;}
  function historyLock(){const owner=Symbol('history');machineBusy(owner,true);const release=C.lock(el('panel-history').querySelectorAll('button,input,select,textarea'));return ()=>{release();machineBusy(owner,false);};}
  const placementDrafts=new Map(),placementBusy=new Map(),placementGates=new Map();
  function invalidatePlacement(){placementGates.forEach(gate=>gate.invalidate());}
  function placementGate(key){if(!placementGates.has(key)){const grid=el(key.split(":")[1]==="internal"?"internal-slot-grid":"display-slot-grid");placementGates.set(key,C.scope(()=>state.machineId,()=>!grid.closest("[hidden]")));}return placementGates.get(key);}
  let placementEditing=false;
  function placementView(editing=placementEditing){
    placementEditing=editing;
    const tobacco=state.machines.find(m=>m.id===state.machineId)?.machine_type==='tobacco';
    el('placement-overview').hidden=tobacco||editing;
    el('placement-editor').hidden=tobacco||!editing;
    el('placement-edit-open').hidden=editing;
    el('placement-edit-back').hidden=!editing;
    window.VendingTobacco.setPlacementEditing(editing);
  }
  function resetPlacementAndHistory(){
    historyView.reset();invalidateHistory();state.internal=[];state.display=[];
    for(const id of ['display-overview-grid','display-slot-grid','internal-slot-grid','confirmation-history-body','confirmation-detail-body'])el(id).replaceChildren();
    placementView(false);
  }
  function machineBusy(owner,value){if(value)machineLocks.add(owner);else machineLocks.delete(owner);document.querySelectorAll('#machine-tabs button,#machine-add-open').forEach(b=>b.disabled=machineLocks.size>0);}
  function machineTabs(){const list=el('machine-tabs');list.replaceChildren();state.machines.forEach((m,i)=>{const b=node('button',m.name,'tab-button');b.type='button';b.id='machine-tab-'+m.id;b.dataset.machineId=m.id;b.setAttribute('role','tab');b.setAttribute('aria-controls','machine-workspace');b.setAttribute('aria-selected',String(m.id===state.machineId));b.tabIndex=m.id===state.machineId?0:-1;b.addEventListener('click',()=>selectMachine(m.id).catch(e=>status(e.message,'error')));b.addEventListener('keydown',event=>{const keys={ArrowRight:(i+1)%state.machines.length,ArrowLeft:(i+state.machines.length-1)%state.machines.length,Home:0,End:state.machines.length-1};if(event.altKey||event.ctrlKey||event.metaKey||keys[event.key]===undefined)return;event.preventDefault();const next=state.machines[keys[event.key]];selectMachine(next.id).then(()=>el('machine-tab-'+state.machineId).focus()).catch(e=>status(e.message,'error'));});list.append(b);});el('machine-workspace').setAttribute('aria-labelledby','machine-tab-'+state.machineId);machineBusy('render',false);}
  const draftKeys=['historical','pastRows','pastPeriod','normalPeriod','pastSequence','normalSequence','lastCarried','drafts','resetNormalStart','previous'];
  function captureMachine(){if(state.inputMachineId!==state.machineId||committedInputs.has(state.machineId)||state.machines.find(machine=>machine.id===state.machineId)?.machine_type!=="beverage")return;rememberInput();const fields=header.values();machineDrafts.set(state.machineId,"input",{data:structuredClone(Object.fromEntries(draftKeys.map(k=>[k,state[k]]))),fields,candidateIds:pastCandidateProducts().map(p=>p.id),showUnplaced:el('confirmation-show-unplaced').checked});}
  function restoreMachine(saved){const freshPrevious=state.previous;Object.assign(state,structuredClone(saved.data));syncPastRows(new Set(saved.candidateIds));el('confirmation-historical').checked=state.historical;el('confirmation-show-unplaced').checked=saved.showUnplaced;updateMode();header.restore(saved.fields);paintInput();if(freshPrevious!==state.previous)status('この機械の確認記録が更新されています。入力を保持しました。期間を確認してください。','error');}
  async function selectMachine(mid,internal=false){if(mid===state.machineId)return;if(!internal&&machineLocks.size)return;if((state.editor&&!committedEditors.has(state.editor))||window.VendingTobacco.isEditing()){status('履歴の編集中です。保存または編集を閉じてから自販機を切り替えてください。','error');return;}if(pendingInputRelease.has(state.machineId)){pendingInputRelease.get(state.machineId)();pendingInputRelease.delete(state.machineId);}captureMachine();state.inputMachineId=null;state.machineId=mid;resetPlacementAndHistory();machineBusy('loading',true);machineTabs();notifyMachine();state.editor=null;el('history-editor').hidden=true;el('history-revisions').hidden=true;state.previous=null;state.historical=false;state.drafts={normal:new Map()};state.pastRows=null;state.pastPeriod=null;state.normalPeriod=null;state.lastCarried=new Map();el('confirmation-input-body').replaceChildren();el('confirmation-form').reset();el('confirmation-current').value=localValue();el('confirmation-detail').hidden=true;try{await reload(true);if(state.ready&&machineDrafts.has(mid,"input"))restoreMachine(machineDrafts.get(mid,"input"));}finally{machineBusy('loading',false);}}
  function notifyMachine(){const m=state.machines.find(m=>m.id===state.machineId);if(m)document.dispatchEvent(new CustomEvent('vending-machine-selected',{detail:{id:m.id,name:m.name,machine_type:m.machine_type}}));}
  window.VendingMachines={setBusy:machineBusy,select:selectMachine,get selectedId(){return state.machineId;},get selectedMachine(){return state.machines.find(m=>m.id===state.machineId)||null;}};
  const money=C.money;
  const dateText=C.date;
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function status(message, type) {
    window.showVendingNotification("operations", message, type);
  }
  async function request(url,method,payload){
    const owner=Symbol('request');if(method)machineBusy(owner,true);
    try{return await C.request(url,method,payload);}finally{if(method)machineBusy(owner,false);}
  }
  const localValue=C.localValue;
  const timestamp=C.timestamp;
  function option(select, value, text) {
    const item = node("option", text);
    item.value = String(value);
    select.appendChild(item);
  }
  function temperature(value) {
    return node("span", value || "未設定", value ? "temperature-" + value.toLowerCase() : "");
  }
  const quantity=value=>C.integer(value,{label:"販売本数"});
  function productLabel(product) {
    const name = product.name.trim();
    const capacity = String(product.capacity || "").trim();
    if (!capacity) return name;
    const compact = (value) => value.normalize("NFKC").replace(/\s+/g, "").toLowerCase();
    const normalized = compact(capacity);
    const escaped = normalized.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const pattern = new RegExp((/^\d/.test(normalized) ? "(^|[^\\d.])" : "") + escaped +
      (/[a-z\d]$/.test(normalized) ? "(?![a-z\\d])" : ""));
    return pattern.test(compact(name)) ? name : name + " " + capacity;
  }
  function placedProductIds() {
    return new Set(state.internal.filter(slot=>slot.product).map(slot=>slot.product.id));
  }
  function filterInputRows() {
    const placed = placedProductIds();
    const showUnplaced = el("confirmation-show-unplaced").checked;
    el("confirmation-input-body").querySelectorAll("tr[data-product-id]").forEach((row) => {
      const isPlaced = placed.has(Number(row.dataset.productId));
      row.dataset.clPlaced = String(isPlaced);
      row.hidden = !showUnplaced && !isPlaced;
    });
  }
  function inputError(row,message) {
    C.rowError(row.querySelector('[data-row-error]'),message);
  }
  function refreshRowLabel(row) {
    const past=row.dataset.pastKey!==undefined;
    const temp=row.querySelector(past?'[data-past-temperature]':'[data-normal-temperature]').value;
    const price=row.querySelector(past?'[data-price]':'[data-normal-price]').value;
    const shown=row.querySelector('[data-temperature-text]');shown.textContent=temp||'不明';shown.className=temp?'temperature-'+temp.toLowerCase():'';
    row.querySelector('[data-price-text]').textContent=price===''?'未入力':money(price);
    if(past){const name=row.querySelector('[data-snapshot=product_name]').value,capacity=row.querySelector('[data-snapshot=capacity]').value;
      row.querySelector('[data-product-label]').textContent=productLabel({name,capacity})+(row.dataset.inactive==='true'?'（無効）':'');}
  }
  function saleDetails(row,label,past,error) {
    const info=node('details',undefined,'sale-item-details');info.append(node('summary','当時の商品情報'));
    const fields=node('div',undefined,'sale-edit-fields');info.append(fields);row.querySelector('td').append(info,error);
    return {info,fields};
  }
  function pastItem(row) {
    const value=row.querySelector('[data-quantity]').value;
    if(value==='')return null;
    let q,price;
    try{q=quantity(value);}catch(_){throw new Error('販売本数は0以上の整数で入力してください。');}
    const priceValue=row.querySelector('[data-price]').value;
    if(priceValue==='')throw new Error('本数を入力した行には、当時の単価を入力してください。');
    try{price=quantity(priceValue);}catch(_){throw new Error('当時の単価は0以上の整数で入力してください。');}
    const item={product_id:Number(row.dataset.productId),temperature:row.querySelector('[data-past-temperature]').value||null,sold_quantity:q,unit_price:price};
    row.querySelectorAll('[data-snapshot]').forEach(input=>item[input.dataset.snapshot]=input.value.trim());
    if(!item.product_name||!item.capacity)throw new Error('当時の商品名・容量を入力してください。');
    return item;
  }
  function updateTotal() {
    let total=0;
    el('confirmation-input-body').querySelectorAll('tr[data-product-id]').forEach(row=>{
      refreshRowLabel(row);
      if(state.historical) {
        try {
          const item=pastItem(row);const amount=item?item.sold_quantity*item.unit_price:null;
          row.querySelector('[data-amount]').textContent=amount===null?'—':money(amount);total+=amount||0;
          if(!row.querySelector('[data-row-error]').hidden)inputError(row,'');
        } catch(e) {
          row.querySelector('[data-amount]').textContent='—';
          if(!row.querySelector('[data-row-error]').hidden)inputError(row,e.message);
        }
      } else {
        try {
          const item=normalItem(row),amount=item?item.sold_quantity*item.unit_price:0;
          row.querySelector('[data-amount]').textContent=money(amount);total+=amount;
          if(!row.querySelector('[data-row-error]').hidden)inputError(row,'');
        }catch(e){row.querySelector('[data-amount]').textContent='—';inputError(row,e.message);status(e.message,'error');}
      }
    });
    C.total(el('confirmation-preview-total'),{amount:total});
  }
  function rememberInput() {
    const body=el('confirmation-input-body');
    if(body.dataset.mode==='historical') {
      state.pastRows=[...body.querySelectorAll('tr[data-product-id]')].map(row=>{
        const value={key:row.dataset.pastKey,normalSource:row.dataset.normalSource||null,product_id:Number(row.dataset.productId),temperature:row.querySelector('[data-past-temperature]').value||null,
          q:row.querySelector('[data-quantity]').value,price:row.querySelector('[data-price]').value};
        row.querySelectorAll('[data-snapshot]').forEach(input=>value[input.dataset.snapshot]=input.value);return value;
      });
    } else {
      body.querySelectorAll('tr[data-product-id]').forEach(row=>state.drafts.normal.set(row.dataset.productId+':'+row.dataset.temperature,
        {q:row.querySelector('[data-quantity]').value,touched:row.dataset.quantityTouched==='true',revision:Number(row.dataset.normalRevision||0),
         temperature:row.querySelector('[data-normal-temperature]').value,price:row.querySelector('[data-normal-price]').value,
         edited:row.dataset.normalEdited==='true'}));
    }
  }
  function emptyPastRow(product,temp) {
    const assigned=[...new Set(state.internal.filter(s=>s.product?.id===product.id&&s.temperature).map(s=>s.temperature))];
    return {key:'past-'+(++state.pastSequence),product_id:product.id,temperature:temp!==undefined?temp:(assigned.length===1?assigned[0]:null),q:'',price:String(product.sale_price),product_name:product.name,category:product.category,capacity:product.capacity};
  }
  function pastCandidateProducts() {
    const placed=placedProductIds();
    return state.products.filter(p=>p.is_active||placed.has(p.id));
  }
  function initialPastRows(product) {
    const assigned=[...new Set(state.internal.filter(s=>s.product?.id===product.id&&s.temperature).map(s=>s.temperature))];
    return (assigned.length?assigned:[null]).map(temp=>emptyPastRow(product,temp));
  }
  function seedPastRows() {
    state.pastRows=pastCandidateProducts().flatMap(initialPastRows);
  }
  function syncPastRows(previousCandidates) {
    if(state.pastRows===null||!previousCandidates)return;
    const order=new Map(state.products.map((product,index)=>[product.id,index]));
    pastCandidateProducts().forEach(product=>{
      if(previousCandidates.has(product.id)||state.pastRows.some(row=>row.product_id===product.id))return;
      const index=state.pastRows.findIndex(row=>order.get(row.product_id)>order.get(product.id));
      state.pastRows.splice(index<0?state.pastRows.length:index,0,...initialPastRows(product));
    });
  }
  function carryNormalCounts() {
    state.products.forEach(product=>['HOT','ICE','unknown'].forEach(temp=>{
      const key=product.id+':'+temp,data=state.drafts.normal.get(key);
      if(!data||data.q===''||(!data.touched&&Number(data.q)===0))return;
      const signature=data.revision+':'+data.q;if(state.lastCarried.get(key)===signature)return;
      let row=state.pastRows.find(r=>r.normalSource===key)||state.pastRows.find(r=>r.product_id===product.id&&r.q===''&&r.temperature===(temp==='unknown'?null:temp))||state.pastRows.find(r=>r.product_id===product.id&&r.q==='');
      if(!row){row=emptyPastRow(product);const end=state.pastRows.map(r=>r.product_id).lastIndexOf(product.id);state.pastRows.splice(end<0?state.pastRows.length:end+1,0,row);}
      Object.assign(row,{q:data.q,temperature:data.temperature||null,price:data.price,normalSource:key});state.lastCarried.set(key,signature);
    }));
  }
  function updateMode() {
    el('confirmation-previous').readOnly=false;
    if(!state.historical&&state.previous)el('confirmation-previous').value=localValue(state.previous);
    else if(!state.historical&&state.resetNormalStart){el('confirmation-previous').value='';state.resetNormalStart=false;}
    el('confirmation-normal-controls').hidden=false;
    el('confirmation-normal-keyboard').hidden=state.historical;
    el('confirmation-past-controls').hidden=!state.historical;
    el('confirmation-form').noValidate=true;
    el('confirmation-mode-note').textContent=state.historical?
      '温度・単価の初期値は現在のCL設定・商品マスタです。当時と異なる場合は「当時の商品情報」で訂正してください。過去のCL配置・画像は不明として保存します。':
      '通常は最新の有効な'+C.labels.generic+'から登録します。開始日時は編集できます。最新の'+C.labels.generic+'と異なる開始日時に変更すると過去入力へ切り替わり、当時の単価を確認して保存します。';
  }
  function changeInputMode(historical,fromDateEdit=false) {
    rememberInput();
    if(state.historical)state.pastPeriod={start:el('confirmation-previous').value,end:el('confirmation-current').value};
    else {
      const end=el('confirmation-current').value,start=state.previous?localValue(state.previous):el('confirmation-previous').value;
      if(!state.normalPeriod||(end&&start&&timestamp(end)>timestamp(start,C.labels.previous)))state.normalPeriod={end};
    }
    if(historical){if(state.pastRows===null)seedPastRows();carryNormalCounts();}
    state.historical=historical;el('confirmation-historical').checked=historical;
    if(historical&&!fromDateEdit&&state.pastPeriod){el('confirmation-previous').value=state.pastPeriod.start;el('confirmation-current').value=state.pastPeriod.end;}
    if(!historical&&state.normalPeriod)el('confirmation-current').value=state.normalPeriod.end;
    updateMode();paintInput();
  }
  function useEditedStart() {
    const value=el('confirmation-previous').value;
    if(state.historical||!state.previous||!value||timestamp(value,C.labels.previous)===timestamp(localValue(state.previous),C.labels.previous))return false;
    changeInputMode(true,true);
    status('過去入力に切り替え、本数を保持しました。温度・単価は現在の設定を初期値にしています。当時と異なる場合は「当時の商品情報」で訂正してください。','success');
    return true;
  }
  function addPastProduct() {
    rememberInput();const value=el('confirmation-past-product').value.trim();
    const normalize=text=>text.normalize('NFKC').replace(/\s+/g,'').toLowerCase();
    const matches=state.products.filter(p=>pastProductChoice(p)===value||normalize(p.name)===normalize(value)||normalize(productLabel(p))===normalize(value));
    if(matches.length!==1){status('候補から商品名と容量を選択してください。','error');return;}
    const product=matches[0];let row=state.pastRows.find(r=>r.product_id===product.id);
    if(!row){row=emptyPastRow(product);state.pastRows.push(row);}
    if(!placedProductIds().has(product.id))el('confirmation-show-unplaced').checked=true;
    paintInput();el('confirmation-past-product').value='';
    el('confirmation-input-body').querySelector('[data-past-key="'+row.key+'"] [data-quantity]').focus();
  }
  function pastProductChoice(product){return productLabel(product)+(product.is_active?'':'（無効）');}
  function renderPastRow(data) {
    const row=node('tr');row.dataset.productId=String(data.product_id);row.dataset.pastKey=data.key;row.dataset.normalSource=data.normalSource||'';row.dataset.temperature=data.temperature||'unknown';
    const product=state.products.find(p=>p.id===data.product_id),label=productLabel({name:data.product_name,capacity:data.capacity});row.dataset.inactive=String(Boolean(product&&!product.is_active));
    const name=node('td'),shown=node('span',label);shown.dataset.productLabel='';name.append(shown);row.append(name);
    const error=node('p',undefined,'past-row-error');error.dataset.rowError='';error.id=data.key+'-error';error.hidden=true;error.setAttribute('role','alert');
    const {info,fields}=saleDetails(row,label,true,error);
    for(const [key,title,max] of [['product_name','商品名',255],['category','分類',255],['capacity','容量',100]]) {
      const field=node('input'),wrap=node('label',title);field.type='text';field.maxLength=max;field.dataset.snapshot=key;field.value=data[key];
      field.setAttribute('aria-label',label+'の当時の'+title);field.addEventListener('input',updateTotal);wrap.append(field);fields.append(wrap);
    }
    const temp=node('select'),tempLabel=node('label','当時の温度');temp.dataset.pastTemperature='';option(temp,'','不明');option(temp,'HOT','HOT');option(temp,'ICE','ICE');temp.value=data.temperature||'';
    temp.setAttribute('aria-label',label+'の当時の温度');temp.addEventListener('change',()=>{row.dataset.temperature=temp.value||'unknown';updateTotal();});tempLabel.append(temp);fields.append(tempLabel);
    const price=node('input'),priceLabel=node('label','当時の単価（円）');price.type='number';price.min='0';price.step='1';price.inputMode='numeric';price.dataset.price='';price.value=data.price;
    price.setAttribute('aria-label',label+'の当時の単価');price.setAttribute('aria-describedby',error.id);price.addEventListener('input',updateTotal);priceLabel.append(price);fields.append(priceLabel);
    const actions=node('div',undefined,'past-row-actions'),add=node('button','別の温度を追加','table-button'),remove=node('button','行を取り除く','table-button');
    add.type=remove.type='button';add.disabled=state.pastRows.filter(r=>r.product_id===data.product_id).length>=2;
    add.addEventListener('click',()=>{rememberInput();const index=state.pastRows.findIndex(r=>r.key===data.key),current=state.pastRows[index];const next=emptyPastRow(product||{id:current.product_id,...current,sale_price:current.price});Object.assign(next,{temperature:null,product_name:current.product_name,category:current.category,capacity:current.capacity});state.pastRows.splice(index+1,0,next);paintInput();});
    remove.addEventListener('click',()=>{rememberInput();state.pastRows=state.pastRows.filter(r=>r.key!==data.key);paintInput();});actions.append(add,remove);info.append(actions);
    const tempCell=node('td'),tempText=node('span');tempCell.dataset.label='温度';tempText.dataset.temperatureText='';tempCell.append(tempText);row.append(tempCell);
    const priceCell=node('td'),priceText=node('span');priceCell.dataset.label='単価';priceText.dataset.priceText='';priceCell.append(priceText);row.append(priceCell);
    const count=node('td'),input=node('input');count.dataset.label='販売本数';input.type='number';input.min='0';input.step='1';input.inputMode='numeric';input.dataset.quantity='';input.value=data.q;
    input.setAttribute('aria-label',label+'の販売本数');input.setAttribute('aria-describedby',error.id+' confirmation-quantity-help');input.addEventListener('input',updateTotal);C.selectOnFocus(input);input.addEventListener('keydown',event=>nextQuantity(event,input));count.append(input);row.append(count);
    const amount=node('td','—','numeric-cell');amount.dataset.amount='';amount.dataset.label='計算金額';row.append(amount);return row;
  }
  function normalGroups() {
    const groups=new Map(),products=new Map(state.products.map(p=>[p.id,p]));
    [...state.internal].sort((a,b)=>a.cl_number-b.cl_number).forEach(slot=>{
      if(!slot.product||!products.has(slot.product.id)||!slot.temperature)return;
      const key=slot.product.id+':'+slot.temperature;
      if(!groups.has(key))groups.set(key,{key,product:products.get(slot.product.id),temperature:slot.temperature,cls:[]});
      groups.get(key).cls.push(slot.cl_number);
    });
    const ordered=[...groups.values()];
    state.drafts.normal.forEach((data,key)=>{const [id,origin]=key.split(':');if(groups.has(key)||!(data.edited||data.touched||Number(data.q)>0)||!products.has(Number(id)))return;ordered.push({key,product:products.get(Number(id)),temperature:origin==='unknown'?null:origin,cls:[]});});
    state.products.forEach(product=>{if(!ordered.some(g=>g.product.id===product.id))ordered.push({key:product.id+':unknown',product,temperature:null,cls:[]});});
    return ordered;
  }
  function normalItem(row) {
    const cls=JSON.parse(row.dataset.sourceCls),q=row.querySelector('[data-quantity]').value;
    // A placeholder never becomes a second zero-valued sale when a placed row changes temperature.
    if(!cls.length&&row.dataset.normalEdited!=='true'&&q==='0')return null;
    let sold,price;try{sold=quantity(q);}catch(_){throw new Error('販売本数は0以上の整数で入力してください。');}
    const raw=row.querySelector('[data-normal-price]').value;
    if(raw==='')throw new Error('今回の単価を入力してください。');
    try{price=quantity(raw);}catch(_){throw new Error('単価は0以上の整数で入力してください。');}
    const temp=row.querySelector('[data-normal-temperature]').value;
    if(!['HOT','ICE',''].includes(temp))throw new Error('今回の温度（HOT／ICE）を選択してください。');
    return {product_id:Number(row.dataset.productId),temperature:temp||null,unit_price:price,sold_quantity:sold,
      source_temperature:row.dataset.temperature==='unknown'?null:row.dataset.temperature,source_cl_numbers:cls};
  }
  function nextQuantity(event,input){
    C.quantityNavigation(event,input,{root:el('confirmation-input-body'),selector:'[data-quantity]',shiftEnterReverse:true,previous:()=>el(state.historical?'confirmation-past-add':'confirmation-show-unplaced'),next:()=>el('confirmation-save')});
  }
  function renderNormalRow(group) {
    const {product,temperature:origin,cls,key}=group,data=state.drafts.normal.get(key)||{},row=node('tr'),label=productLabel(product);
    const hasInput=Boolean(data.edited||data.touched||Number(data.q)>0),source=cls;
    const sourceText=source.length?source.map(n=>'CL'+n).join('・'):'未配置';
    row.dataset.productId=String(product.id);row.dataset.temperature=origin||'unknown';row.dataset.rowKey=key;row.dataset.price=String(product.sale_price);
    row.dataset.sourceCls=JSON.stringify(source);
    row.dataset.quantityTouched=String(Boolean(data.touched));row.dataset.normalRevision=String(data.revision||0);row.dataset.normalEdited=String(Boolean(data.edited));
    const name=node('td'),shown=node('span',label+(product.is_active?'':'（無効）')),error=node('p',undefined,'normal-row-error');shown.dataset.productLabel='';name.append(shown);row.append(name);
    error.hidden=true;error.dataset.rowError='';error.id='normal-error-'+product.id+'-'+origin;error.setAttribute('role','alert');const {fields}=saleDetails(row,label,false,error);
    const temp=node('select'),tempCell=node('td'),tempLabel=node('label','温度');temp.dataset.normalTemperature='';if(!origin)option(temp,'','不明');option(temp,'HOT','HOT');option(temp,'ICE','ICE');temp.value=hasInput?(data.temperature??origin??''):(origin||'');
    temp.className=temp.value?'temperature-'+temp.value.toLowerCase():'';temp.setAttribute('aria-label',label+' / '+sourceText+'の温度');
    temp.addEventListener('change',()=>{row.dataset.normalEdited='true';row.dataset.normalRevision=String(++state.normalSequence);temp.className=temp.value?'temperature-'+temp.value.toLowerCase():'';updateTotal();});tempLabel.append(temp);fields.append(tempLabel);const tempText=node('span');tempText.dataset.temperatureText='';tempCell.append(tempText);
    const price=node('input'),priceCell=node('td'),priceWrap=node('label','単価（円）');price.type='number';price.min='0';price.step='1';price.inputMode='numeric';price.dataset.normalPrice='';price.value=hasInput?(data.price??String(product.sale_price)):String(product.sale_price);
    price.setAttribute('aria-label',label+' / '+sourceText+'の単価（円）');price.setAttribute('aria-describedby',error.id);
    price.addEventListener('input',()=>{row.dataset.normalEdited='true';row.dataset.normalRevision=String(++state.normalSequence);updateTotal();});priceWrap.append(price);fields.append(priceWrap);const priceText=node('span');priceText.dataset.priceText='';priceCell.append(priceText);
    const input=node('input'),count=node('td');input.type='number';input.min='0';input.step='1';input.inputMode='numeric';input.dataset.quantity='';input.value=data.q??'0';
    input.setAttribute('aria-label',label+' / '+sourceText+'の販売本数');input.setAttribute('aria-describedby',error.id+' confirmation-normal-keyboard');
    input.addEventListener('input',()=>{row.dataset.quantityTouched='true';row.dataset.normalEdited='true';row.dataset.normalRevision=String(++state.normalSequence);updateTotal();});
    C.selectOnFocus(input);input.addEventListener('keydown',event=>nextQuantity(event,input));count.append(input);
    const amount=node('td','','numeric-cell');amount.dataset.amount='';
    row.append(tempCell,node('td',source.map(n=>'CL'+n).join('・')||'未配置'),priceCell,count,amount);return row;
  }
  function paintInput() {
    state.inputMachineId=state.machineId;
    const body=el('confirmation-input-body');body.replaceChildren();body.dataset.mode=state.historical?'historical':'normal';
    el('confirmation-input-table').classList.toggle('past-input-table',state.historical);
    const headings=state.historical?['商品・容量','温度','単価','販売本数','計算金額']:['商品','温度','CL','単価','販売本数','売上金額'];
    el('confirmation-input-head').replaceChildren(...headings.map(text=>node('th',text)));
    if(state.historical) {
      if(state.pastRows===null)seedPastRows();
      state.pastRows.forEach(data=>body.append(renderPastRow(data)));
      const choices=el('confirmation-past-options');choices.replaceChildren();state.products.forEach(p=>{option(choices,pastProductChoice(p),pastProductChoice(p));choices.lastElementChild.dataset.productId=String(p.id);});
    } else normalGroups().forEach(group=>body.append(renderNormalRow(group)));
    if(!body.children.length){const row=node('tr'),cell=node('td',state.historical?'商品名から当時の商品を追加してください。':'先に商品を登録してください。');cell.colSpan=6;row.append(cell);body.append(row);}
    filterInputRows();updateTotal();
  }
  function renderInput(resetCounts,previousCandidates) {
    if(resetCounts){state.drafts={normal:new Map()};state.pastRows=null;state.pastPeriod=null;state.normalPeriod=null;state.lastCarried.clear();el('confirmation-show-unplaced').checked=false;}else rememberInput();
    syncPastRows(previousCandidates);
    paintInput();
  }
  async function savePlacementSlot({key,fields,endpoint,payload,message}){
    if(placementBusy.has(key)||state.saving)return;
    const mid=state.machineId,generation=state.generation,gate=placementGate(key),ticket=gate.begin(key),owner=Symbol(key),release=C.lock(fields);
    placementBusy.set(key,owner);machineBusy(owner,true);let committed=false;
    try{
      const saved=await request(endpoint,'PATCH',payload);
      committed=true;
      // A tab change retires notices. A machine reload replaces the slot data.
      if(mid!==state.machineId||generation!==state.generation)return;
      placementDrafts.delete(key);
      if('row_number' in saved){
        const slot=state.display.find(s=>s.row_number===saved.row_number&&s.column_number===saved.column_number);
        Object.assign(slot,saved);
      }else{
        const slot=state.internal.find(s=>s.cl_number===saved.cl_number);
        const changed=slot.product?.id!==saved.product?.id||slot.temperature!==saved.temperature;
        const previousCandidates=new Set(pastCandidateProducts().map(product=>product.id));
        Object.assign(slot,saved);
        for(const button of state.display){
          if(button.cl_number===saved.cl_number)Object.assign(button,{product:saved.product,temperature:saved.temperature});
        }
        if(changed)renderInput(false,previousCandidates);
      }
      renderLayout();
      if(gate.current(ticket))status(message,'success');
    }catch(error){if(gate.current(ticket))status(committed?'配置は保存済みです。表示の更新に失敗しました。再保存せず再読み込みしてください。 '+error.message:error.status===409?error.message+' 入力は保持しています。配置を再読み込みして確認してください。':error.message,'error');}
    finally{if(placementBusy.get(key)===owner){placementBusy.delete(key);release();if(mid===state.machineId&&!state.saving)document.querySelectorAll('[data-slot-key="'+key+'"] select').forEach(field=>field.disabled=false);}else release();machineBusy(owner,false);}
  }
  function renderLayout(){
    renderOverview();const mid=state.machineId,internal=el('internal-slot-grid');internal.replaceChildren();
    state.internal.forEach(slot=>{
      const key=mid+':internal:'+slot.cl_number,initial={product_id:slot.product?.id??null,temperature:slot.temperature??null},draft=placementDrafts.get(key)||{...initial,expected:{...initial}};
      const card=node('div',undefined,'slot-card');card.dataset.slotKey=key;card.append(node('strong','CL'+slot.cl_number));
      const select=node('select');select.setAttribute('aria-label','CL'+slot.cl_number+'の商品');C.placementSelect(select,{items:state.products.map(product=>({value:product.id,label:productLabel(product)+(product.is_active?'':'（無効）')})),value:draft.product_id});
      const preview=node('div',undefined,'slot-preview'),tempSelect=node('select');tempSelect.setAttribute('aria-label','CL'+slot.cl_number+'の温度');option(tempSelect,'','温度を選択');option(tempSelect,'HOT','HOT');option(tempSelect,'ICE','ICE');tempSelect.value=draft.temperature||'';
      const paintPreview=()=>{const product=state.products.find(item=>String(item.id)===select.value);preview.replaceChildren(window.VendingPlacementCard({name:product?productLabel(product):null,imagePath:product?.image_path,price:product?.sale_price}));};paintPreview();
      const save=()=>{
        const next={product_id:select.value?Number(select.value):null,temperature:tempSelect.value||null,expected:draft.expected};placementDrafts.set(key,next);paintPreview();
        if(next.product_id&&!next.temperature){status('配置するCLの温度を選択してください。','error');return;}
        savePlacementSlot({key,fields:[select,tempSelect],endpoint:'/api/vending-machines/'+mid+'/internal-slots/'+slot.cl_number,payload:next,message:'CL配置を保存しました。'});
      };
      select.disabled=tempSelect.disabled=state.saving||placementBusy.has(key);select.addEventListener('change',save);tempSelect.addEventListener('change',save);
      card.append(select,preview,tempSelect,temperature(draft.temperature));internal.append(card);
    });
    const display=el('display-slot-grid');display.replaceChildren();state.display.forEach(slot=>{
      const key=mid+':display:'+slot.row_number+':'+slot.column_number,initial={cl_number:slot.cl_number??null},draft=placementDrafts.get(key)||{...initial,expected:{...initial}},card=node('div',undefined,'slot-card');card.dataset.slotKey=key;
      card.append(node('strong',slot.row_number+'行'+slot.column_number+'列'));const preview=node('div',undefined,'slot-preview'),label=node('p','','slot-product-name'),facts=node('div',undefined,'slot-temperature-capacity'),select=node('select');
      select.setAttribute('aria-label',slot.row_number+'行'+slot.column_number+'列のCL');C.placementSelect(select,{items:state.internal.map(cl=>({value:cl.cl_number,label:'CL'+cl.cl_number+(cl.product?' '+cl.product.name:'（未配置）')})),value:draft.cl_number,empty:'CL未割当'});
      const paintPreview=()=>{const cl=state.internal.find(item=>String(item.cl_number)===select.value),product=cl?.product;preview.replaceChildren(window.VendingPlacementCard({name:product?productLabel(product):null,imagePath:product?.image_path,price:product?.sale_price}));label.textContent=product?product.name:'未配置';facts.replaceChildren(temperature(cl?.temperature));const capacity=String(product?.capacity||'').trim();if(capacity)facts.append(node('span',/^\d+(?:\.\d+)?$/.test(capacity)?capacity+'ml':capacity,'slot-capacity'));};paintPreview();
      select.disabled=state.saving||placementBusy.has(key);select.addEventListener('change',()=>{const next={cl_number:select.value?Number(select.value):null,expected:draft.expected};placementDrafts.set(key,next);paintPreview();savePlacementSlot({key,fields:[select],endpoint:'/api/vending-machines/'+mid+'/display-slots/'+slot.row_number+'/'+slot.column_number,payload:next,message:'外側の表示位置を保存しました。'});});card.append(preview,label,facts,select);display.append(card);
    });
  }
  function renderOverview(){
    const grid=el('display-overview-grid');grid.replaceChildren();
    const positions=new Map(state.display.map(s=>[s.row_number+':'+s.column_number,s]));
    const cls=new Map(state.internal.map(s=>[s.cl_number,s]));
    for(let row=1;row<=3;row++)for(let column=1;column<=10;column++){
      const saved=positions.get(row+':'+column),cl=cls.get(saved?.cl_number),product=cl?.product;
      const card=window.VendingPlacementCard({name:product?productLabel(product):null,imagePath:product?.image_path,price:product?.sale_price,temperature:cl?.temperature,showTemperature:true});
      Object.assign(card.dataset,{row:String(row),column:String(column),cl:cl?String(cl.cl_number):'',productId:product?String(product.id):''});
      card.setAttribute('aria-label',row+'行'+column+'列'+(product?' '+productLabel(product):' 空き'));
      grid.append(card);
    }
  }
  function renderDetail(detail) {
    el('confirmation-detail-title').textContent=C.labels.previous+'：'+dateText(detail.previous_checked_at)+' 〜 '+C.labels.current+'：'+dateText(detail.checked_at)+' / '+money(detail.total_sales_amount)+(detail.canceled?' / 取消済み（集計対象外）':'');
    const body=el('confirmation-detail-body');body.replaceChildren();
    detail.items.forEach(item=>{
      const row=node('tr'),positions=item.display_positions.map(p=>p.row_number+'行'+p.column_number+'列');
      [productLabel({name:item.product_name,capacity:item.capacity}),item.category,item.temperature||'未設定',money(item.unit_price),C.quantity(item.sold_quantity,'本'),money(item.sales_amount),item.placement_known===false?'配置情報不明':item.cl_numbers.map(cl=>'CL'+cl).join('・')+' / '+(positions.join('・')||'表示なし')].forEach(text=>row.append(node('td',text)));
      body.append(row);
    });
  }
  const loadDetail=id=>request('/api/sales-confirmations/'+id);
  const showDetail=(id,options)=>historyView.show(id,()=>loadDetail(id),renderDetail,options);
  function renderHistory(history) {
    historyView.reset();const wrap=el('beverage-history-list'),top=wrap.scrollTop,left=wrap.scrollLeft,body=el('confirmation-history-body');body.replaceChildren();
    history.forEach(item=>{
      const row=window.VendingHistory.recordRow({id:item.id,attribute:'confirmationId',canceled:item.canceled,values:[dateText(item.previous_checked_at),dateText(item.checked_at),C.quantity(item.total_sold_quantity,'本'),money(item.total_sales_amount),item.canceled?'取消済み（集計対象外）':'有効']});
      const extra=[];
      if(!item.canceled){extra.push({label:'編集',click:()=>openHistoryEdit(item.id)},{label:'取消',danger:true,click:()=>cancelHistory(item)});}
      extra.push({label:'訂正履歴',click:()=>showRevisions(item.id)});row.append(historyView.actions(item.id,()=>loadDetail(item.id),renderDetail,extra));body.append(row);
    });
    if(!history.length)window.VendingHistory.empty(body,'売上確認履歴はありません。',6);
    wrap.scrollTop=top;wrap.scrollLeft=left;
  }
  function historyError(message){C.rowError(el('history-edit-error'),message);}
  function editorTotal(){
    let total=0;
    el('history-edit-items').querySelectorAll('tr').forEach(row=>{const amount=quantity(row.querySelector('[data-field=sold_quantity]').value)*quantity(row.querySelector('[data-field=unit_price]').value);row.querySelector('[data-amount]').textContent=money(amount);total+=amount;});
    C.total(el('history-edit-total'),{amount:total});
  }
  function addHistoryRow(saved){
    const sequence=++state.editSequence,row=node('tr');row._saved=saved||null;
    const name=node('td'),select=node('select');select.dataset.field='product_id';select.required=true;select.setAttribute('aria-label','明細'+sequence+'の商品');
    option(select,'','商品を選択');
    if(saved)option(select,saved.product_id,saved.product_name+' / '+saved.capacity+'（保存値）');
    state.products.filter(p=>!saved||p.id!==saved.product_id).forEach(p=>option(select,p.id,productLabel(p)+(p.is_active?'':'（無効）')));
    select.value=saved?String(saved.product_id):'';name.append(select);
    const info=node('details',undefined,'historical-product-info');info.append(node('summary','保存する商品情報'));
    for(const [key,label] of [['product_name','商品名'],['category','分類'],['capacity','容量']]){
      const field=node('input'),wrap=node('label',label);field.type='text';field.value=saved?.[key]||'';field.dataset.field=key;field.maxLength=key==='capacity'?100:255;field.required=key!=='category'&&(!saved||Boolean(saved[key].trim()));field.setAttribute('aria-label','明細'+sequence+'の'+label);wrap.append(field);info.append(wrap);
    }
    name.append(info);row.append(name);
    select.addEventListener('change',()=>{
      const p=state.products.find(p=>String(p.id)===select.value);
      const source=saved&&String(saved.product_id)===select.value?saved:p&&{product_name:p.name,category:p.category,capacity:p.capacity};
      if(source)for(const key of ['product_name','category','capacity'])row.querySelector('[data-field='+key+']').value=source[key];
    });
    const temp=node('select');temp.dataset.field='temperature';temp.setAttribute('aria-label','明細'+sequence+'の温度');option(temp,'','未設定');option(temp,'HOT','HOT');option(temp,'ICE','ICE');temp.value=saved?.temperature||'';const cell=node('td');cell.append(temp);row.append(cell);
    for(const [key,label,initial] of [['sold_quantity','本数',saved?.sold_quantity??0],['unit_price','当時単価',saved?.unit_price??'']]){
      const field=node('input'),td=node('td');field.type='number';field.min='0';field.step='1';field.required=true;field.dataset.field=key;field.value=String(initial);field.setAttribute('aria-label','明細'+sequence+'の'+label);
      field.addEventListener('input',()=>{try{editorTotal();}catch(e){historyError(e.message);}});td.append(field);row.append(td);
    }
    const amount=node('td',money(saved?saved.sales_amount:0),'numeric-cell');amount.dataset.amount='';row.append(amount);
    const td=node('td'),remove=node('button','行を取り除く','table-button table-button--danger');remove.type='button';remove.addEventListener('click',()=>{row.remove();try{editorTotal();}catch(e){historyError(e.message);}});td.append(remove);row.append(td);
    el('history-edit-items').append(row);
  }
  async function openHistoryEdit(id){
    if(state.editBusy||!historyActive())return;
    await editorLoader.load(id,()=>request('/api/sales-confirmations/'+id),saved=>{
      if(saved.canceled)throw new Error('この売上は取消済みです。');
      state.editor=saved;state.editSequence=0;el('history-editor').hidden=false;el('history-edit-error').hidden=true;el('history-editor').dataset.recordId=String(id);
      el('history-editor-title').textContent=C.labels.previous+'：'+dateText(saved.previous_checked_at)+' ～ '+C.labels.current+'：'+dateText(saved.checked_at)+' / 版'+saved.version;
      el('history-edit-start').value=localValue(saved.previous_checked_at);el('history-edit-end').value=localValue(saved.checked_at);el('history-edit-note').value=saved.note||'';
      el('history-edit-items').replaceChildren();saved.items.forEach(addHistoryRow);editorTotal();el('history-edit-start').focus();
    });
  }
  function closeHistoryEdit(){if(state.editBusy)return;editorLoader.invalidate();state.editor=null;el('history-editor').hidden=true;delete el('history-editor').dataset.recordId;}
  async function saveHistoryEdit(event){
    event.preventDefault();if(!state.editor||state.editBusy)return;
    if(committedEditors.has(state.editor)){historyError('訂正は保存済みです。再保存せず履歴を再読み込みしてください。');return;}
    const original=state.editor,sourceMachine=state.machineId,ticket=historyMutation.begin(original.id);let committed=false,release=null;
    try{
      const rows=[...el('history-edit-items').querySelectorAll('tr')];if(!rows.length)throw new Error('明細は1行以上必要です。取消する場合は履歴の「取消」を使用してください。');
      const payload={version:original.version,items:rows.map(row=>{
        const patch=row._saved?{id:row._saved.id}:{};
        row.querySelectorAll('[data-field]').forEach(field=>{const key=field.dataset.field;let value=field.value;
          if(['product_id','unit_price','sold_quantity'].includes(key)){if(value==='')throw new Error('商品・本数・当時単価を指定してください。');value=quantity(value);}else if(key==='temperature')value=value||null;
          if(!row._saved||value!==row._saved[key])patch[key]=value;
        });return patch;
      })};
      if(el('history-edit-start').value!==localValue(original.previous_checked_at))payload.previous_checked_at=timestamp(el('history-edit-start').value,C.labels.previous);
      if(el('history-edit-end').value!==localValue(original.checked_at))payload.checked_at=timestamp(el('history-edit-end').value);
      const memo=C.note(el('history-edit-note').value);if(memo!==(original.note||null))payload.note=memo;
      editorLoader.invalidate();revisionLoader.invalidate();state.editBusy=true;historyOwner=ticket;release=historyLock();el('history-edit-error').hidden=true;
      const saved=await request('/api/sales-confirmations/'+original.id,'PATCH',payload);committed=true;committedEditors.add(original);salesCommitted(sourceMachine);
      if(!historyMutation.current(ticket))return;
      if(state.editor===original){el('history-editor').hidden=true;state.editor=null;delete el('history-editor').dataset.recordId;}
      await reload(false,{mutation:ticket});if(!historyMutation.current(ticket))return;
      await showDetail(saved.id,{scroll:false});if(!historyMutation.current(ticket))return;
      status('売上を訂正しました。合計 '+money(saved.total_sales_amount)+' です。','success');
    }catch(error){if(historyMutation.current(ticket)){if(committed)status('訂正は保存済みです。一覧の更新に失敗しました。再保存せず「履歴を再読み込み」で確認してください。 '+error.message,'error');else historyError(error.message);}}
    finally{if(historyOwner===ticket){state.editBusy=false;historyOwner=null;}if(release)release();refreshHistoryIfNeeded();}
  }
  async function cancelHistory(item){
    if(state.editBusy||!historyActive())return;
    const machine=state.machines.find(value=>value.id===state.machineId)?.name||('自販機'+item.vending_machine_id);
    if(!window.confirm('次の売上を取り消しますか？\n自販機：'+machine+'\n期間：'+dateText(item.previous_checked_at)+' ～ '+dateText(item.checked_at)+'\n'+C.quantity(item.total_sold_quantity,'本')+' / '+money(item.total_sales_amount)+'\n記録と明細は取消済みとして残り、集計から除外されます。'))return;
    const sourceMachine=state.machineId,originalEditor=state.editor,ticket=historyMutation.begin(item.id);editorLoader.invalidate();revisionLoader.invalidate();historyOwner=ticket;state.editBusy=true;const release=historyLock();let committed=false;
    try{
      await request('/api/sales-confirmations/'+item.id+'/cancel','POST',{version:item.version});committed=true;if(originalEditor?.id===item.id)committedEditors.add(originalEditor);salesCommitted(sourceMachine);
      if(!historyMutation.current(ticket))return;
      if(state.editor===originalEditor&&originalEditor?.id===item.id){state.editor=null;el('history-editor').hidden=true;delete el('history-editor').dataset.recordId;}
      await reload(false,{mutation:ticket});if(!historyMutation.current(ticket))return;
      await showDetail(item.id,{scroll:false});if(!historyMutation.current(ticket))return;
      status('売上を取り消しました。記録は履歴に保持しています。','success');
    }catch(error){if(historyMutation.current(ticket))status(committed?'取消は保存済みです。一覧の更新に失敗しました。再操作せず「履歴を再読み込み」で確認してください。 '+error.message:error.message,'error');}
    finally{if(historyOwner===ticket){state.editBusy=false;historyOwner=null;}release();refreshHistoryIfNeeded();}
  }
  function renderRevisions(revisions){
    const root=el('history-revision-list');root.replaceChildren();if(!revisions.length)root.append(node('p','訂正・取消の履歴はありません。'));
    revisions.forEach(revision=>{
      const h=revision.snapshot.header,details=window.VendingHistory.revision({title:(revision.action==='cancel'?'取消前':'編集前')+'（版'+revision.version+'） / '+dateText(revision.changed_at),onError:error=>status(error.message,'error'),render:detail=>{
        detail.append(node('p',C.labels.previous+'：'+dateText(h.previous_checked_at)+' ～ '+C.labels.current+'：'+dateText(h.checked_at)+' / '+C.labels.note+'：'+(h.note||'なし')));
        const wrap=node('div',undefined,'table-wrap'),table=node('table',undefined,'product-table'),head=node('thead'),tr=node('tr');
        ['商品','分類','温度','本数','当時単価','金額','保存時CL'].forEach(text=>tr.append(node('th',text)));head.append(tr);table.append(head);
        const body=node('tbody');revision.snapshot.items.forEach(item=>{const row=node('tr');[item.product_name+' / '+item.capacity,item.category,item.temperature||'未設定',C.quantity(item.sold_quantity,'本'),money(item.unit_price),money(item.sales_amount),JSON.parse(item.cl_numbers).map(value=>'CL'+value).join('・')||'配置なし・不明'].forEach(text=>row.append(node('td',text)));body.append(row);});table.append(body);wrap.append(table);detail.append(wrap);
      }});root.append(details);
    });
  }
  function loadRevisions(){if(revisionTarget!==null){const target=revisionTarget;return revisionLoader.load(target,()=>request('/api/sales-confirmations/'+target+'/revisions'),renderRevisions);}}
  function showRevisions(id){if(state.editBusy||!historyActive())return;revisionTarget=id;el('history-revisions').hidden=false;el('history-revision-list').replaceChildren();if(el('history-revisions').open)loadRevisions();else el('history-revisions').open=true;}
  async function reload(resetCounts,{mutation,input,catalog}={}) {
    if (!state.machineId) return;
    if(!input)inputMutation.invalidate();
    invalidatePlacement();
    historyView.reset();editorLoader.invalidate();revisionLoader.invalidate();revisionTarget=null;el("history-revisions").open=false;el("history-revisions").hidden=true;if(!mutation)historyMutation.invalidate();
    const selected=state.machines.find(m=>m.id===state.machineId),isTobacco=selected?.machine_type==='tobacco';
    window.VendingTobacco.activate(isTobacco,state.machineId);
    placementView();
    if(isTobacco){state.generation++;state.ready=false;await window.VendingTobacco.load(state.machineId,resetCounts);return;}
    const generation = ++state.generation;
    const machineId = state.machineId,historyReadVersion=pendingHistoryRefresh.get(state.machineId);
    clearCommittedEditor();captureMachine();
    const previousCandidates=new Set(pastCandidateProducts().map(product=>product.id));
    state.ready = false;
    el("confirmation-save").disabled = true;
    let result;
    try{result = await Promise.all([
      catalog?Promise.resolve(catalog):request("/api/products"),
      request("/api/vending-machines/" + machineId + "/internal-slots"),
      request("/api/vending-machines/" + machineId + "/display-slots"),
      request("/api/sales-confirmations/previous?vending_machine_id=" + machineId),
      request("/api/sales-confirmations?vending_machine_id=" + machineId),
    ]);}
    catch(error){if(generation!==state.generation||machineId!==state.machineId)return;throw error;}
    if (generation !== state.generation || machineId !== state.machineId) return;
    const previousChanged = state.previous !== result[3].previous_checked_at;
    [state.products, state.internal, state.display] = result;
    state.products=state.products.filter(p=>p.quantity_unit!=="box");
    state.previous = result[3].previous_checked_at;
    if(previousChanged&&!state.previous)state.resetNormalStart=true;
    if(committedInputs.has(machineId)){header.note.value="";header.current.value=localValue();state.historical=false;el("confirmation-historical").checked=false;}
    updateMode();
    renderLayout();
    renderInput(resetCounts || committedInputs.has(machineId) || (!state.historical && previousChanged),previousCandidates);
    committedInputs.delete(machineId);
    renderHistory(result[4]);
    if(pendingHistoryRefresh.get(machineId)===historyReadVersion)pendingHistoryRefresh.delete(machineId);
    state.ready = true;
    if(pendingInputRelease.has(machineId)){pendingInputRelease.get(machineId)();pendingInputRelease.delete(machineId);}
    el("confirmation-save").disabled = !state.products.length || state.saving;
    refreshHistoryIfNeeded();
  }
  async function save(event) {
    event.preventDefault();
    if (!state.ready || state.saving) return;
    if(useEditedStart())return;
    let payload;
    try {
      const rows=[...el('confirmation-input-body').querySelectorAll('tr[data-product-id]')];
      const items=[],identities=new Set(),normalIdentity=new Map();let invalid=false;
      timestamp(el('confirmation-previous').value,C.labels.previous);
      for(const row of rows) {
        if(state.historical) {
          try {
            const item=pastItem(row);inputError(row,'');if(!item)continue;
            const identity=item.product_id+':'+(item.temperature||'unknown');
            if(identities.has(identity))throw new Error('同じ商品・温度は1行にまとめてください。両温度で販売した場合はHOT・ICEを選び分けてください。');
            identities.add(identity);items.push(item);
          }catch(e){inputError(row,e.message);invalid=true;}
        } else {
          try {
            inputError(row,'');const item=normalItem(row);if(!item)continue;
            const identity=item.product_id+':'+item.temperature,other=normalIdentity.get(identity);
            if(other){const message='同じ商品・温度（'+item.temperature+'）が複数行に重なっています。現在の保存仕様では区別できないため、温度を選び分けてください。入力値は保持しています。';inputError(other,message);throw new Error(message);}
            normalIdentity.set(identity,row);items.push(item);
          }catch(e){inputError(row,e.message);invalid=true;}
        }
      }
      if(invalid){
        const row=rows.find(r=>!r.querySelector('[data-row-error]').hidden),message=row.querySelector('[data-row-error]').textContent;
        if(rows.some(r=>r.hidden&&!r.querySelector('[data-row-error]').hidden)){el('confirmation-show-unplaced').checked=true;filterInputRows();}
        let field=row.querySelector(message.includes('単価')?(state.historical?'[data-price]':'[data-normal-price]'):message.includes('温度')?(state.historical?'[data-past-temperature]':'[data-normal-temperature]'):'[data-quantity]');
        if(message.includes('商品名')){row.querySelector('details').open=true;field=row.querySelector('[data-snapshot]');}
        const details=field.closest('details');if(details)details.open=true;
        row.scrollIntoView({block:'center'});field.focus({preventScroll:state.historical});
        throw new Error('入力した行のエラーを確認してください。内容は保持しています。');
      }
      if(!items.length)throw new Error(state.historical?'販売本数を入力してください。空欄の商品は登録しません。':'商品を登録してください。');
      payload = {
        historical:state.historical,vending_machine_id:state.machineId,
        previous_checked_at:!state.historical&&state.previous?state.previous:timestamp(el('confirmation-previous').value,C.labels.previous),
        checked_at:timestamp(el('confirmation-current').value),note:header.validate().note,items,
      };
    } catch (error) { status(error.message, "error"); return; }
    state.saving=true;const sourceMachine=state.machineId,ticket=inputMutation.begin('new-sale'),owner=Symbol('sale');
    const releaseForm=C.lock(el('confirmation-form').querySelectorAll('input,select,textarea,button')),releaseReload=C.lock([el('operation-reload'),el('history-reload')]);
    machineBusy(owner,true);renderLayout();let committed=false;
    try{
      const saved=await request('/api/sales-confirmations','POST',payload);committed=true;committedInputs.add(sourceMachine);machineDrafts.delete(sourceMachine,'input');salesCommitted(sourceMachine);
      if(!inputMutation.current(ticket)){if(sourceMachine===state.machineId)state.ready=false;return;}
      header.note.value='';header.current.value=localValue();state.historical=false;el('confirmation-historical').checked=false;
      await reload(true,{input:ticket});if(!inputMutation.current(ticket))return;
      status('売上確認を保存しました。売上金額は '+money(saved.total_sales_amount)+' です。','success');
    }catch(error){if(inputMutation.current(ticket))status(committed?'売上確認は保存済みです。一覧の更新に失敗しました。再保存せず再読み込みしてください。 '+error.message:error.message,'error');}
    finally{state.saving=false;if(sourceMachine===state.machineId&&committedInputs.has(sourceMachine))pendingInputRelease.set(sourceMachine,releaseForm);else releaseForm();releaseReload();machineBusy(owner,false);el('confirmation-save').disabled=!state.ready||!state.products.length;renderLayout();refreshHistoryIfNeeded();}
  }

  async function initialize() {
    document.addEventListener("vending-machine-selected",invalidateHistoryRefresh);
    const historyEntryObserver=new MutationObserver(records=>{if(!historyActive()||records.some(record=>record.oldValue===null))invalidateHistoryRefresh();if(historyActive()){clearCommittedEditor();refreshHistoryIfNeeded();}});
    for(const id of ["panel-sales","panel-history"])historyEntryObserver.observe(el(id),{attributes:true,attributeFilter:["hidden"],attributeOldValue:true});
    document.addEventListener("vending-machine-selected",invalidatePlacement);
    const placementObserver=new MutationObserver(records=>{
      if(records.some(record=>record.oldValue===null))invalidatePlacement();
    });
    for(const id of ["panel-placement","placement-editor","layout-panel-display","layout-panel-internal"])
      placementObserver.observe(el(id),{attributes:true,attributeFilter:["hidden"],attributeOldValue:true});
    const inputObserver=new MutationObserver(records=>{if(!inputActive()||records.some(record=>record.oldValue===null))inputMutation.invalidate();if(inputActive()&&committedInputs.has(state.machineId))status('売上確認は保存済みです。再保存せず再読み込みして最新の入力へ進んでください。','error');});
    for(const id of ['panel-sales','panel-input'])inputObserver.observe(el(id),{attributes:true,attributeFilter:['hidden'],attributeOldValue:true});
    el('placement-edit-open').addEventListener('click',()=>placementView(true));
    el('placement-edit-back').addEventListener('click',()=>placementView(false));
    el('history-reload').addEventListener('click',()=>{
      if(window.VendingMachines.selectedMachine?.machine_type==='tobacco')return window.VendingTobacco.reloadHistory();
      reload(false).catch(e=>status(e.message,'error'));
    });
    el('history-editor').addEventListener('submit',saveHistoryEdit);
    el('history-revisions').addEventListener('toggle',()=>{if(el('history-revisions').open)loadRevisions();else revisionLoader.invalidate();});
    el('history-edit-close').addEventListener('click',closeHistoryEdit);
    el('history-add-item').addEventListener('click',()=>{addHistoryRow();});
    el('confirmation-previous').addEventListener('change',useEditedStart);
    el("confirmation-historical").checked = false;
    el("confirmation-historical").addEventListener("change",()=>changeInputMode(el("confirmation-historical").checked));
    el('confirmation-past-add').addEventListener('click',addPastProduct);
    el('confirmation-past-product').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();addPastProduct();}});
    el("confirmation-show-unplaced").checked = false;
    el("confirmation-show-unplaced").addEventListener("change", filterInputRows);
    el("confirmation-input-body").addEventListener("invalid", (event) => {
      const row = event.target.closest("tr[data-product-id]");
      if (row && row.hidden) {
        el("confirmation-show-unplaced").checked = true;
        filterInputRows();
      }
    }, true);
    el("confirmation-current").value = localValue();
    el("confirmation-form").addEventListener("submit", save);
    el('operation-reload').addEventListener('click',()=>{
      const prefix=state.machineId+':',keys=[...placementDrafts.keys()].filter(key=>key.startsWith(prefix));
      if(keys.length&&!window.confirm('入力中の配置を破棄して最新の配置を読み込みますか？'))return;
      keys.forEach(key=>placementDrafts.delete(key));reload(false).catch(error=>status(error.message,'error'));
    });
    document.addEventListener("products-changed", event => {
      if(event.detail?.kind==="tobacco")return;
      if(event.detail?.kind==="beverage"&&window.VendingMachines.selectedMachine?.machine_type!=="beverage")return;
      reload(false,{catalog:event.detail?.products}).catch(error=>status(error.message,"error"));
    });
    try {
      const machines = await request("/api/vending-machines");
      state.machines=machines;
      window.VendingTobacco.onMachineAdded=async mid=>{state.machines=await request('/api/vending-machines');machineTabs();await selectMachine(mid,true);};
      if(!machines.length)throw new Error('対象の自販機がありません。');
      state.machineId=(machines.find(m=>m.is_active)||machines[0]).id;
      machineTabs();notifyMachine();
      await reload(true);
    } catch (error) { status(error.message, "error"); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initialize, { once: true });
  else initialize();
}());

