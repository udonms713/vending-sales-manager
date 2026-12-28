(function(){
  'use strict';
  const C=window.VendingCommon;
  const el=id=>document.getElementById(id),node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
  const state={mid:null,on:false,data:null,loading:false,generation:0,dirty:false,version:0,editing:null,busy:false,catalog:[],countDrafts:C.drafts(),machineChanged:false,inputData:null};
  const historyView=window.VendingHistory({list:el('tobacco-history-list'),detail:el('tobacco-detail'),context:()=>state.mid+':'+state.generation,onError:message=>notice(message,'error')});
  let productEditor=null,salesHeader=null;
  const busyOwners=new Set(),committedCounts=new Set(),committedEditors=new WeakSet(),pendingHistoryRefresh=new Set(),operationLocks=new Set();
  let refreshHistoryWhenIdle=false;
  const historyActive=()=>state.on&&!el('tobacco-history').closest('[hidden]');
  const historyContext=()=>state.mid+':'+state.generation;
  const editorLoader=window.VendingHistory.loader({context:historyContext,active:historyActive,onError:e=>notice(e.message,'error')});
  const revisionLoader=window.VendingHistory.loader({context:historyContext,active:()=>historyActive()&&el('tobacco-revision-panel').open,onError:e=>notice(e.message,'error')});
  const historyMutation=window.VendingHistory.loader({context:()=>state.mid,active:historyActive});
  const inputMutation=C.scope(()=>state.mid,()=>state.on&&!el('tobacco-count-form').closest('[hidden]'));
  const placementMutation=C.scope(()=>state.mid,()=>state.on&&!el('tobacco-front').closest('[hidden]'));
  const historyRefresh=window.VendingHistory.loader({context:()=>state.mid,active:historyActive});
  function salesCommitted(mid){pendingHistoryRefresh.add(mid);C.salesChanged(mid);}
  function requestHistoryRefresh(){if(!historyActive()||!pendingHistoryRefresh.has(state.mid))return;if(state.busy||state.loading){refreshHistoryWhenIdle=true;return;}refreshHistoryWhenIdle=false;refreshCommittedHistory();}
  const readSummary=mid=>request('/api/tobacco/'+mid+'/checks?summary=true');
  async function refreshCommittedHistory(){
    if(!historyActive()||state.busy||state.loading)return;
    const mid=state.mid,ticket=historyRefresh.begin(mid),release=historyLock(ticket);
    editorLoader.invalidate();revisionLoader.invalidate();historyView.reset();
    el('tobacco-revision-panel').open=false;el('tobacco-revisions').replaceChildren();
    try{
      const summary=await readSummary(mid);
      if(!historyRefresh.current(ticket))return;
      renderHistory(summary);
      pendingHistoryRefresh.delete(mid);
    }catch(e){
      if(historyRefresh.current(ticket))notice((pendingHistoryRefresh.has(mid)?'保存は完了しています。':'')+'履歴の更新に失敗しました。 '+e.message,'error');
    }finally{release();}
  }
  function closeCommittedEditor(){if(state.editing&&committedEditors.has(state.editing)){state.editing=null;el('tobacco-editor').hidden=true;return true;}return false;}
  function invalidateHistory(){editorLoader.invalidate();revisionLoader.invalidate();historyMutation.invalidate();historyRefresh.invalidate();el('tobacco-revision-panel').open=false;el('tobacco-revisions').replaceChildren();}
  function operationLock(owner,controls){
    setBusy(true,owner);
    const unlock=C.lock(controls);
    function release(){
      if(!operationLocks.delete(release))return;
      unlock();setBusy(false,owner);
    }
    operationLocks.add(release);
    return release;
  }
  const historyLock=owner=>operationLock(owner,document.querySelectorAll('#panel-history button,#panel-history input,#panel-history select,#panel-history textarea,#operation-reload'));

  const layoutState=()=>({data:null,draft:null,dirty:false,version:null,saving:false,stockVersion:null,errors:new Map(),drafts:C.drafts()});
  const front=layoutState(),internal=layoutState();
  function setPlacementEditing(editing){el('tobacco-front-overview').hidden=editing;el('tobacco-placement-editor').hidden=!editing;}
  function frontPosition(element,row,column){element.dataset.row=row;element.dataset.column=column;element.style.gridRow=String(row);element.style.gridColumn=String(column);}
  function frontDevice(grid){const space=node('div','機器スペース');space.className='tobacco-front-device';space.setAttribute('aria-label','最上段右端2列は固定の機器スペース');space.style.gridRow='1';space.style.gridColumn='11 / span 2';grid.append(space);}
  function frontCard(product){return window.VendingPlacementCard({name:product?.name,imagePath:product?.image_path,price:product?.sale_price});}
  function layoutEditor(grid,layout,slots,place,label){
    const optionsTemplate=C.placementOptions({items:state.catalog.map(p=>({value:p.id,label:p.name+(p.is_active?'':'（無効）')})),empty:'未割当'});
    for(const slot of slots){
      const card=node('div');card.className='tobacco-front-slot';place(card,slot);
      const title=node('label',label(slot)),select=node('select'),preview=node('div');
      select.setAttribute('aria-label',label(slot)+'の銘柄');C.placementSelect(select,{optionsTemplate,value:slot.product_id??''});
      const stock=layout===internal?node('label','通常箱数'):null,key=layout===internal?[slot.face_number,slot.row_number,slot.position_number].join(':'):null;
      const stockInput=stock?numberInput(slot.usual_stock??null,'data-slot-usual',label(slot)+'の通常箱数'):null;
      const issue=stock?node('p'):null;
      if(stock){stock.className='tobacco-slot-stock';stock.append(stockInput);issue.className='tobacco-slot-error';issue.setAttribute('role','alert');issue.dataset.slotError='';
        stockInput.addEventListener('input',()=>{slot.usual_stock=stockInput.value;layout.dirty=true;layout.errors.delete(key);issue.hidden=true;});}
      const paint=()=>{
        const shown=frontCard(state.catalog.find(p=>p.id===slot.product_id));
        shown.removeAttribute('role');preview.replaceChildren(shown);card.dataset.productId=slot.product_id??'';
        if(stock){
          stock.hidden=slot.product_id===null;stockInput.value=slot.usual_stock??'';
          issue.textContent=layout.errors.get(key)||'';issue.hidden=!issue.textContent;
        }
      };
      select.addEventListener('change',()=>{const pid=select.value?Number(select.value):null;
        if(stock&&pid!==slot.product_id){const source=internal.data.stock_sources.find(b=>b.product_id===pid),other=internal.draft.some(s=>s!==slot&&s.product_id===pid);
          slot.usual_stock=pid&&!other&&source?.source==='legacy'?source.legacy_usual_stock:null;layout.errors.delete(key);}
        slot.product_id=pid;layout.dirty=true;paint();});
      title.append(select);card.append(title);if(stock)card.append(stock,issue);card.append(preview);grid.append(card);paint();
    }
  }
  function renderFront(){
    const view=el('tobacco-front-grid'),edit=el('tobacco-front-edit-grid');view.replaceChildren();edit.replaceChildren();
    if(!front.data)return;
    for(const slot of front.data.slots){const card=frontCard(slot.product);frontPosition(card,slot.row_number,slot.column_number);card.dataset.productId=slot.product_id??'';card.setAttribute('aria-label',slot.row_number+'段'+slot.column_number+'列 '+(slot.product?.name||'空き'));view.append(card);}
    frontDevice(view);
    layoutEditor(edit,front,front.draft,(card,s)=>frontPosition(card,s.row_number,s.column_number),s=>s.row_number+'段'+s.column_number+'列');
    frontDevice(edit);el('tobacco-front-save').disabled=state.loading;
  }
  function renderInternalNotice(){
    const sources=internal.data?.stock_sources||[],unplaced=sources.filter(b=>b.source==='legacy'&&b.is_active&&!b.slot_count),pending=sources.filter(b=>b.source==='legacy'&&b.unresolved);
    const messages=[];
    if(unplaced.length)messages.push('未配置の既存'+unplaced.length+'銘柄は、従来の通常箱数・実在庫を引き継いでいます。最初の枠を選ぶと旧通常箱数を初期表示します。');
    for(const b of pending)messages.push((state.catalog.find(p=>p.id===b.product_id)?.name||'銘柄')+'：内訳確定までは従来合計'+C.quantity(b.legacy_usual_stock,'箱')+'を一度だけ使います。各枠の通常箱数を入力して保存してください。');
    const transition=el('tobacco-internal-transition');
    transition.textContent=messages.join(' ');transition.hidden=!messages.length;
  }
  function renderInternal(){
    renderInternalNotice();
    for(const face of [1,2]){
      const board=el('tobacco-internal-grid-'+face);board.replaceChildren();if(!internal.data)continue;
      const counts=face===1?[12,12,12,11]:[4,11];
      counts.forEach((count,index)=>{
        const row=index+1,section=node('section'),title=node('h4',face+'面目 '+row+'段（'+count+'枠）'),grid=node('div');
        grid.className='tobacco-internal-row';grid.dataset.face=face;grid.dataset.row=row;grid.style.setProperty('--columns',String(face===2?11:count));
        if(face===2&&row===1){const space=node('div');space.className='tobacco-internal-space';space.style.gridColumn='1 / span 7';space.setAttribute('aria-label','銘柄を割り当てない余白');grid.append(space);}
        layoutEditor(grid,internal,internal.draft.filter(s=>s.face_number===face&&s.row_number===row),
          (card,s)=>{card.dataset.face=s.face_number;card.dataset.row=s.row_number;card.dataset.position=s.position_number;card.style.gridColumn=String(s.position_number+(face===2&&row===1?7:0));},
          s=>s.face_number+'面目 '+s.row_number+'段 '+s.position_number+'番');
        section.append(title,grid);board.append(section);
      });
    }
    el('tobacco-internal-save').disabled=state.loading;
  }
  const draftSlots=saved=>saved.slots.map(({product,...slot})=>({...slot}));
  function receiveLayout(layout,saved,mid){
    layout.data=saved;
    if(state.machineChanged&&layout.drafts.has(mid,layout===front?'tobacco-front':'tobacco-internal')){const cached=layout.drafts.get(mid,layout===front?'tobacco-front':'tobacco-internal');layout.draft=structuredClone(cached.slots);layout.version=cached.version;layout.stockVersion=cached.stockVersion;layout.dirty=true;}
    else if(!layout.dirty){
      layout.draft=draftSlots(saved);
      layout.version=saved.version;layout.stockVersion=saved.stock_version;
    }
  }
  async function changeLayout(layout,kind,render,reset=false){
    if(state.busy||layout.saving||state.loading)return;
    if(reset&&layout.dirty&&!window.confirm('未保存の配置を破棄し、保存済みの配置を読み込みますか？'))return;
    const mid=state.mid,ticket=placementMutation.begin(kind);layout.owner=ticket;layout.saving=true;
    const release=operationLock(ticket,document.querySelectorAll('#tobacco-front button,#tobacco-front input,#tobacco-front select,#operation-reload,#tobacco-count-form input,#tobacco-count-save,#tobacco-count-reset'));
    let committed=false;
    try{requireReady();layout.errors.clear();let body;
      if(!reset){const slots=layout.draft.map(s=>{if(kind==='front')return s;try{return {...s,usual_stock:integer(s.usual_stock===null?'':String(s.usual_stock),true)};}catch(e){e.position=[s.face_number,s.row_number,s.position_number];throw e;}});
        body={version:layout.version,slots};if(kind==='internal')body.stock_version=layout.stockVersion;}
      const endpoint='/api/tobacco/'+mid+'/'+kind+'-layout';
      const saved=await request(endpoint,reset?undefined:'PUT',body);
      committed=!reset;
      if(!placementMutation.owns(ticket))return;
      layout.dirty=false;
      layout.drafts.delete(mid,layout===front?'tobacco-front':'tobacco-internal');
      receiveLayout(layout,saved,mid);
      error('tobacco-'+kind+'-error','');
      if(layout===internal&&committed){
        C.salesChanged(mid);
        const [data,inside]=await Promise.all([request('/api/tobacco/'+mid+'/state'),request(endpoint)]);
        if(!placementMutation.owns(ticket))return;
        receiveLayout(internal,inside,mid);
        state.data=data;
        syncInput();
      }
      if(committed&&placementMutation.current(ticket))notice(kind==='front'?'正面の配置を保存しました。':'内部の配置を保存しました。');
    }catch(e){
      if(!placementMutation.owns(ticket))return;
      if(e.position)layout.errors.set(e.position.join(':'),e.message);
      error('tobacco-'+kind+'-error',committed?'配置は保存済みです。再読み込みで最新の状態を確認してください。 '+e.message:e.message);
    }finally{
      release();
      if(layout.owner===ticket){
        layout.owner=null;layout.saving=false;
        if(placementMutation.owns(ticket))render();
      }
    }
  }
  const saveFront=()=>changeLayout(front,'front',renderFront),resetFront=()=>changeLayout(front,'front',renderFront,true);
  const saveInternal=()=>changeLayout(internal,'internal',renderInternal),resetInternal=()=>changeLayout(internal,'internal',renderInternal,true);
  function setBusy(value,owner='legacy'){if(value)busyOwners.add(owner);else busyOwners.delete(owner);state.busy=busyOwners.size>0;window.VendingMachines.setBusy(owner,value);productEditor?.setExternalBusy(owner,value);if(!state.busy&&refreshHistoryWhenIdle){refreshHistoryWhenIdle=false;queueMicrotask(requestHistoryRefresh);}}
  function requireReady(){if(state.loading||!state.on||state.data?.machine.id!==state.mid)throw new Error('対象自販機の在庫を読み込み中です。読み込み完了後に操作してください。');}
  const money=C.money,date=C.date,local=C.localValue,request=C.request;
  const timestamp=value=>C.timestamp(value,C.labels.current);
  const integer=(value,blank=false)=>C.integer(value,{blank,label:'箱数・単価'});
  function error(id,value){C.rowError(el(id),value);}
  function notice(message,type='success'){window.showVendingNotification('tobacco',message,type);}
  function numberInput(value,attribute,label){const n=node('input');n.type='number';n.min='0';n.step='1';n.inputMode='numeric';n.value=value===null?'':String(value);n.setAttribute(attribute,'');n.setAttribute('aria-label',label);return n;}
  const automaticRestocks=new WeakSet();
  function clearUnconfirmedDefault(row,force=false){
    const restock=row.querySelector('[data-restock]');
    if(restock&&automaticRestocks.has(restock)&&restock.value==='0'&&row.querySelector('[data-count]').value===''&&(force||document.activeElement!==restock)){restock.value='';automaticRestocks.delete(restock);}
  }
  function restockFocus(input,row){
    C.selectOnFocus(input,{beforeFocus:()=>{if(input.value!=='')return;input.value='0';automaticRestocks.add(input);if(row.querySelector('[data-count]').value!=='')state.dirty=true;calculate();},afterBlur:()=>{clearUnconfirmedDefault(row,true);calculate();}});
  }
  function rowError(row,message){C.rowError(row.querySelector('[data-stock-error]'),message);}
  function collectRow(row){
    const baseline=row.dataset.baseline==='true',before=baseline?null:integer(row.querySelector('[data-count]').value,true),quantityInput=row.querySelector(baseline?'[data-after]':'[data-restock]');
    const quantity=!baseline&&before===null&&automaticRestocks.has(quantityInput)&&quantityInput.value==='0'?null:integer(quantityInput.value,true);
    if(baseline?quantity===null:before===null&&quantity===null)return null;
    if(!baseline&&before===null)throw new Error('補充前残数を入力してください。');
    if(!baseline&&quantity===null)throw new Error('補充数を入力してください。補充しなかった場合は0を入力します。');
    const after=baseline?quantity:before+quantity;
    if(!Number.isSafeInteger(after))throw new Error('補充後在庫が入力可能な範囲を超えています。');
    const added=integer(row.querySelector('[data-added]').value),removed=integer(row.querySelector('[data-removed]').value),price=integer(row.querySelector('[data-stock-price]').value);
    const sold=baseline?null:Number(row.dataset.previous)+added-removed-before;
    if(baseline&&(added||removed))throw new Error('初回は実際の補充後在庫だけを登録してください。');
    if(sold!==null&&sold<0)throw new Error('販売箱数が負数です。前回補充後＋途中補充－抜き取り－今回の補充前残数を確認してください。');
    return {product_id:Number(row.dataset.productId),before_quantity:before,...(baseline?{after_quantity:after}:{restock_quantity:quantity}),interim_added:added,removed,unit_price:price,sold,next_after:after};
  }
  function calculate(){let boxes=0,amount=0;
    el('tobacco-count-body').querySelectorAll('tr[data-product-id]').forEach(row=>{clearUnconfirmedDefault(row);row.querySelector('[data-next-stock]').textContent='補充後 —';try{const item=collectRow(row);row.querySelector('[data-sold]').textContent=item?(item.sold===null?'初回基準（売上なし）':C.quantity(item.sold,'箱')):'未確認';if(item){row.querySelector('[data-next-stock]').textContent=(item.sold===null?'初回在庫 ':'補充後 ')+C.quantity(item.next_after,'箱');if(item.sold!==null){boxes+=item.sold;amount+=item.sold*item.unit_price;}}rowError(row,'');}catch(e){row.querySelector('[data-sold]').textContent='要訂正';rowError(row,e.message);}});
    C.total(el('tobacco-count-total'),{amount,quantity:boxes,unit:'箱'});
    updatePreviousSummary();
  }
  function updatePreviousSummary(){
    if(!salesHeader)return;
    const rows=[...el('tobacco-count-body').querySelectorAll('tr[data-product-id]')];
    const targets=rows.filter(row=>{
      const before=row.querySelector('[data-count]'),restock=row.querySelector('[data-restock]');
      return before?.value!=='' || Boolean(restock&&restock.value!==''&&!(automaticRestocks.has(restock)&&restock.value==='0'));
    });
    const ids=new Set((targets.length?targets:rows).map(row=>Number(row.dataset.productId)));
    salesHeader.summary(C.previousSummary((state.inputData?.brands||[]).filter(brand=>ids.has(brand.product_id))));
  }
  function nextCount(event,input){C.quantityNavigation(event,input,{root:el('tobacco-count-body'),selector:'[data-count],[data-restock]',previous:el('tobacco-current'),next:el('tobacco-count-save')});}
  function followInputOrder(data){
    // No client-side sort: reuse the API sequence and the existing row nodes.
    // Keep stale draft-only rows until the existing conflict/reset flow handles
    // them, rather than dropping the user's quantities on a placement change.
    const body=el('tobacco-count-body'),original=[...body.querySelectorAll('tr[data-product-id]')],rows=new Map(original.map(r=>[Number(r.dataset.productId),r])),ordered=[];
    for(const brand of data.brands){const row=rows.get(brand.product_id);if(row){ordered.push(row);rows.delete(brand.product_id);}}
    ordered.push(...rows.values());if(ordered.every((row,index)=>row===original[index]))return;
    const focused=body.contains(document.activeElement)?document.activeElement:null;
    ordered.forEach(row=>body.append(row));if(focused)focused.focus({preventScroll:true});
  }
  function syncInput(){
    if(!state.on||state.data?.machine.id!==state.mid||el('tobacco-count-form').closest('[hidden]')||state.version===state.data.version)return;
    if(state.dirty)error('tobacco-count-error','在庫・内部配置が更新されています。入力を保持しています。保存前に「入力を再読込」で確認してください。');
    else renderInput();
  }
  function renderInput(data=state.data){
    state.inputData=structuredClone(data);state.dirty=false;state.version=data.version;el('tobacco-count-form').dataset.version=state.version;el('tobacco-count-form').dataset.machineId=state.mid;el('tobacco-current').value=local();el('tobacco-note').value='';error('tobacco-count-error','');
    el('tobacco-count-body').replaceChildren();
    data.brands.filter(b=>b.is_active).forEach(b=>{
      const row=node('tr');row.dataset.productId=b.product_id;row.dataset.baseline=String(!b.previous);row.dataset.previous=b.previous?.after_quantity??'';
      const name=node('td',b.name),details=node('details'),summary=node('summary','調整・箱単価'),fields=node('div');details.className='tobacco-adjustments';details.append(summary,fields);
      for(const [attr,label,value] of [['data-added','途中補充',0],['data-removed','売上以外の抜き取り',0],['data-stock-price','今回の箱単価（円）',b.sale_price]]){const wrap=node('label',label),input=numberInput(value,attr,b.name+'の'+label);wrap.append(input);fields.append(wrap);input.addEventListener('input',()=>{state.dirty=true;calculate();});}
      const e=node('p');e.dataset.stockError='';e.className='tobacco-row-error';e.setAttribute('role','alert');e.hidden=true;name.append(details,e);row.append(name);
      row.append(node('td',b.previous?C.quantity(b.previous.after_quantity,'箱')+' / '+date(b.previous.checked_at):'初回（基準なし）'));
      const before=node('td'),restock=node('td'),quantity=numberInput(null,b.previous?'data-restock':'data-after',b.name+(b.previous?'の補充数':'の初回の実在庫'));
      if(b.previous){const input=numberInput(null,'data-count',b.name+'の補充前残数');C.selectOnFocus(input);input.enterKeyHint='next';input.addEventListener('keydown',ev=>nextCount(ev,input));input.addEventListener('input',()=>{state.dirty=true;calculate();});before.append(input);}
      else{before.textContent='—（初回）';quantity.dataset.count='';const label=node('span','初回の実在庫');label.className='tobacco-stock-note';restock.append(label);}
      if(b.previous)restockFocus(quantity,row);else C.selectOnFocus(quantity);
      quantity.enterKeyHint='next';quantity.addEventListener('keydown',ev=>nextCount(ev,quantity));quantity.addEventListener('input',()=>{automaticRestocks.delete(quantity);state.dirty=true;calculate();});
      const next=node('span','補充後 —');next.dataset.nextStock='';next.className='tobacco-stock-note';restock.append(quantity,next);
      const sold=node('td','未確認');sold.dataset.sold='';const usual=node('td',b.usual_stock===null?'未設定':C.quantity(b.usual_stock,'箱'));usual.dataset.usualStock='';row.append(usual,before,restock,sold);el('tobacco-count-body').append(row);
    });calculate();
  }
  function stash(){if(!state.on||!state.data||state.data.machine.id!==state.mid)return;
    el('tobacco-count-body').querySelectorAll('tr[data-product-id]').forEach(row=>clearUnconfirmedDefault(row,true));
    if(state.dirty)state.countDrafts.set(state.mid,'tobacco-count',{data:state.inputData,version:state.version,date:el('tobacco-current').value,note:el('tobacco-note').value,rows:[...el('tobacco-count-body').querySelectorAll('tr[data-product-id]')].map(row=>({id:row.dataset.productId,open:row.querySelector('details').open,fields:[...row.querySelectorAll('input')].map(i=>({attr:[...i.attributes].find(a=>a.name.startsWith('data-'))?.name,value:i.value,checked:i.checked}))}))});
  }
  function restoreCount(draft){renderInput(draft.data);state.version=draft.version;state.dirty=true;el('tobacco-count-form').dataset.version=state.version;el('tobacco-current').value=draft.date;el('tobacco-note').value=draft.note;for(const saved of draft.rows){const row=el('tobacco-count-body').querySelector('tr[data-product-id="'+saved.id+'"]');if(!row)continue;row.querySelector('details').open=saved.open;for(const f of saved.fields){const input=row.querySelector('['+f.attr+']');if(input){input.value=f.value;input.checked=f.checked;}}}calculate();if(state.version!==state.data.version)error('tobacco-count-error','在庫が更新されています。入力を保持しています。保存前に「入力を再読込」で確認してください。');}
  function checkTable(check){const table=node('table');table.className='product-table history-highlight';const head=node('thead'),tr=node('tr');['銘柄・販売期間','前回補充後','補充前','途中補充','抜き取り','補充後','販売箱数','当時箱単価','金額'].forEach(t=>tr.append(node('th',t)));head.append(tr);table.append(head);const body=node('tbody');check.items.forEach(i=>{const row=node('tr');[i.product_name+' / '+date(i.previous_checked_at)+'～'+date(check.checked_at),i.previous_after===null?'—':C.quantity(i.previous_after,'箱'),i.before_quantity===null?'—':C.quantity(i.before_quantity,'箱'),C.quantity(i.interim_added,'箱'),C.quantity(i.removed,'箱'),C.quantity(i.after_quantity,'箱'),i.sold_quantity===null?'初回基準（売上なし）':C.quantity(i.sold_quantity,'箱'),money(i.unit_price),i.sales_amount===null?'—':money(i.sales_amount)].forEach(t=>row.append(node('td',t)));body.append(row);});table.append(body);return table;}
  const loadCheck=(mid,id)=>request('/api/tobacco/'+mid+'/checks/'+id);
  function renderCheck(check){el('tobacco-detail-title').textContent=C.labels.current+'：'+date(check.checked_at)+' / '+(check.items.every(i=>i.sold_quantity===null)?'初回在庫（売上計上なし）':'販売箱数 '+C.quantity(check.total_boxes,'箱')+' / '+money(check.total_amount))+(check.canceled_at?' / 取消済み（集計対象外）':'');el('tobacco-detail-note').textContent=check.note?'メモ：'+check.note:'';el('tobacco-detail-note').hidden=!check.note;el('tobacco-detail-body').replaceChildren(checkTable(check));}
  const showCheck=(id,options)=>{const mid=state.mid;return historyView.show(id,()=>loadCheck(mid,id),renderCheck,options);};
  function editFromHistory(id,version){if(state.busy||!historyActive())return;const mid=state.mid;return editorLoader.load(id,()=>loadCheck(mid,id),saved=>{if(saved.canceled_at)throw new Error('この確認は取消済みです。');openEdit(saved,version);});}
  function renderHistory({checks,version}){
    const mid=state.mid;
    // Capture the stock revision at action start, including later internal saves.
    const actionVersion=()=>Math.max(version,internal.stockVersion);
    historyView.reset();
    const wrap=el('tobacco-history-list'),top=wrap.scrollTop,left=wrap.scrollLeft,body=el('tobacco-history-body');body.replaceChildren();
    for(const check of checks){
      const status=(check.canceled_at?'取消済み（集計対象外）':'有効')+(check.initial_inventory?' / 初回在庫（売上計上なし）':'');
      const row=window.VendingHistory.recordRow({id:check.id,attribute:'checkId',values:[date(check.checked_at),check.initial_inventory?'—':C.quantity(check.total_boxes,'箱'),check.initial_inventory?'—':money(check.total_amount),status],canceled:Boolean(check.canceled_at)});
      const extra=check.canceled_at?[]:[{label:'編集',click:()=>editFromHistory(check.id,actionVersion())},{label:'取消',danger:true,click:()=>cancel(check,actionVersion())}];
      row.append(historyView.actions(check.id,()=>loadCheck(mid,check.id),renderCheck,extra));body.append(row);
    }
    if(!checks.length)window.VendingHistory.empty(body,'在庫確認の記録はありません。',5);
    wrap.scrollTop=top;wrap.scrollLeft=left;
  }
  function renderRevisions(){const mid=state.mid;return revisionLoader.load(mid,()=>request('/api/tobacco/'+mid+'/revisions'),revisions=>{
    const root=el('tobacco-revisions');root.replaceChildren();if(!revisions.length)root.append(node('p','訂正・取消の記録はありません。'));
    for(const revision of revisions){const detail=window.VendingHistory.revision({title:(revision.action==='cancel'?'取消前':'訂正前')+' / '+date(revision.changed_at),render:detail=>{
      for(const check of revision.snapshot.checks){detail.append(node('h4',date(check.checked_at)+(check.canceled_at?' / 取消済み':'')));const wrap=node('div');wrap.className='table-wrap';wrap.append(checkTable(check));detail.append(wrap);}
    },onError:e=>notice(e.message,'error')});root.append(detail);}

  });}
  function openEdit(check,version){state.editing={check,version};el('tobacco-editor').hidden=false;el('tobacco-edit-date').value=local(check.checked_at);el('tobacco-edit-note').value=check.note||'';error('tobacco-edit-error','');const root=el('tobacco-edit-items');root.replaceChildren();check.items.forEach(item=>{const row=node('tr');row.dataset.productId=item.product_id;row.append(node('td',item.product_name));for(const key of ['before_quantity','after_quantity','interim_added','removed','unit_price']){const cell=node('td'),input=numberInput(item[key],'data-'+key.replaceAll('_','-'),item.product_name+'の'+({before_quantity:'補充前残数',after_quantity:'補充後在庫',interim_added:'途中補充',removed:'抜き取り',unit_price:'保存単価'}[key]));cell.append(input);row.append(cell);}root.append(row);});el('tobacco-editor').scrollIntoView({block:'start'});}
  function impact(preview){return preview.checks.filter(c=>preview.affected_checks.includes(c.id)).map(c=>date(c.checked_at)+(c.canceled_at?' 取消済み':' 販売箱数 '+C.quantity(c.total_boxes,'箱')+' / '+money(c.total_amount))).join('\n');}
  // A check changes the stock chain, but never the layout or the catalogue.
  async function refreshCheck(mid,result,previousVersion){
    salesCommitted(mid);
    if(!state.on||mid!==state.mid)return;
    if(!internal.dirty&&internal.stockVersion===previousVersion)internal.stockVersion=result.version;
    const generation=state.generation;
    const [data,summary]=await Promise.all([request('/api/tobacco/'+mid+'/state'),readSummary(mid)]);
    if(generation!==state.generation||mid!==state.mid||!state.on)return;
    state.data=data;
    if(committedCounts.delete(mid))renderInput();
    else syncInput();
    revisionLoader.invalidate();
    el('tobacco-revision-panel').open=false;el('tobacco-revisions').replaceChildren();
    renderHistory(summary);
    pendingHistoryRefresh.delete(mid);
  }
  async function cancel(check,version){
    if(state.busy||state.loading||!historyActive())return;
    const mid=state.mid,originalEditor=state.editing,name=state.data.machine.name,endpoint='/api/tobacco/'+mid+'/checks/'+check.id+'/cancel';
    editorLoader.invalidate();revisionLoader.invalidate();const ticket=historyMutation.begin(check.id);const release=historyLock(ticket);let committed=false;
    try{
      const preview=await request(endpoint+'?preview=true','POST',{version});if(!historyMutation.current(ticket))return;
      if(!window.confirm(name+'\n'+date(check.checked_at)+'\n'+C.quantity(check.total_boxes,'箱')+' / '+money(check.total_amount)+'\nこの確認を取り消し、後続の基準・販売箱数・期間も再計算します。\n'+impact(preview)))return;
      const result=await request(endpoint,'POST',{version});committed=true;if(originalEditor?.check.id===check.id)committedEditors.add(originalEditor);
      if(state.editing===originalEditor&&historyMutation.current(ticket))closeCommittedEditor();
      await refreshCheck(mid,result,version);if(!historyMutation.current(ticket))return;
      await showCheck(check.id,{scroll:false});if(!historyMutation.current(ticket))return;
      notice('取消と後続の再計算を保存しました。');
    }catch(e){if(historyMutation.current(ticket))notice(committed?'取消は保存済みです。一覧の更新に失敗しました。再操作せず「履歴を再読み込み」で確認してください。 '+e.message:e.message,'error');}
    finally{release();}
  }
  async function saveHistoryEdit(event){
    event.preventDefault();if(state.busy||!state.editing||!historyActive())return;
    if(closeCommittedEditor()){notice('訂正は保存済みです。再送せず「履歴を再読み込み」で確認してください。','error');return;}
    editorLoader.invalidate();revisionLoader.invalidate();const mid=state.mid,editing=state.editing,id=editing.check.id,ticket=historyMutation.begin(id);const release=historyLock(ticket);let committed=false;
    try{
      const items=[...el('tobacco-edit-items').querySelectorAll('tr')].map(row=>{const item={product_id:Number(row.dataset.productId)};for(const key of ['before_quantity','after_quantity','interim_added','removed','unit_price'])item[key]=integer(row.querySelector('[data-'+key.replaceAll('_','-')+']').value,key==='before_quantity');return item;});
      const body={version:editing.version,checked_at:timestamp(el('tobacco-edit-date').value),note:C.note(el('tobacco-edit-note').value),items},endpoint='/api/tobacco/'+mid+'/checks/'+id;
      const preview=await request(endpoint+'?preview=true','PUT',body);if(!historyMutation.current(ticket)||state.editing!==editing)return;
      if(!window.confirm('訂正と後続の再計算を保存しますか？\n'+impact(preview)))return;
      const result=await request(endpoint,'PUT',body);committed=true;committedEditors.add(editing);
      if(state.editing===editing&&historyMutation.current(ticket))closeCommittedEditor();
      await refreshCheck(mid,result,editing.version);if(!historyMutation.current(ticket))return;
      await showCheck(id,{scroll:false});if(!historyMutation.current(ticket))return;
      notice('訂正と後続の再計算を保存しました。');
    }catch(e){if(historyMutation.current(ticket)){if(committed)notice('訂正は保存済みです。一覧の更新に失敗しました。再操作せず「履歴を再読み込み」で確認してください。 '+e.message,'error');else error('tobacco-edit-error',e.message);}}
    finally{release();}
  }
  async function saveCount(event){
    event.preventDefault();if(state.busy||state.loading)return;
    if(pendingHistoryRefresh.has(state.mid)&&!committedCounts.has(state.mid)){error('tobacco-count-error','売上履歴が更新されています。入力は保持しています。「入力を再読込」で最新の実在庫を確認してください。');return;}
    if(committedCounts.has(state.mid)){error('tobacco-count-error','売上確認は保存済みです。再保存せず「入力を再読込」で最新の実在庫を確認してください。');return;}
    const mid=state.mid,rows=[...el('tobacco-count-body').querySelectorAll('tr[data-product-id]')],items=[];let invalid=false;
    for(const row of rows)try{const item=collectRow(row);if(item){delete item.sold;delete item.next_after;items.push(item);}rowError(row,'');}catch(e){invalid=true;rowError(row,e.message);}
    if(invalid){error('tobacco-count-error','該当する銘柄を訂正してください。入力は保持しています。');return;}
    if(!items.length){error('tobacco-count-error','補充前残数と補充数（初回は実在庫）を入力してください。空欄は未確認です。');return;}
    const ticket=inputMutation.begin(mid),release=operationLock(ticket,document.querySelectorAll('#tobacco-count-form input,#tobacco-count-form button,#tobacco-front select,#tobacco-front input,#tobacco-front button,#operation-reload'));let committed=false;
    try{requireReady();const result=await request('/api/tobacco/'+mid+'/checks','POST',{version:state.version,...salesHeader.validate(),items});committed=true;committedCounts.add(mid);state.countDrafts.delete(mid,'tobacco-count');
      state.dirty=false;await refreshCheck(mid,result,state.version);if(!inputMutation.current(ticket))return;
      notice(result.check.items.every(i=>i.sold_quantity===null)?'初回基準を保存しました（売上計上なし）。':'実在庫を保存しました。販売箱数 '+C.quantity(result.check.total_boxes,'箱')+' / '+money(result.check.total_amount));
    }catch(e){if(inputMutation.current(ticket)){error('tobacco-count-error',committed?'売上確認は保存済みです。再保存せず「入力を再読込」で確認してください。 '+e.message:e.message);const row=rows.find(r=>Number(r.dataset.productId)===e.productId);if(!committed&&row)rowError(row,e.message);}}
    finally{release();}
  }
  async function load(mid,reset=false,{catalog:providedCatalog}={}){
    if(historyActive())closeCommittedEditor();historyView.reset();editorLoader.invalidate();revisionLoader.invalidate();el('tobacco-revision-panel').open=false;el('tobacco-revisions').replaceChildren();historyMutation.invalidate();inputMutation.invalidate();placementMutation.invalidate();historyRefresh.invalidate();
    const generation=++state.generation;state.mid=mid;state.loading=true;
    el('tobacco-front').setAttribute('aria-busy','true');el('tobacco-front-save').disabled=true;el('tobacco-internal-save').disabled=true;
    // Old rows refer to the pre-reload stock revision until the list is replaced.
    const releaseRows=C.lock(document.querySelectorAll('#tobacco-history-body button,#history-reload'));
    const catalogTicket=productEditor.catalogToken();
    try{
      const [data,catalog,layout,inside,summary]=await Promise.all([
        request('/api/tobacco/'+mid+'/state'),providedCatalog||request('/api/tobacco/products'),
        request('/api/tobacco/'+mid+'/front-layout'),request('/api/tobacco/'+mid+'/internal-layout'),readSummary(mid)
      ]);
      if(generation!==state.generation||mid!==state.mid||!state.on)return false;
      state.data=data;state.loading=false;productEditor.receive(catalog,catalogTicket);el('tobacco-front').setAttribute('aria-busy','false');
      receiveLayout(front,layout,mid);receiveLayout(internal,inside,mid);
      renderFront();renderInternal();
      if(state.machineChanged&&state.countDrafts.has(mid,'tobacco-count')&&!committedCounts.has(mid))restoreCount(state.countDrafts.get(mid,'tobacco-count'));
      else if(reset||committedCounts.has(mid)||!state.dirty){state.countDrafts.delete(mid,'tobacco-count');renderInput(data);}
      else if(state.version!==data.version)error('tobacco-count-error','在庫・内部配置が更新されています。入力を保持しています。保存前に「入力を再読込」で確認してください。');
      followInputOrder(data);state.machineChanged=false;renderHistory(summary);
      committedCounts.delete(mid);pendingHistoryRefresh.delete(mid);
      return true;
    }catch(e){if(generation!==state.generation||mid!==state.mid||!state.on)return false;state.loading=false;el('tobacco-front').setAttribute('aria-busy','false');renderFront();renderInternal();throw e;}
    finally{releaseRows();if(generation===state.generation&&mid===state.mid){state.loading=false;el('tobacco-front').setAttribute('aria-busy','false');}}
  }
  function activate(on,mid){if(state.mid!==mid){for(const release of operationLocks)release();stash();for(const layout of [front,internal]){if(layout.dirty&&state.on)layout.drafts.set(state.mid,layout===front?'tobacco-front':'tobacco-internal',{version:layout.version,slots:structuredClone(layout.draft),stockVersion:layout.stockVersion});layout.owner=null;layout.saving=false;layout.data=null;layout.draft=null;layout.dirty=false;layout.version=null;layout.stockVersion=null;layout.errors.clear();}
    for(const id of ['tobacco-front-grid','tobacco-front-edit-grid','tobacco-internal-grid-1','tobacco-internal-grid-2'])el(id).replaceChildren();error('tobacco-front-error','');error('tobacco-internal-error','');historyView.reset();invalidateHistory();inputMutation.invalidate();placementMutation.invalidate();state.generation++;state.dirty=false;state.editing=null;state.machineChanged=true;el('tobacco-revision-panel').open=false;el('tobacco-editor').hidden=true;el('tobacco-count-body').replaceChildren();el('tobacco-history-body').replaceChildren();el('tobacco-revisions').replaceChildren();}state.on=on;state.mid=mid;
    el('tobacco-front').hidden=!on;
    for(const id of ['tobacco-count-form','tobacco-history','tobacco-master'])el(id).hidden=!on;
    for(const id of ['confirmation-form','beverage-history-list','placement-help','layout-tabs','beverage-master'])el(id).hidden=on;
    for(const type of ['display','internal'])el('layout-panel-'+type).hidden=on||el('layout-tab-'+type).getAttribute('aria-selected')!=='true';
    if(on)for(const id of ['confirmation-detail','history-editor','history-revisions'])el(id).hidden=true;
  }
  function initialize(){
    salesHeader=C.salesHeader({root:el('tobacco-header'),previousId:'tobacco-previous',currentId:'tobacco-current',noteId:'tobacco-note'});
    productEditor=window.VendingProductEditor({
      kind:'tobacco',source:'tobacco',savedMessage:'商品マスタに銘柄を保存しました。',
      elements:{form:'tobacco-product-form',id:'tobacco-product-id',name:'tobacco-product-name',
        price:'tobacco-product-price',order:'tobacco-product-order',note:'tobacco-product-note',
        submit:'tobacco-product-save',reset:'tobacco-product-reset',reload:'tobacco-product-reload',
        tableBody:'tobacco-product-list',imageFile:'tobacco-image-file',imagePreview:'tobacco-image-preview',
        imagePreviewArea:'tobacco-image-preview-area',imagePreviewNote:'tobacco-image-note',
        imageCancel:'tobacco-image-cancel',imageReprocess:'tobacco-image-reprocess',
        backgroundRemoval:'tobacco-background-removal',error:'tobacco-product-error'},
      api:{list:'/api/tobacco/products',create:'/api/tobacco/products',update:id=>'/api/tobacco/products/'+id,
        updateMethod:'PUT',deactivate:id=>'/api/products/'+id+'/deactivate',delete:id=>'/api/products/'+id},
      onCatalog:products=>{state.catalog=products;},isBlocked:()=>state.busy||state.loading,
      onBusy:(value,ticket)=>setBusy(value,ticket),
      onChanged:detail=>{if(state.on)load(state.mid,false,{catalog:detail.products}).catch(e=>notice(e.message,'error'));}
    });
    const historyObserver=new MutationObserver(()=>{if(historyActive()){closeCommittedEditor();requestHistoryRefresh();}});
    for(const id of ['panel-sales','panel-history'])historyObserver.observe(el(id),{attributes:true,attributeFilter:['hidden']});
    const inputObserver=new MutationObserver(records=>{if(el('tobacco-count-form').closest('[hidden]')||records.some(record=>record.oldValue===null))inputMutation.invalidate();syncInput();if(state.on&&!el('tobacco-count-form').closest('[hidden]')&&pendingHistoryRefresh.has(state.mid))error('tobacco-count-error','売上履歴が更新されています。入力は保持しています。「入力を再読込」で最新の実在庫を確認してください。');});
    for(const id of ['panel-sales','panel-input'])inputObserver.observe(el(id),{attributes:true,attributeFilter:['hidden'],attributeOldValue:true});
    window.VendingProductEditors={...(window.VendingProductEditors||{}),tobacco:productEditor};
    el('tobacco-front-save').addEventListener('click',saveFront);
    el('tobacco-front-reset').addEventListener('click',resetFront);
    el('tobacco-internal-save').addEventListener('click',saveInternal);el('tobacco-internal-reset').addEventListener('click',resetInternal);
    el('machine-add-open').addEventListener('click',()=>{el('machine-add-form').hidden=false;el('machine-add-name').focus();});el('machine-add-close').addEventListener('click',()=>el('machine-add-form').hidden=true);
    el('machine-add-form').addEventListener('submit',async e=>{e.preventDefault();if(state.busy)return;setBusy(true);try{const result=await request('/api/vending-machines','POST',{name:el('machine-add-name').value.trim(),machine_type:el('machine-add-type').value});el('machine-add-form').reset();el('machine-add-form').hidden=true;await window.VendingTobacco.onMachineAdded(result.id);notice('自販機を追加しました。');}catch(e){error('machine-add-error',e.message);}finally{setBusy(false);}});
    el('tobacco-open-placement').addEventListener('click',()=>el('main-tab-placement').click());
    for(const id of ['tobacco-current','tobacco-note'])el(id).addEventListener('input',()=>{state.dirty=true;});
    el('tobacco-count-reset').addEventListener('click',()=>{if(state.busy||state.loading)return;if(!state.dirty||window.confirm('入力中の箱数を破棄し、最新の実在庫から入力し直しますか？'))load(state.mid,true).catch(e=>error('tobacco-count-error',e.message));});
    el('tobacco-count-form').addEventListener('submit',saveCount);
    el('tobacco-revision-panel').addEventListener('toggle',()=>{if(el('tobacco-revision-panel').open)renderRevisions();else revisionLoader.invalidate();});
    el('tobacco-revisions-reload').addEventListener('click',()=>{if(el('tobacco-revision-panel').open)renderRevisions();});
    el('tobacco-edit-close').addEventListener('click',()=>{if(state.busy)return;editorLoader.invalidate();el('tobacco-editor').hidden=true;state.editing=null;});
    el('tobacco-editor').addEventListener('submit',saveHistoryEdit);
  }
  window.VendingTobacco={activate,load,reloadHistory:refreshCommittedHistory,setPlacementEditing,onMachineAdded:null,isEditing:()=>Boolean(state.editing)};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',initialize,{once:true});else initialize();
}());
