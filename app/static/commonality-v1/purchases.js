(() => {
  'use strict';
  const common=window.VendingCommon, field=id=>document.getElementById('purchase-'+id);
  const panel=document.getElementById('panel-purchase'), form=field('form');
  const product=field('product'), size=field('size'), price=field('price');
  const type=()=>window.VendingMachines.selectedMachine?.machine_type;
  const boxes=()=>type()==='tobacco';
  const unit=()=>boxes()?'箱':'本';
  const url=()=>'/api/purchases/'+(boxes()?'box':'bottle');
  const loading=common.scope(type);
  const body=field('items'), day=field('day'), drafts=new Map();
  let products=[], records=[], draft, saving=false;
  function status(message){
    field('status').textContent=message;
    field('status').hidden=!message;
  }
  function unitPrice(amount,units){
    return (amount/units).toLocaleString('ja-JP',{maximumFractionDigits:2})+'円/'+unit();
  }
  function preview(){
    field('unit').textContent='1'+unit()+'あたりの仕入単価　'+
      (size.value&&price.value&&size.validity.valid&&price.validity.valid?unitPrice(price.value,size.value):'―');
  }
  function selected(fill){
    const item=products.find(p=>String(p.id)===product.value);
    if(fill)size.value=item?.pack_size??'';
    field('image').replaceChildren();
    if(item)field('image').append(window.VendingPlacementImage({name:item.name,imagePath:item.image_path}));
    preview();
  }
  function editMode(editing){
    field('edit').hidden=!editing;field('batch').hidden=editing;
    for(const input of [product,size,price])input.disabled=!editing;
    for(const input of body.querySelectorAll('input,select'))input.disabled=editing;
  }
  function reset(){
    editMode(false);
    price.value='';
    product.value='';
    form.dataset.entry='';
    day.value=draft.day;
    field('submit').textContent='登録する';
    selected(true);
    collect();
  }
  function buildRows(){
    const active=new Set();
    for(const p of products){
      active.add(p.id);
      let line=draft.lines.get(p.id);
      if(!line){
        const row=document.createElement('tr'),name=row.insertCell(),error=document.createElement('p');
        row.dataset.productId=p.id;
        error.className='normal-row-error';error.id='purchase-error-'+p.id;error.setAttribute('role','alert');
        const mode=document.createElement('select');
        row.insertCell().append(mode);
        function numeric(min){
          const input=document.createElement('input');
          Object.assign(input,{type:'number',min,step:'1',inputMode:'numeric'});
          input.setAttribute('aria-describedby',error.id);
          common.selectOnFocus(input);
          input.onkeydown=e=>{
            if(e.key==='Enter')common.quantityNavigation(e,input,{root:body,selector:'input',
              previous:day,next:field('submit'),shiftEnterReverse:true});
          };
          row.insertCell().append(input);
          return input;
        }
        line={row,name,error,mode,q:numeric(1),price:numeric(0),amount:row.insertCell()};
        draft.lines.set(p.id,line);
      }
      const {row,name,error,mode,q,price}=line;
      const label=p.name+' / '+p.capacity+(p.is_active?'':'（無効）');
      name.replaceChildren(window.VendingPlacementImage({name:p.name,imagePath:p.image_path}),label,error);
      for(const [input,title] of [[mode,'仕入単位'],[q,'仕入数量'],[price,'仕入単価（税込・円）']])
        input.setAttribute('aria-label',label+'の'+title);
      const old=mode.value,pack=boxes()?'カートン':'ケース';
      const bulk=new Option(pack+(p.pack_size?'（'+p.pack_size+unit()+'）':'（入数未設定）'),'case');
      bulk.disabled=!p.pack_size;
      mode.replaceChildren(bulk,new Option('個（'+unit()+'）','piece'));
      const entered=q.value||price.value||q.validity.badInput||price.validity.badInput;
      mode.value=entered||line.chosen?old:(p.pack_size?'case':'piece');
      if(!entered)line.changed=false;
      else if(old==='case'&&line.size!==p.pack_size)line.changed=true;
      mode.onchange=()=>{line.chosen=true;line.changed=false;collect();};
      line.size=p.pack_size;line.removed=false;
      body.append(row);
    }
    for(const [id,line] of draft.lines){
      if(active.has(id))continue;
      if(line.q.value||line.price.value||line.q.validity.badInput||line.price.validity.badInput){
        line.removed=true;body.append(line.row);
      }
      else{line.row.remove();draft.lines.delete(id);}
    }
    editMode(!!form.dataset.entry);
    collect();
  }
  function collect(){
    const items=[];
    let total=0,invalid=null;
    for(const [id,line] of draft.lines){
      const {mode,q,price,error,amount}=line;
      common.rowError(error,'');amount.textContent='―';
      try{
        if(q.validity.badInput||price.validity.badInput)throw Error('整数で入力してください。');
        if(!q.value&&!price.value)continue;
        if(line.removed)throw Error('商品がありません。入力を取り消してください。');
        if(!q.value||!price.value)throw Error('数量と単価を両方入力してください。');
        const quantity=common.integer(q.value),value=common.integer(price.value,{label:'単価'});
        if(!quantity)throw Error('数量は1以上で入力してください。');
        const pack_size=mode.value==='case'?line.size:1;
        if(!pack_size||line.changed)throw Error('入数が変更されました。単位を選び直してください。');
        const count=quantity*pack_size,subtotal=quantity*value;
        if(!Number.isSafeInteger(count)||!Number.isSafeInteger(total+subtotal))throw Error('数量または合計金額が大きすぎます。');
        total+=subtotal;
        items.push({product_id:id,mode:mode.value,pack_size,quantity,price:value});
        amount.textContent=common.money(subtotal)+'（'+count+unit()+'）';
      }catch(e){
        common.rowError(error,e.message);
        invalid??=(!q.value||!q.validity.valid)?q:price;
      }
    }
    field('total').textContent='登録対象 '+items.length+'商品　合計 '+common.money(total);
    return {items,invalid};
  }
  function render(){
    const root=field('rows'), query=field('search').value.trim().toLowerCase();
    const from=field('from').value,to=field('to').value;
    root.replaceChildren();
    for(const r of records){
      if(!r.name.toLowerCase().includes(query)||(from&&r.purchased_on<from)||(to&&r.purchased_on>to))continue;
      const row=root.insertRow();
      for(const text of [r.purchased_on,r.name+' / '+r.capacity,r.pack_size+unit(),common.money(r.price),unitPrice(r.price,r.pack_size)])
        row.insertCell().textContent=text;
      const actions=row.insertCell();
      for(const label of ['編集','削除']){
        const button=document.createElement('button');
        button.type='button';button.className='table-button';button.textContent=label;
        button.onclick=()=>{
          if(label==='削除'){
            if(confirm(r.name+' / '+r.capacity+'　'+r.purchased_on+'　'+common.money(r.price)+' の仕入履歴を削除しますか？'))
              commit('DELETE',r.id);
            return;
          }
          field('new').click();
          editMode(true);
          form.dataset.entry=r.id;field('submit').textContent='変更を保存';
          field('day').value=r.purchased_on;product.value=r.product_id;
          size.value=r.pack_size;price.value=r.price;selected(false);
        };
        actions.append(button);
      }
    }
    if(!root.rows.length){
      const cell=root.insertRow().insertCell();cell.colSpan=6;cell.textContent='該当する仕入履歴はありません。';
    }
  }
  async function load(){
    if(panel.hidden||!type()||saving)return;
    const ticket=loading.begin();
    const history=!field('history').hidden;
    status('');
    if(history)field('rows').replaceChildren();
    try{
      const [items,rows]=await Promise.all([common.request(boxes()?'/api/tobacco/products':'/api/products'),
        history?common.request(url()):null]);
      if(!loading.current(ticket))return;
      products=items.filter(p=>p.quantity_unit===(boxes()?'box':'bottle'));
      common.placementSelect(product,{value:product.value,empty:'商品を選択してください',
        items:products.map(p=>({value:p.id,label:p.name+' / '+p.capacity+(p.is_active?'':'（無効）')}))});
      selected(false);
      buildRows();
      if(rows){records=rows;render();}
    }catch(e){if(loading.current(ticket))status(e.message);}
  }
  async function commit(method,id,data){
    if(saving)return;
    saving=true;loading.invalidate();
    const release=common.lock(panel.querySelectorAll('input,select,button'));
    window.VendingMachines.setBusy('purchase',true);
    try{
      await common.request(url()+(id?'/'+id:''),method,data);
    }catch(e){
      status(e.message);
      const line=draft.lines.get(e.productId);
      if(line)common.rowError(line.error,e.message);
      return;
    }
    finally{release();saving=false;window.VendingMachines.setBusy('purchase',false);}
    document.dispatchEvent(new Event('purchases-changed'));
    if(method==='POST'){
      for(const item of data.items){
        const line=draft.lines.get(item.product_id);
        line.q.value=line.price.value='';
      }
      draft.retry=null;collect();
    }else if(method==='PUT'||Number(form.dataset.entry)===id)reset();
    if(method==='DELETE'){records=records.filter(r=>r.id!==id);render();}
    if(method==='PUT')field('list').click();
    status(method==='DELETE'?'仕入履歴を削除しました。':'仕入を保存しました。');
  }
  form.onsubmit=e=>{
    e.preventDefault();
    const id=form.dataset.entry;
    if(id)return commit('PUT',id,{purchased_on:day.value,product_id:Number(product.value),
      pack_size:size.valueAsNumber,price:price.valueAsNumber});
    if(!body.rows.length){status('商品一覧を確認してください。');return;}
    const {items,invalid}=collect();
    if(invalid){status('入力内容を確認してください。');invalid.focus();return;}
    if(!items.length){status('数量と単価を入力してください。');return;}
    const data={purchased_on:day.value,items},signature=JSON.stringify(data);
    if(draft.retry?.signature!==signature){
      const key=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
      draft.retry={signature,key};
    }
    commit('POST','batch',{...data,request_id:draft.retry.key});
  };
  field('clear').onclick=()=>{
    if(!form.dataset.entry){
      for(const line of draft.lines.values())line.q.value=line.price.value='';
      draft.day=common.localValue().slice(0,10);draft.retry=null;
      buildRows();
    }
    reset();status('');
  };
  form.oninput=()=>{
    status('');
    if(form.dataset.entry)preview();
    else{draft.day=day.value;collect();}
  };
  product.onchange=()=>selected(true);
  for(const id of ['search','from','to'])field(id).oninput=render;
  panel.addEventListener('tab-open',load);
  field('entry').addEventListener('tab-open',()=>{
    if(form.dataset.entry){reset();status('');}
  });
  field('history').addEventListener('tab-open',load);
  document.addEventListener('vending-machine-selected',()=>{
    if(panel.dataset.kind===type())return;
    panel.dataset.kind=type();
    if(!drafts.has(type()))drafts.set(type(),{day:common.localValue().slice(0,10),lines:new Map()});
    draft=drafts.get(type());body.replaceChildren();
    field('size-label').textContent='総数量（'+unit()+'）';
    for(const id of ['search','from','to'])field(id).value='';
    products=[];records=[];product.replaceChildren();field('rows').replaceChildren();
    reset();load();
  });
})();
