(function () {
  "use strict";

  // Render hidden editors/catalogues freely, but do not assign an image URL
  // until its screen is actually open. The eager hidden beverage master started
  // 37 requests even when the user selected the tobacco screen.
  window.VendingListImage = function (image, url) {
    const match = /^\/media\/product-images\/([a-f0-9]{32}\.(?:png|jpg|webp))$/.exec(url || '');
    image.dataset.listImage = match ? '/media/product-images/previews/v1/' + match[1] + '.webp' : url;
    image.decoding = 'async';
    return image;
  };
  let imageFrame = 0;
  function activateImages() {
    imageFrame = 0;
    document.querySelectorAll('img[data-list-image]').forEach(image => {
      if (image.closest('[hidden]') || !image.getClientRects().length) return;
      image.src = image.dataset.listImage;
      delete image.dataset.listImage;
    });
  }
  const imageObserver = new MutationObserver(() => {
    if (!imageFrame) imageFrame = requestAnimationFrame(activateImages);
  });
  imageObserver.observe(document.documentElement, {subtree:true,childList:true,attributes:true,attributeFilter:['hidden','class','style','data-list-image']});

  // CL editors and front views share the URL, fallback and image sizing class.
  window.VendingPlacementImage = function ({name, imagePath}) {
    const fallback=()=>{const e=document.createElement('span');e.className='overview-product-name';e.textContent=name||'空き';return e;};
    if(!name||!imagePath)return fallback();
    const img=document.createElement('img');img.className='overview-image';window.VendingListImage(img,imagePath);img.alt=name;
    img.addEventListener('error',()=>img.replaceWith(fallback()));return img;
  };

  // Saved front views share image fallbacks, prices and card markup.
  window.VendingPlacementCard = function ({name, imagePath, price, temperature, showTemperature=false}) {
    const make=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;};
    const card=make('div',undefined,'overview-card');card.setAttribute('role','listitem');
    card.append(window.VendingPlacementImage({name,imagePath}));
    const facts=make('div',undefined,'overview-facts'+(showTemperature?'':' overview-facts--price'));
    if(showTemperature)facts.append(make('span',temperature||'—',temperature?'temperature-'+temperature.toLowerCase():''));
    facts.append(make('span',price===null||price===undefined?'—':window.VendingCommon.money(price),'overview-price'));
    card.append(facts);return card;
  };

  // Keep important notifications without reserving space for routine status text.
  window.showVendingNotification = function (source, message, type) {
    let notice = document.querySelector(`.status-message[data-notice-source="${source}"]`);
    if (!notice) {
      notice = document.createElement("p");
      notice.className = "status-message";
      notice.dataset.noticeSource = source;
      document.getElementById("main-tabs").after(notice);
    }
    notice.dataset.type = type;
    notice.setAttribute("role", type === "error" ? "alert" : "status");
    notice.setAttribute("aria-live", type === "error" ? "assertive" : "polite");
    notice.setAttribute("aria-atomic", "true");
    notice.textContent = message;
  };

  // Both machine types use this editor. Adapters provide only fields, API
  // endpoints and the machine-specific effects of a committed product change.
  window.VendingProductEditor = function (config) {
    const lookup = value => typeof value === 'string' ? document.getElementById(value) : value;
    const fields = Object.fromEntries(Object.entries(config.elements).map(([key,value]) => [key,lookup(value)]));
    if (fields.form._vendingProductEditor) return fields.form._vendingProductEditor;
    const common = window.VendingCommon;
    if (!common) throw new Error('商品編集の共通処理を読み込めませんでした。');
    const node = (tag,text,cls) => {const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
    const kind = config.kind;
    const api = config.api;
    const columns = config.columns || (kind === 'tobacco' ?
      ['display_order','id','name_image','sale_price','is_active','actions'] :
      ['display_order','name','category','capacity','image','sale_price','is_active','actions']);
    const state = {products:[],catalogSignature:null,editingId:null,imagePath:null,previewUrl:null,previewSequence:0,
      editVersion:0,uiVersion:0,loadVersion:0,operation:null,operationSequence:0,externalLocks:new Set(),
      controlLocks:new Map(),imageLocks:new Map()};
    const source = config.source || (kind === 'tobacco' ? 'tobacco' : 'app');
    const nameLabel = config.nameLabel || (kind === 'tobacco' ? '銘柄名' : '商品名');
    const currentContext = () => config.context ? config.context() :
      String(window.VendingMachines?.selectedId) + ':' + document.querySelector('#main-tabs [aria-selected="true"]')?.id;
    const visible = () => !fields.form.closest('[hidden]') && fields.form.getClientRects().length > 0;
    const uiScope=common.scope(currentContext,visible),loadScope=common.scope(()=>kind);
    const busy = () => Boolean(state.operation || state.externalLocks.size || config.isBlocked?.());
    const owns = ticket => state.operation === ticket;
    const sameEditor = ticket => state.editVersion === ticket.editorVersion && state.editingId === ticket.productId;
    const endpoint = (name,id) => typeof api[name] === 'function' ? api[name](id) : api[name];
    if (!fields.error) {
      fields.error = node('p');
      fields.error.id = kind === 'tobacco' ? 'tobacco-product-error' : 'product-error';
      fields.error.setAttribute('role','alert');
      fields.error.hidden = true;
      fields.form.append(fields.error);
    }
    fields.form.noValidate = true;
    function notify(message,type='success',ticket) {
      if (visible() && (!ticket || uiScope.current(ticket.ui))) {
        window.showVendingNotification(source,message,type);
      }
    }
    function clearError() {fields.error.textContent='';fields.error.hidden=true;}
    function showError(error,ticket) {
      if (ticket && (!owns(ticket) || !sameEditor(ticket))) return;
      const message = error?.message || String(error);
      fields.error.textContent=message;fields.error.hidden=false;
      notify(message,'error',ticket);
    }
    // Intrinsic image-button availability uses the same ownership-aware lock
    // as pending requests, so releasing one owner never enables another's work.
    fields.imageCancel.disabled=false;fields.imageReprocess.disabled=false;
    function imageLock(element,disabled) {
      if(disabled&&!state.imageLocks.has(element))state.imageLocks.set(element,common.lock([element]));
      else if(!disabled&&state.imageLocks.has(element)){state.imageLocks.get(element)();state.imageLocks.delete(element);}
    }
    function imageButtons() {
      const file=fields.imageFile.files[0];
      fields.imageCancel.hidden=!file;
      imageLock(fields.imageCancel,!file);
      fields.imageReprocess.hidden=!state.editingId||!state.imagePath||Boolean(file);
      imageLock(fields.imageReprocess,fields.imageReprocess.hidden);
      const actions=fields.imageCancel.closest('.product-image-actions')||fields.imageCancel.parentElement;
      if(actions)actions.hidden=fields.imageCancel.hidden&&fields.imageReprocess.hidden;
    }
    function paintBusy() {
      const locked=busy();
      fields.form.setAttribute('aria-busy',String(locked));
      const controls=[...fields.form.querySelectorAll('input,select,textarea,button'),
        ...fields.tableBody.querySelectorAll('button'),fields.reload].filter(Boolean);
      if(locked)for(const control of controls) {
        if(!state.controlLocks.has(control))state.controlLocks.set(control,common.lock([control]));
      } else {
        for(const release of state.controlLocks.values())release();
        state.controlLocks.clear();
      }
      imageButtons();
    }
    function begin() {
      if(busy())return null;
      state.loadVersion++;loadScope.invalidate();
      const ticket={sequence:++state.operationSequence,productId:state.editingId,
        editorVersion:state.editVersion,context:currentContext(),ui:uiScope.begin(state.editingId)};
      state.operation=ticket;
      window.VendingMachines?.setBusy('product-editor:'+kind,true);
      config.onBusy?.(true,ticket);
      paintBusy();clearError();
      return ticket;
    }
    function finish(ticket) {
      if(!owns(ticket))return;
      state.operation=null;
      config.onBusy?.(false,ticket);
      window.VendingMachines?.setBusy('product-editor:'+kind,false);
      paintBusy();
    }
    function releasePreview() {
      if(state.previewUrl)URL.revokeObjectURL(state.previewUrl);
      state.previewUrl=null;
    }
    function preview() {
      releasePreview();
      let file=fields.imageFile.files[0];
      if(file&&(!/\.(jpe?g|png|webp)$/i.test(file.name)||!file.size||file.size>5*1024*1024)) {
        fields.imageFile.value='';file=null;
        showError(new Error('JPG・JPEG・PNG・WebPの空でない5MB以下の画像を選択してください。'));
      }
      const url=file?(state.previewUrl=URL.createObjectURL(file)):state.imagePath;
      const sequence=++state.previewSequence;
      const image=fields.imagePreview.cloneNode(false);
      image.removeAttribute('src');
      fields.imagePreview.replaceWith(image);fields.imagePreview=image;
      fields.imagePreviewArea.hidden=!url;image.hidden=!url;
      fields.imagePreviewNote.textContent=file?file.name:(url?'登録済みの画像':'画像未設定');
      if(url) {
        image.addEventListener('error',()=>{
          if(sequence!==state.previewSequence)return;
          image.hidden=true;
          fields.imagePreviewNote.textContent='画像を読み込めません。別の画像を選択してください。';
        });
        image.src=url;
      }
      imageButtons();
    }
    function resetEditor(invalidate=true) {
      state.editingId=null;state.imagePath=null;state.editVersion++;state.uiVersion++;
      if(invalidate)uiScope.invalidate();
      fields.form.reset();if(fields.id)fields.id.value='';
      fields.form.dataset.editingId='';
      fields.order.value='0';
      fields.submit.textContent=config.createLabel||(kind==='tobacco'?'銘柄を登録':'登録する');
      clearError();preview();
    }
    function reset() {if(!busy())resetEditor();}
    function required(value,label,maxLength) {
      const text=String(value||'').trim();
      if(!text)throw new Error(label+'を入力してください。');
      if(text.length>maxLength)throw new Error(label+'は'+maxLength+'文字以内で入力してください。');
      return text;
    }
    function collect() {
      const pack=fields.form.elements.pack_size;
      const pack_size=common.integer(pack.value,{label:'入数',blank:true});
      if(pack.validity.badInput||pack_size===0)throw new Error('入数は正の整数で入力してください。');
      const payload={pack_size,name:required(fields.name.value,nameLabel,255),
        sale_price:common.integer(fields.price.value,{label:kind==='tobacco'?'箱単価':'販売価格',blank:false}),
        display_order:common.integer(fields.order.value,{label:'表示順',blank:false}),
        background_removal:fields.backgroundRemoval.value==='true'};
      if(fields.note)payload.note=common.note(fields.note.value,{maxLength:1000});
      if(fields.category) {
        if(!(config.categories||[]).includes(fields.category.value))throw new Error('分類を選択してください。');
        payload.category=fields.category.value;
      }
      if(fields.capacity)payload.capacity=required(fields.capacity.value,'容量',100);
      if(state.editingId===null)payload.is_active=true;
      return payload;
    }
    function edit(id) {
      if(busy())return;
      const product=state.products.find(p=>p.id===id);
      if(!product){showError(new Error('編集対象の商品が見つかりません。'));return;}
      state.editingId=product.id;state.imagePath=product.image_path;state.editVersion++;state.uiVersion++;
      uiScope.invalidate();
      fields.form.dataset.editingId=String(product.id);
      if(fields.id)fields.id.value=String(product.id);
      fields.name.value=product.name;
      if(fields.category)fields.category.value=product.category;
      if(fields.capacity)fields.capacity.value=product.capacity;
      fields.form.elements.pack_size.value=product.pack_size??'';
      fields.price.value=String(product.sale_price);fields.order.value=String(product.display_order);
      if(fields.note)fields.note.value=product.note||'';
      fields.backgroundRemoval.value=product.background_removal?'true':'false';
      fields.imageFile.value='';
      fields.submit.textContent=config.updateLabel||(kind==='tobacco'?'銘柄を更新':'更新する');
      clearError();preview();fields.name.focus();
    }
    function imageCell(product) {
      const holder=node('div');holder.className='product-list-image';
      if(!product.image_path){holder.append(node('span','画像なし'));return holder;}
      const image=node('img');image.alt=product.name;
      image.className='product-image'+(kind==='tobacco'?' tobacco-product-image':'');
      window.VendingListImage(image,product.image_path);
      image.addEventListener('error',()=>image.replaceWith(node('span','画像を読み込めません')));
      holder.append(image);return holder;
    }
    function action(label,handler,danger=false) {
      const button=node('button',label,'table-button'+(danger?' table-button--danger':''));
      button.type='button';button.addEventListener('click',handler);return button;
    }
    function render() {
      const wrap=fields.tableBody.closest('.table-wrap'),top=wrap?.scrollTop,left=wrap?.scrollLeft;
      fields.tableBody.replaceChildren();
      if(!state.products.length) {
        const row=node('tr'),cell=node('td','商品はまだ登録されていません。','empty-cell');
        cell.colSpan=columns.length;row.append(cell);fields.tableBody.append(row);
      }
      for(const product of state.products) {
        const row=node('tr');row.dataset.productId=String(product.id);row.classList.toggle('is-inactive',!product.is_active);
        for(const column of columns) {
          const cell=node('td');
          if(column==='image')cell.append(imageCell(product));
          else if(column==='name_image') {
            const label=node('div');label.className='tobacco-product-label';label.append(imageCell(product),node('span',product.name));cell.append(label);
          } else if(column==='sale_price') {cell.textContent=common.money(product.sale_price);cell.className='numeric-cell';}
          else if(column==='is_active')cell.textContent=product.is_active?'有効':'無効';
          else if(column==='actions') {
            cell.className='action-cell';
            const buttons=node('div');buttons.className='action-cell__buttons';
            buttons.append(action('編集',()=>edit(product.id)));
            if(product.is_active)buttons.append(action('無効化',()=>deactivate(product.id),true));
            buttons.append(action('削除',()=>remove(product.id),true));cell.append(buttons);
          } else cell.textContent=String(product[column]??'');
          row.append(cell);
        }
        fields.tableBody.append(row);
      }
      if(wrap){wrap.scrollTop=top;wrap.scrollLeft=left;}
      paintBusy();
    }
    function accept(products,reuseUnchanged=false) {
      state.products=products.filter(config.accept||(()=>true));
      state.products.sort((a,b)=>Number(a.display_order)-Number(b.display_order)||a.id-b.id);
      const signature=JSON.stringify(state.products);
      const rows=fields.tableBody.querySelectorAll('tr[data-product-id]').length;
      const rowsMatch=rows===state.products.length&&(rows>0||fields.tableBody.children.length>0);
      const imagesMatch=fields.tableBody.querySelectorAll('.product-list-image img').length===state.products.filter(product=>product.image_path).length;
      if(!reuseUnchanged||state.catalogSignature!==signature||!rowsMatch||!imagesMatch){
        render();state.catalogSignature=signature;
      }else paintBusy();
      config.onCatalog?.(state.products);
      return state.products;
    }
    function receive(products,token) {
      if(state.operation||(token!==undefined&&token!==state.loadVersion))return false;
      state.loadVersion++;loadScope.invalidate();accept(products,true);return true;
    }
    async function load(ticket) {
      if(state.operation&&!owns(ticket))return state.products;
      const sequence=++state.loadVersion,uiVersion=state.uiVersion,request=loadScope.begin();
      const releaseReload=common.lock([fields.reload]);
      try {
        const products=await common.request(api.list);
        if(!loadScope.current(request)||sequence!==state.loadVersion||(ticket&&!owns(ticket)))return state.products;
        return accept(products);
      } catch(error) {
        if(loadScope.current(request)&&sequence===state.loadVersion&&(!ticket||owns(ticket))) {
          if(ticket)throw error;
          if(uiVersion===state.uiVersion)showError(error);
        }
        return state.products;
      } finally {
        releaseReload();
        if(sequence===state.loadVersion)paintBusy();
      }
    }
    function committed(product,reason,id) {
      if(reason==='delete')accept(state.products.filter(p=>p.id!==id));
      else accept([...state.products.filter(p=>p.id!==product.id),product]);
    }
    function changed(reason,product) {
      const detail={kind,reason,product,products:state.products};
      document.dispatchEvent(new CustomEvent('products-changed',{detail}));
      if(window.VendingMachines?.selectedMachine?.machine_type===kind)common.salesChanged(window.VendingMachines.selectedId);
      config.onChanged?.(detail);
    }
    async function refreshCommitted(ticket,reason,product,message) {
      let refreshError=null;
      try{await load(ticket);}catch(error){refreshError=error;}
      if(!owns(ticket))return;
      try{changed(reason,product);}catch(error){refreshError=refreshError||error;}
      if(refreshError) {
        const text='保存は完了しましたが、商品一覧を再読み込みできませんでした。再読み込みで更新してください。 '+refreshError.message;
        fields.error.textContent=text;fields.error.hidden=false;notify(text,'error',ticket);
      } else notify(message,'success',ticket);
    }
    async function save(event) {
      event.preventDefault();if(busy())return;
      let payload;
      try{payload=collect();}catch(error){showError(error);return;}
      const ticket=begin();if(!ticket)return;
      const file=fields.imageFile.files[0],id=ticket.productId;
      let url=id===null?api.create:endpoint('update',id),body=payload;
      const method=id===null?'POST':api.updateMethod;
      if(file){body=new FormData();body.append('product',JSON.stringify(payload));body.append('image',file);url+='/with-image';}
      try {
        const product=await common.request(url,method,body);
        if(!owns(ticket))return;
        committed(product,'save',id);
        if(sameEditor(ticket))resetEditor(false);
        await refreshCommitted(ticket,'save',product,config.savedMessage||(id===null?'商品を登録しました。':'商品を更新しました。'));
      } catch(error){showError(error,ticket);}
      finally{finish(ticket);}
    }
    async function reprocess() {
      if(busy()||state.editingId===null||!state.imagePath||fields.imageFile.files.length)return;
      const ticket=begin();if(!ticket)return;
      try {
        const product=await common.request('/api/products/'+ticket.productId+'/reprocess-image','POST',
          {background_removal:fields.backgroundRemoval.value==='true'});
        if(!owns(ticket))return;
        committed(product,'reprocess',ticket.productId);
        if(sameEditor(ticket)){state.imagePath=product.image_path;preview();}
        await refreshCommitted(ticket,'reprocess',product,'商品画像を再加工しました。');
      } catch(error){showError(error,ticket);}
      finally{finish(ticket);}
    }
    async function deactivate(id) {
      if(busy())return;
      const product=state.products.find(p=>p.id===id);
      if(!product||!window.confirm('「'+product.name+'」を無効化します。過去データは残ります。'))return;
      const ticket=begin();if(!ticket)return;
      try {
        const result=await common.request(endpoint('deactivate',id),'PATCH');
        if(!owns(ticket))return;
        committed(result,'deactivate',id);
        await refreshCommitted(ticket,'deactivate',result,'商品を無効化しました。');
      } catch(error){showError(error,ticket);}
      finally{finish(ticket);}
    }
    async function remove(id) {
      if(busy())return;
      const product=state.products.find(p=>p.id===id);
      if(!product)return;
      const capacity=product.capacity||(kind==='tobacco'?'1箱':'');
      const unit=kind==='tobacco'?'box':'bottle';
      if(!window.confirm('商品を削除します。\nID: '+id+'\n商品名: '+product.name+'\n容量: '+capacity+
        '\n商品種別: '+(unit==='box'?'たばこ（箱）':'飲料（本）')+'\n参照中の商品は削除できません。'))return;
      const ticket=begin();if(!ticket)return;
      try {
        const confirmation={id,name:product.name,capacity,quantity_unit:unit};
        const result=await common.request(endpoint('delete',id),'DELETE',confirmation);
        if(!owns(ticket))return;
        committed(result,'delete',id);
        if(state.editingId===id&&sameEditor(ticket))resetEditor(false);
        await refreshCommitted(ticket,'delete',result,'商品を削除しました。画像ファイルは保管しています。');
      } catch(error){showError(error,ticket);}
      finally{finish(ticket);}
    }
    fields.form.addEventListener('submit',save);
    fields.form.addEventListener('input',()=>{if(!busy())state.uiVersion++;});
    fields.form.addEventListener('change',()=>{if(!busy())state.uiVersion++;});
    fields.reset.addEventListener('click',reset);
    fields.reload?.addEventListener('click',()=>{if(!busy()){clearError();load();}});
    fields.imageFile.addEventListener('change',()=>{if(!busy()){clearError();preview();}});
    fields.imageCancel.addEventListener('click',()=>{if(!busy()){fields.imageFile.value='';clearError();preview();}});
    fields.imageReprocess.addEventListener('click',reprocess);
    window.addEventListener('pagehide',releasePreview);
    const controller={load,receive,catalogToken:()=>state.loadVersion,edit,reset,isBusy:busy,
      setExternalBusy:(owner,value)=>{if(value)state.externalLocks.add(owner);else state.externalLocks.delete(owner);paintBusy();},
      get editingId(){return state.editingId;},get products(){return state.products;}};
    fields.form._vendingProductEditor=controller;
    resetEditor();paintBusy();
    return controller;
  };

  function initializeTabs() {
    document.querySelectorAll('[role="tablist"]:not([data-dynamic-tabs])').forEach((list) => {
      const tabs = Array.from(list.children).filter((child) => child.getAttribute("role") === "tab");
      function select(tab) {
        tabs.forEach((item) => {
          const selected = item === tab;
          const panel = document.getElementById(item.getAttribute("aria-controls"));
          if (!panel) throw new Error("タブに対応する画面が見つかりません。");
          item.setAttribute("aria-selected", String(selected));
          item.tabIndex = selected ? 0 : -1;
          panel.hidden = !selected;
          if(selected)panel.dispatchEvent(new Event('tab-open'));
        });
      }
      tabs.forEach((tab, index) => {
        tab.addEventListener("click", () => select(tab));
        tab.addEventListener("keydown", (event) => {
          if (event.altKey || event.ctrlKey || event.metaKey) return;
          let next;
          if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
          else if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
          else if (event.key === "Home") next = 0;
          else if (event.key === "End") next = tabs.length - 1;
          else if (event.key === "Enter" || event.key === " ") next = index;
          else return;
          event.preventDefault();
          select(tabs[next]);
          tabs[next].focus();
        });
      });
      select(tabs.find((tab) => tab.getAttribute("aria-selected") === "true") || tabs[0]);
    });
  }

  function initialize() {
    document.body.classList.add('js-enabled');
    initializeTabs();
    const editor=window.VendingProductEditor({
      kind:'beverage',source:'app',
      elements:{form:'product-form',id:'product-id',name:'product-name',category:'product-category',
        capacity:'product-capacity',price:'product-sale-price',order:'product-display-order',note:'product-note',
        submit:'product-submit',reset:'product-reset',reload:'product-reload',tableBody:'product-table-body',
        imageFile:'product-image-file',imagePreview:'product-image-preview',imagePreviewArea:'product-image-preview-area',
        imagePreviewNote:'product-image-preview-note',imageCancel:'product-image-cancel',imageReprocess:'product-image-reprocess',
        backgroundRemoval:'product-background-removal',error:'product-error'},
      categories:['ビール','発泡酒','チューハイ','ハイボール','日本酒','焼酎','ワイン','その他'],
      api:{list:'/api/products',create:'/api/products',update:id=>'/api/products/'+id,updateMethod:'PATCH',
        deactivate:id=>'/api/products/'+id+'/deactivate',delete:id=>'/api/products/'+id},
      accept:product=>product.quantity_unit!=='box'
    });
    window.VendingProductEditors={...(window.VendingProductEditors||{}),beverage:editor};
    editor.load();
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',initialize,{once:true});
  else initialize();
}());
