(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const names = {overall:"売上推移",category:"区分別",product:"商品別",ranking:"ランキング",profit:"利益分析"};
  const defaults = () => ({granularity:"week",temperature:"all",category:"",target:"all",product:"",mode:"combined",
    limit:"10",rankingOrder:"desc",representation:"graph",search:"",detailsOpen:false});
  const state = {machine:null,contexts:new Map(),contextGeneration:0,optionsAbort:null,carryProduct:null,options:null,dashboardReady:false,pending:null,report:null,menu:"overall",menus:Object.fromEntries(Object.keys(names).map(k=>[k,defaults()])),
    common:{period:"3m",metric:"quantity",start:"",end:""},comparison:{selected:[],search:"",started:false},detailData:null,cache:new Map(),generation:0,abort:null,detailGeneration:0,detailAbort:null,chartWidth:null};
  const tobaccoMachine=()=>state.machine?.machine_type==='tobacco';
  function filterBusy(busy){$('analysis-filters').querySelectorAll('input,select,button').forEach(e=>e.disabled=busy);if(!busy)controls();}
  function selectMachine(machine){if(!machine||machine.id===state.machine?.id)return;
    const previous=state.machine,prior=settings();if(previous)state.contexts.set(previous.id,structuredClone(state.menus));
    state.carryProduct=productTarget()?prior.product:null;
    const saved=state.contexts.get(machine.id);state.menus=saved?structuredClone(saved):Object.fromEntries(Object.keys(names).map(k=>[k,{...defaults(),granularity:state.menus[k].granularity,representation:state.menus[k].representation,limit:state.menus[k].limit,rankingOrder:state.menus[k].rankingOrder}]));
    if(saved)state.carryProduct=null;
    if(state.menu==='overall'&&prior.target==='comparison')state.menus.overall.target='comparison';
    state.comparison.selected=[];state.comparison.search='';$('analysis-comparison-picker').open=false;
    state.machine=machine;state.contextGeneration++;state.generation++;if(state.abort)state.abort.abort();if(state.optionsAbort)state.optionsAbort.abort();
    state.pending=null;state.dashboardReady=false;state.options=null;state.report=null;state.cache.clear();
    if(tobaccoMachine())Object.values(state.menus).forEach(s=>{s.temperature='all';s.mode='combined';});
    $('analysis-machine-heading').textContent=machine.name+'｜月別・週別売上';
    $('analysis-product').replaceChildren(new Option('商品を選択してください',''));$('analysis-category').replaceChildren(new Option('すべて',''));
    markUpdating();controls();filterBusy(true);if(!$('panel-analysis').hidden)ensureLoaded();
  }
  const settings = () => state.menus[state.menu];
  const node = (tag,text,className) => { const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(className)e.className=className;return e; };
  function number(text) {
    const raw=String(text),sign=raw.startsWith("-")?"-":"",parts=raw.replace(/^-/,"").split(".");
    return sign+BigInt(parts[0]).toLocaleString("ja-JP")+(parts[1]?"."+parts[1]:"");
  }
  const money = v => number(v)+"円";
  function quantityRatio(row) {
    if(row.quantity_exact)return [BigInt(row.quantity_exact.numerator),BigInt(row.quantity_exact.denominator)];
    const raw=String(row.quantity),negative=raw.startsWith("-"),parts=raw.replace(/^-/,"").split(".");
    return [BigInt(parts[0]+(parts[1]||""))*(negative?-1n:1n),10n**BigInt((parts[1]||"").length)];
  }
  function roundedQuantity(row,divisor=1n) {
    let [n,d]=quantityRatio(row);d*=divisor;
    const negative=n<0n;if(negative)n=-n;
    const whole=n/d+(n%d*2n>=d?1n:0n);
    return negative?-whole:whole;
  }
  const bottles = row => {
    const [n,d]=quantityRatio(row);
    if(n%d!==0n)throw new Error("分析の販売本数が整数ではありません。集計結果を確認してください。");
    return number((n/d).toString());
  };
  const bottleText = row => row.quantities?(row.quantity_unit==='box'?number(row.quantities.box)+'箱':number(row.quantities.bottle)+'本・'+number(row.quantities.box)+'箱'):bottles(row)+(row.quantity_unit==='box'?'箱':'本');
  const quantityLabel = () => tobaccoMachine()?'販売箱数':state.report?.summary.selected.quantity_unit==='mixed'?'販売数量':'販売本数';
  const quantityCell = row => row.quantities?bottleText(row):bottles(row);
  const metric = () => state.common.metric;
  const unit = () => metric()==="amount"?"円":tobaccoMachine()?"箱":state.report?.summary.selected.quantity_unit==='mixed'?"本・箱":"本";
  const value = r => r[metric()];
  const kind = () => state.report && state.report.basis==="estimate"?"推計":"実績";
  const shown = r => metric()==="amount"?money(r.amount):bottleText(r);
  const salesText = r => kind()+"売上："+money(r.amount)+"\n"+kind()+quantityLabel()+"："+bottleText(r);
  const rate = v => v===null||v===undefined?"算出不可":number(v)+"%";
  async function request(url,options) {
    const response=await fetch(url,options);
    const body=await response.json();
    if(!response.ok)throw new Error(typeof body.detail==="string"?body.detail:"入力条件を確認してください。");
    return body;
  }
  function option(select,id,label) {const e=node("option",label);e.value=String(id);select.appendChild(e);}
  function svg(tag,attrs,text) {
    const e=document.createElementNS("http://www.w3.org/2000/svg",tag);
    Object.entries(attrs||{}).forEach(([k,v])=>e.setAttribute(k,String(v)));
    if(text!==undefined)e.textContent=text;return e;
  }
  function color(label) {
    if(label==="飲料（本）")return "#116070";if(label==="たばこ（箱）")return "#8b5e34";
    if(label==="HOT")return "#e76f00";if(label==="ICE")return "#2563eb";if(["未設定","温度未設定"].includes(label))return "#667685";
    const palette=["#116070","#72588e","#4169a1","#a77712","#48723b","#a34b78"];
    let hash=0;for(const c of label)hash=(hash*31+c.charCodeAt(0))>>>0;return palette[hash%palette.length];
  }
  const dateText = v => new Intl.DateTimeFormat("ja-JP",{timeZone:"Asia/Tokyo",dateStyle:"medium",timeStyle:"short"}).format(new Date(v));
  function confirmationPeriod(source) {
    const parts = value => Object.fromEntries(new Intl.DateTimeFormat("en-US",{
      timeZone:"Asia/Tokyo",year:"numeric",month:"numeric",day:"numeric"
    }).formatToParts(new Date(value)).map(part=>[part.type,part.value]));
    const start=parts(source.previous_checked_at),end=parts(source.checked_at),years=start.year!==end.year;
    const label = date => (years?date.year+"/":"")+date.month+"/"+date.day;
    return label(start)+"～"+label(end)+"の売上";
  }
  let tooltipTarget=null,tooltipKeyboard=false,tooltipTouchTarget=null;
  function hideChartTooltip() {
    $("analysis-tooltip").hidden=true;tooltipTarget=null;tooltipKeyboard=false;tooltipTouchTarget=null;
  }
  function showChartTooltip(target,text,event,allowTouch=false) {
    if(event?.pointerType==="touch"&&!allowTouch)return;
    const tip=$("analysis-tooltip"),box=target.getBoundingClientRect(),margin=8,offset=14;
    if(target.comparisonTooltip) {
      if(tooltipTarget!==target||tip.hidden) {
        const {period,members}=target.comparisonTooltip;
        tip.replaceChildren(node('div',period,'analysis-comparison-tip-period'));
        members.forEach(member=>{
          const row=node('div',undefined,'analysis-comparison-tip-row'),dot=node('span','●'),label=node('span',member.label),amount=node('span',shown(member.row));
          dot.style.color=member.stroke;dot.setAttribute('aria-hidden','true');
          row.dataset.productId=member.productId;row.append(dot,label,amount);tip.append(row);
        });
      }
    } else if(tooltipTarget!==target||tip.textContent!==text)tip.textContent=text;
    tooltipTarget=target;tooltipKeyboard=!event;tip.hidden=false;
    const width=document.documentElement.clientWidth,height=window.innerHeight;
    const x=event?event.clientX:box.left+box.width/2,y=event?event.clientY:box.top+box.height/2;
    const bounds=tip.getBoundingClientRect();
    const left=x+offset+bounds.width>width-margin?x-offset-bounds.width:x+offset;
    const top=y+offset+bounds.height>height-margin?y-offset-bounds.height:y+offset;
    tip.style.left=Math.max(margin,Math.min(left,width-bounds.width-margin))+"px";
    tip.style.top=Math.max(margin,Math.min(top,height-bounds.height-margin))+"px";
  }
  function scrollChartTooltip(event) {
    if(comparisonTarget()&&event?.target===$('analysis-tooltip'))return;
    if(tooltipKeyboard&&tooltipTarget?.isConnected&&document.activeElement===tooltipTarget) {
      const box=tooltipTarget.getBoundingClientRect(),chart=$("analysis-chart").getBoundingClientRect();
      if(box.bottom>0&&box.top<innerHeight&&box.right>Math.max(0,chart.left)&&box.left<Math.min(document.documentElement.clientWidth,chart.right)) {
        showChartTooltip(tooltipTarget,$("analysis-tooltip").textContent);return;
      }
    }
    hideChartTooltip();
  }
  const today = () => new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Tokyo"}).format(new Date());
  function periodDates() {
    const c=state.common,now=today();
    if(c.period==="custom")return [c.start,c.end];
    if(c.period==="all")return [state.options.min_date||now,state.options.max_date||now];
    const months={"3m":3,"6m":6,"1y":12}[c.period],parts=now.split("-").map(Number);
    const start=new Date(Date.UTC(parts[0],parts[1]-months,1)).toISOString().slice(0,10);
    return [start,now];
  }
  const productTarget = () => state.menu==="product" || (state.menu==="overall" && settings().target==="product");
  const comparisonTarget = () => state.menu==='overall'&&settings().target==='comparison';
  const comparisonColor = id => 'hsl('+((Number(id)*137.508)%360).toFixed(3)+',65%,38%)';
  const comparisonCandidates = () => state.options?.comparison_products||[];
  const comparisonIds = () => comparisonCandidates().map(p=>p.id).filter(id=>state.comparison.selected?.includes(id));
  function comparisonChoices() {
    const candidates=comparisonCandidates(),c=state.comparison,valid=new Set(candidates.map(p=>p.id));
    if(state.options)c.selected=c.selected.filter(id=>valid.has(id));
    $('analysis-comparison-toggle').textContent='商品を選ぶ（'+(c.selected?.length||0)+'／'+candidates.length+'）';
    $('analysis-comparison-search').value=c.search;
    const list=$('analysis-comparison-list'),focus=list.contains(document.activeElement)?document.activeElement.dataset.comparisonProduct:null,scroll=list.scrollTop;list.replaceChildren();
    candidates.filter(p=>(p.name+' '+p.capacity).toLocaleLowerCase('ja').includes(c.search.trim().toLocaleLowerCase('ja'))).forEach(p=>{
      const label=node('label'),check=node('input'),swatch=node('span','●'),text=node('span',p.name+(p.capacity?' / '+p.capacity:''));
      check.type='checkbox';check.dataset.comparisonProduct=p.id;check.checked=Boolean(c.selected?.includes(p.id));
      swatch.style.color=comparisonColor(p.id);swatch.setAttribute('aria-hidden','true');label.append(check,swatch,text);list.append(label);
    });
    if(!list.children.length)list.append(node('p',state.options?'該当する商品がありません。':'商品を取得中です。'));
    list.scrollTop=scroll;
    if(focus){const target=[...list.querySelectorAll('[data-comparison-product]')].find(e=>e.dataset.comparisonProduct===focus);if(target)target.focus({preventScroll:true});}
  }
  const productFilter = () => state.menu==="overall" && settings().target!=="product" ? "" : settings().product;
  const categoryFilter = () => state.menu==="overall" && settings().target!=="category" ? "" : settings().category;
  const effectiveMode = () => !comparisonTarget()&&!tobaccoMachine()&&settings().temperature==="all"?settings().mode:"combined";
  function query() {
    const s=settings(),c=state.common,[start,end]=periodDates();
    if(!start||!end||start>end)throw new Error("開始日は終了日以前の日付を指定してください。");
    if(!["week","month","year"].includes(s.granularity)) {
      s.granularity="week";$("analysis-granularity").value="week";
    }
    if(!state.machine)throw new Error("上段の自販機を選択してください。");
    const q=new URLSearchParams({machine_id:String(state.machine.id),start,end,granularity:s.granularity,
      metric:c.metric,temperature:tobaccoMachine()?"all":s.temperature,product_mode:effectiveMode(),ranking_order:s.rankingOrder});
    const category=categoryFilter();if(category!=="")q.set("category",JSON.parse(category));
    const product=productFilter();
    if(product)q.set("product_id",product);
    if(comparisonTarget()) {q.delete('product_mode');q.delete('ranking_order');comparisonIds().forEach(id=>q.append('product_ids',String(id)));}
    return q;
  }
  function categoryChoices() {
    const select=$("analysis-category");select.replaceChildren();
    option(select,"",state.menu==="overall"&&settings().target==="category"?"区分を選択してください":"すべて");
    state.options.categories.forEach(category=>option(select,JSON.stringify(category),category||"未分類"));
    select.value=settings().category;
    if(select.value!==settings().category){settings().category="";select.value="";}
  }
  function productChoices() {
    if(!state.options)return;
    const s=settings(),search=s.search.trim().toLocaleLowerCase("ja");
    const select=$("analysis-product");select.replaceChildren();
    option(select,"",productTarget()?"商品を選択してください":"全商品");
    const rows=state.options.products.map(p=>({id:String(p.id),label:p.name+" / "+p.capacity+" [ID:"+p.id+"]"}));
    rows.filter(r=>!search||!productTarget()||r.id===s.product||r.label.toLocaleLowerCase("ja").includes(search)).forEach(r=>option(select,r.id,r.label));
    select.value=s.product;
    if(select.value!==s.product){s.product="";select.value="";}
  }
  function controls() {
    const s=settings(),isProduct=productTarget();
    $('profit-toggle').textContent=state.menu==='profit'?'売上分析':'利益分析';
    if(state.machine)$('analysis-machine-heading').textContent=state.machine.name+'｜'+(state.menu==='profit'?'利益分析':'月別・週別売上');
    $("analysis-view").value=state.menu;$("analysis-trend-back").hidden=state.menu==="overall";
    $("analysis-filters").querySelectorAll("[data-menus]").forEach(e=>{e.hidden=!e.dataset.menus.split(" ").includes(state.menu);});
    const host=isProduct?$("analysis-product-host"):$("analysis-details").querySelector(".analysis-filter-grid");
    host.appendChild($("analysis-product-field"));
    $("analysis-product-host").hidden=!isProduct;
    $("analysis-product-field").hidden=state.menu==="overall"&&!isProduct;
    $("analysis-search-field").hidden=!isProduct;
    $("analysis-category-field").hidden=state.menu==="overall"&&s.target!=="category";
    $("analysis-search").value=s.search;
    const pairs={"granularity":"granularity","temperature":"temperature","target":"target","product-mode":"mode","limit":"limit","ranking-order":"rankingOrder"};
    Object.entries(pairs).forEach(([id,key])=>{$("analysis-"+id).value=s[key];});
    $("analysis-temperature").closest("label").hidden=tobaccoMachine();$("analysis-temperature").disabled=tobaccoMachine();
    $("analysis-product-mode").closest("label").hidden=tobaccoMachine()||s.temperature!=="all";
    $("analysis-product-mode").disabled=tobaccoMachine()||s.temperature!=="all";
    if(comparisonTarget()||state.menu==="profit"){$('analysis-product-mode').closest('label').hidden=true;$('analysis-product-mode').disabled=true;}
    $('analysis-comparison-picker').hidden=!comparisonTarget();comparisonChoices();
    $("analysis-metric").querySelector('[value="quantity"]').textContent=quantityLabel();
    $("analysis-details").open=s.detailsOpen;
    $("analysis-metric").value=state.common.metric;$("analysis-period").value=state.common.period;
    const columns=3+(state.menu==="overall"?1:0)+(!$("analysis-category-field").hidden?1:0)+(isProduct?2:0)+(state.menu==="ranking"?2:0);
    $("analysis-filters").style.setProperty("--analysis-columns",String(columns));
    productChoices();if(state.options)categoryChoices();
    const custom=state.common.period==="custom";$("analysis-custom-dates").hidden=!custom;
    for(const id of ["start","end"]){$("analysis-"+id).disabled=!custom;$("analysis-"+id).value=state.common[id];}
  }
  function updateNotice(text) {
    $("analysis-data-notice").textContent=text;$("analysis-data-notice").hidden=!text;
  }
  function clearDetail() {
    hideChartTooltip();
    state.detailGeneration++;if(state.detailAbort)state.detailAbort.abort();
    $("analysis-drilldown").hidden=true;$("analysis-main-view").hidden=false;
    $("analysis-detail-table").replaceChildren();$("analysis-detail-error").hidden=true;resetDetailContent();
    $("analysis-representation").hidden=false;
  }
  function markUpdating() {
    state.report=null;
    $('profit-products').hidden=true;
    clearDetail();$("analysis-error").hidden=true;$("analysis-empty").hidden=true;
    $("analysis-summary").replaceChildren();$("analysis-product-temperatures").hidden=true;$("analysis-results").hidden=true;$("analysis-basis").textContent="";$("analysis-result-title").textContent="集計中です。";
    $("analysis-loading").hidden=false;$("analysis-results").setAttribute("aria-busy","true");
    $("analysis-warnings").hidden=true;
  }
  async function loadReport(force=false) {
    if(!state.options)return;
    if(state.abort)state.abort.abort();const generation=++state.generation;
    const abort=new AbortController();state.abort=abort;markUpdating();
    try {
      if(force) {
        const options=await request("/api/analysis/options?machine_id="+state.machine.id,{signal:abort.signal});
        if(generation!==state.generation)return;
        state.cache.clear();state.options=options;
        categoryChoices();
        updateNotice(options.data_notice);
        productChoices();
        comparisonChoices();
      }
      if(productTarget()&&!settings().product) {
        state.report=null;$("analysis-result-title").textContent="商品を選択してください。";$("analysis-empty").textContent="商品を選択してください。商品名・容量・温度・IDで絞り込めます。";$("analysis-empty").hidden=false;return;
      }
      if(state.menu==="overall"&&settings().target==="category"&&settings().category==="") {
        state.report=null;$("analysis-result-title").textContent="区分を選択してください。";$("analysis-empty").textContent="売上推移を確認する区分を選択してください。";$("analysis-empty").hidden=false;return;
      }
      const comparing=comparisonTarget(),parameters=query().toString(),endpoint=state.menu==='profit'?'profit':comparing?'comparison':'statistics',key=endpoint+':'+parameters;
      if(comparing&&!comparisonIds().length){renderEmptyComparison(parameters);return;}
      if(force)state.cache.delete(key);
      let report=state.cache.get(key);
      if(!report) {
        report=await request('/api/analysis/'+endpoint+'?'+parameters,{signal:abort.signal});
        if(generation!==state.generation)return;
        if(endpoint!=="profit")state.cache.set(key,report);
        if(state.cache.size>30)state.cache.delete(state.cache.keys().next().value);
      }
      if(generation!==state.generation)return;
      if(report.machine_id!==state.machine.id)throw new Error("分析の対象自販機が一致しません。再読み込みしてください。");
      state.report=report;$("analysis-results").dataset.query=parameters;render();
    } catch(e) {
      if(e.name==="AbortError"||generation!==state.generation)return;
      state.report=null;$("analysis-result-title").textContent="集計できませんでした。";$("analysis-error").textContent=e.message;$("analysis-error").hidden=false;
    } finally {
      if(generation===state.generation){$("analysis-loading").hidden=true;$("analysis-results").setAttribute("aria-busy","false");}
    }
  }
  function caption(title) {return state.machine.name+" / "+title+" / "+state.report.start+"～"+state.report.end+" / "+kind()+" / "+unit();}
  function kpis() {
    const r=state.report,s=settings(),root=$("analysis-summary");root.replaceChildren();
    const selected=r.summary.selected;
    const average=r.monthly_average;
    const averages=average?.has_data?[money(average.amount),bottleText({...average,quantity_unit:selected.quantity_unit})]:["—","—"];
    const cards=[["対象期間の"+kind()+"売上",r.has_data?money(selected.amount):"—"],["対象期間の"+kind()+quantityLabel(),r.has_data?bottleText(selected):"—"]];
    summaryCards(cards,averages);
  }
  function summaryCards(cards,averages){
    const root=$('analysis-summary');root.replaceChildren();
    cards.forEach(([title,text],index)=>{
      const card=node("div",undefined,"analysis-summary-card"),dl=node("dl");
      dl.append(node("dt",title),node("dd",text));
      card.append(dl);root.appendChild(card);
      if(!averages)return;
      const monthly=node("small","月平均 "+averages[index],"analysis-monthly-average");
      monthly.dataset.metric=index===0?"amount":"quantity";
      card.append(monthly);
    });
  }
  function selectRow(row) {
    if(state.menu==="category")openDetail({type:"category",row});
    else if(state.menu==="ranking")openProduct(row);
    else if(["overall","product"].includes(state.menu))openDetail({type:"period",row});

  }
  function buttonFor(row,label) {const b=node("button",label,"analysis-item-link");b.type="button";b.dataset.label=row.label;b.dataset.key=String(row.id??row.label);b.addEventListener("click",()=>selectRow(row));return b;}
  function recorded(row) {
    if(row.record_state!==undefined)return row.record_state==="recorded";
    if(row.id!==undefined)return true;
    return state.report.confirmations.some(c=>c.days>0 &&
      new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Tokyo"}).format(new Date(c.checked_at))>=row.start &&
      new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Tokyo"}).format(new Date(c.previous_checked_at))<row.end);
  }
  const unavailable = row => row.record_state==="not_offered"?"販売対象外（保存記録上）":tobaccoMachine()?"販売記録なし":"記録なし";
  const trendSeries = () => comparisonTarget()?state.report.comparison_series||[]:["overall","product"].includes(state.menu)&&state.report.unit_series?.length?state.report.unit_series:productTarget()?state.report.timeline_series||[]:[];
  function lineChart(root,rows) {
    const comparing=comparisonTarget();
    const width=Math.max(300,Math.floor(root.clientWidth)-2,rows.length*72+78),height=240,left=62,bottom=178;
    const chart=svg("svg",{width,height,role:"group","aria-label":caption("折れ線・売上推移")});
    // Receive real coordinate input across the canvas; selection is bounded below.
    chart.appendChild(svg("rect",{width,height,fill:"transparent","pointer-events":"all","aria-hidden":"true"}));
    const temperatures=trendSeries();
    const series=temperatures.length?temperatures:[{label:"合計",points:rows}];
    const allPoints=series.flatMap(s=>s.points).filter(r=>value(r)!==null);
    const maximum=Math.max(0,...allPoints.map(r=>Number(value(r)))),scale=maximum||1;
    const step=(width-left-50)/Math.max(1,rows.length-1);
    const xFor=i=>rows.length===1?(left+width-50)/2:left+i*step;
    const quantityPeak=metric()==="quantity"?allPoints.reduce((a,b)=>{
      const [an,ad]=quantityRatio(a),[bn,bd]=quantityRatio(b);return an*bd>=bn*ad?a:b;
    },{quantity:"0"}):null;
    for(const fraction of (maximum?[0,.5,1]:[0])) {
      const y=bottom-fraction*130;
      chart.appendChild(svg("line",{x1:left,x2:width-18,y1:y,y2:y,stroke:"#d6dee5"}));
      chart.appendChild(svg("text",{x:left-8,y:y+4,"text-anchor":"end","font-size":12},
        quantityPeak?new Intl.NumberFormat("ja-JP",{notation:"compact",maximumFractionDigits:0}).format(
          roundedQuantity(fraction===0?{quantity:"0"}:quantityPeak,fraction===.5?2n:1n)):
          new Intl.NumberFormat("ja-JP",{notation:"compact",maximumFractionDigits:1}).format(maximum*fraction)));
    }
    chart.appendChild(svg("text",{x:5,y:20,"font-size":12},unit()));
    if(temperatures.length&&!comparing) {
      const legend=node("div",undefined,"analysis-temperature-chips");legend.setAttribute("role","list");legend.setAttribute("aria-label","温度別の凡例");
      temperatures.forEach(s=>{const item=node("span","● "+s.label);item.style.color=color(s.label);item.dataset.temperature=s.temperature||"unset";item.setAttribute("role","listitem");legend.appendChild(item);});root.appendChild(legend);
    }
    const locations=new Map();
    series.forEach(s=>{
      const stroke=comparing?comparisonColor(s.product_id):temperatures.length?color(s.label):"#116070";
      let segment=[];
      function finishSegment(){if(segment.length)chart.appendChild(svg("polyline",{points:segment.map(p=>p.x+","+p.y).join(" "),fill:"none",stroke,"stroke-width":2.5,"class":"analysis-line","aria-hidden":"true","data-temperature":s.temperature||"unset",...(comparing?{'data-product-id':s.product_id}:{})}));segment=[];}
      const points=s.points.map((r,i)=>({row:r,x:xFor(i),y:bottom-Number(value(r))/scale*130}));
      points.forEach(p=>{if(recorded(p.row))segment.push(p);else finishSegment();});finishSegment();
      points.forEach(({row:r,x,y},index)=>{
        const hasRecord=recorded(r);if(temperatures.length&&!hasRecord)return;
        // Only equal saved display values in the same period share a marker.
        const key=index+":"+String(value(r));
        if(!locations.has(key))locations.set(key,{key,x,y,members:[]});
        locations.get(key).members.push({row:r,hasRecord,stroke,label:s.label,temperature:s.temperature,productId:s.product_id});
      });
    });
    const clusters=[...locations.values()];
    clusters.forEach(cluster=>{
      cluster.members.sort((a,b)=>a.label.localeCompare(b.label,"ja"));
      const {x,y}=cluster;
      const first=cluster.members[0].row;
      const period=state.report.granularity==="month"?first.label.replace(/^(\d{4})-0?(\d+)$/,"$1年$2月"):first.label.replaceAll("-","/");
      cluster.tooltip=period+"\n"+cluster.members.map(m=>(temperatures.length?m.label+"\n":"")+
        (m.hasRecord?salesText(m.row):unavailable(m.row))).join("\n\n")+
        (first.partial?"\n部分期間："+first.start+"～"+first.end:"");
      cluster.members.forEach((member,index)=>{
        const {row:r,hasRecord,stroke}=member;
        const partial=Boolean(r.partial),temperatureText=temperatures.length?member.label+" / ":"";
        const description=r.label+" / "+temperatureText+
          (hasRecord?salesText(r).replaceAll("\n"," / ")+(BigInt(r.amount)===0n?" / 売上確認記録あり・売上0円":" / 売上確認記録あり"):unavailable(r))+
          (partial?" / 部分期間："+r.start+"～"+r.end:"");
        const group=svg("g",{role:"button",tabindex:0,"aria-label":cluster.members.length>1?cluster.tooltip.replaceAll("\n"," / ")+"。詳細を表示":description+"。詳細を表示","data-value":value(r),"data-label":r.label,"data-key":(temperatures.length?member.label+":":"")+(r.id??r.label),"data-record-state":hasRecord?"recorded":r.record_state||"none","data-partial":String(partial)});
        if(comparing){group.dataset.productId=member.productId;group.setAttribute('tabindex',index===0?'0':'-1');group.setAttribute('aria-label',period+' / '+cluster.members.map(m=>m.label+' / '+shown(m.row)).join(' / '));}
        if(temperatures.length)group.dataset.temperature=member.temperature||"unset";
        group.appendChild(svg("circle",{cx:x,cy:y,r:12,fill:"transparent","class":"analysis-chart-hit","pointer-events":"none"}));
        if(cluster.members.length===1) {
          group.appendChild(svg("circle",{cx:x,cy:y,r:4.5,fill:hasRecord?stroke:"white",stroke,"stroke-width":2,"data-value":value(r),"class":"analysis-point","pointer-events":"none"}));
        } else {
          // Colored sectors expose every coincident record without moving its center.
          const n=cluster.members.length,radius=6,start=-Math.PI/2+index*2*Math.PI/n,end=start+2*Math.PI/n;
          const x1=x+radius*Math.cos(start),y1=y+radius*Math.sin(start),x2=x+radius*Math.cos(end),y2=y+radius*Math.sin(end);
          group.appendChild(svg("path",{d:`M ${x} ${y} L ${x1} ${y1} A ${radius} ${radius} 0 ${2*Math.PI/n>Math.PI?1:0} 1 ${x2} ${y2} Z`,fill:stroke,stroke:"white","stroke-width":.8,"data-value":value(r),"class":"analysis-point","pointer-events":"none"}));
        }
        group.addEventListener("focus",()=>showChartTooltip(group,cluster.tooltip));
        group.addEventListener("blur",hideChartTooltip);
        group.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();if(comparing)showChartTooltip(group,cluster.tooltip);else selectRow(r);}});
        chart.appendChild(group);
        member.group=group;
      });
      cluster.target=cluster.members[0].group;
      if(comparing)cluster.members.forEach(member=>{member.group.comparisonTooltip={period,members:cluster.members};});
    });
    function nearest(event) {
      const matrix=chart.getScreenCTM(),clip=root.getBoundingClientRect();
      if(!matrix)return null;
      let chosen=null,distance=12*12;
      clusters.forEach(cluster=>{
        const x=matrix.a*cluster.x+matrix.c*cluster.y+matrix.e,y=matrix.b*cluster.x+matrix.d*cluster.y+matrix.f;
        if(x<Math.max(0,clip.left)||x>Math.min(innerWidth,clip.right)||y<Math.max(0,clip.top)||y>Math.min(innerHeight,clip.bottom))return;
        const d=(event.clientX-x)**2+(event.clientY-y)**2;
        if(d<=distance&&(d<distance||!chosen||cluster.key<chosen.key)){chosen=cluster;distance=d;}
      });
      return chosen;
    }
    let lastPointerType="mouse";
    chart.addEventListener("pointerdown",e=>{lastPointerType=e.pointerType||"mouse";});
    chart.addEventListener("pointermove",e=>{
      lastPointerType=e.pointerType||"mouse";if(lastPointerType==="touch")return;
      tooltipTouchTarget=null;
      const cluster=nearest(e);
      chart.style.cursor=cluster?"pointer":"";
      if(cluster)showChartTooltip(cluster.target,cluster.tooltip,e);else hideChartTooltip();
    });
    chart.addEventListener("pointerleave",e=>{chart.style.cursor="";if(comparing&&$('analysis-tooltip').contains(e.relatedTarget))return;if(e.pointerType!=="touch")hideChartTooltip();});
    chart.addEventListener("click",e=>{
      const keyboard=e.detail===0?clusters.find(c=>c.members.some(m=>m.group.contains(e.target))):null;
      const cluster=keyboard||nearest(e);if(!cluster){hideChartTooltip();return;}
      if(comparing){showChartTooltip(cluster.target,cluster.tooltip,e,true);return;}
      const touch=(e.pointerType||lastPointerType)==="touch"||e.sourceCapabilities?.firesTouchEvents;
      if(touch&&cluster.members.length>1&&tooltipTouchTarget!==cluster.target) {
        showChartTooltip(cluster.target,cluster.tooltip+"\nもう一度タップすると期間の明細を表示します。",e,true);
        tooltipTouchTarget=cluster.target;return;
      }
      hideChartTooltip();selectRow(cluster.members[0].row);
    });
    chart.appendChild(svg("text",{x:width-18,y:20,"text-anchor":"end","font-size":11},temperatures.length?"● 販売対象の記録あり（"+(state.report.summary.selected.quantity_unit==='box'?'0箱':state.report.summary.selected.quantity_unit==='mixed'?'0本・0箱':'0本')+"を含む）":"● 確認記録あり　○ 記録なし・販売対象外"));
    const every=Math.max(1,Math.ceil(rows.length/Math.max(1,Math.floor((width-left)/120))));
    rows.forEach((r,i)=>{
      const x=xFor(i);
      if(i%every===0||i===rows.length-1) {
        const labels=r.label.split("～");
        chart.appendChild(svg("text",{x,y:200,"text-anchor":"middle","font-size":12},labels[0]));
        if(labels[1])chart.appendChild(svg("text",{x,y:216,"text-anchor":"middle","font-size":12},"～"+labels[1].slice(5)));
      }
    });
    chart.appendChild(svg("text",{x:width-18,y:236,"text-anchor":"end","font-size":12},
      state.report.granularity==="week"?"対象週（日～土・日本時間）":state.report.granularity==="month"?"年月（日本時間）":"対象期間（日本時間）"));
    root.appendChild(chart);
  }


  function bars(root,rows,getValue=value,format=shown) {
    const values=rows.map(r=>Number(getValue(r)));
    const min=Math.min(0,...values),range=Math.max(0,...values)-min;
    const zero=range?-min/range*100:0;
    rows.forEach((r,i)=>{
      const row=node("div",undefined,"analysis-bar-row");row.dataset.value=getValue(r)??'';row.dataset.label=r.label;
      const label=(r.rank?r.rank+"位　":"")+r.label;
      const button=state.menu==='profit'?node('span',label):buttonFor(r,label);
      row.append(button,node("strong",format(r)));
      const chart=svg("svg",{viewBox:"0 0 100 14",preserveAspectRatio:"none",height:14,role:"img","aria-label":r.label+" "+format(r)});
      chart.appendChild(svg("rect",{width:100,height:14,fill:"#eef3f5"}));
      const width=range?values[i]/range*100:0;
      chart.appendChild(svg("rect",{x:zero+Math.min(0,width),width:Math.abs(width),height:14,fill:width<0?'#b44036':color(r.label)}));row.appendChild(chart);root.appendChild(row);
    });
  }
  function composition(root,rows,partitioned=false) {
    if(!partitioned&&metric()==='quantity'&&state.report.summary.selected.quantity_unit==='mixed'){
      for(const [key,label] of [['bottle','飲料（本）の構成比'],['box','たばこ（箱）の構成比']]){const subset=rows.filter(r=>(r.quantity_unit||'bottle')===key);if(subset.length){root.append(node('h4',label));composition(root,subset,true);}}return;
    }
    const bar=node("div",undefined,"analysis-composition");bar.setAttribute("role","img");bar.setAttribute("aria-label",caption("区分構成比"));
    if(rows.some(r=>Number(value(r))>0))root.appendChild(bar);else root.appendChild(node("p","売上確認の記録はあります。合計が0のため構成比は算出できません。"));
    const legend=node("div",undefined,"analysis-legend");
    rows.forEach(r=>{
      const part=node("span");part.style.flexGrow=String(Number(value(r)));part.style.backgroundColor=color(r.label);part.dataset.value=value(r);
      part.title=r.label+" "+shown(r)+" / "+rate(r.share_percentage);bar.appendChild(part);
      const button=buttonFor(r,part.title);button.style.borderLeft="5px solid "+color(r.label);legend.appendChild(button);
    });root.appendChild(legend);
  }
  function numericTable(root,title,rows,columns) {
    root.replaceChildren();root.appendChild(node("caption",title));
    const head=node("thead"),header=node("tr"),body=node("tbody");
    columns.forEach(c=>{const th=node("th",c[0]);th.scope="col";header.appendChild(th);});head.appendChild(header);
    rows.forEach(r=>{const tr=node("tr");tr.dataset.label=r.label||String(r.id);
      if(r.temperature!==undefined)tr.dataset.temperature=r.temperature||"unset";
      if(r.record_state!==undefined)tr.dataset.recordState=r.record_state;
      columns.forEach(c=>{const result=c[1](r),td=node("td");if(result instanceof Node)td.appendChild(result);else td.textContent=result;
        if(c[2]){td.dataset.field=c[2];if(r[c[2]]!==null)td.dataset.value=r[c[2]];}tr.appendChild(td);});body.appendChild(tr);
    });root.append(head,body);
  }
  function currentRows() {
    const r=state.report,s=settings();
    if(state.menu==='profit'){
      const mode=$('profit-mode').value;
      if(!mode.endsWith('_rank'))return r.timeline;
      return r.products.filter(p=>p[mode]).sort((a,b)=>a[mode]-b[mode]).map(p=>({...p,rank:p[mode]}));
    }
    if(state.menu==="category")return r.detail_categories;
    if(state.menu==="ranking")return s.limit==="all"?r.ranking:r.ranking.slice(0,Number(s.limit));
    return r.timeline;
  }
  function drawChart() {
    hideChartTooltip();
    const root=$("analysis-chart"),active=document.activeElement;
    const key=root.contains(active)?active.closest("[data-key]")?.dataset.key:null;
    const rows=currentRows();root.replaceChildren();
    if(state.menu==='profit'){
      const key=$('profit-mode').value.split('_')[0];
      bars(root,rows,r=>r.recorded===false?null:r[key],r=>r.recorded===false?'―':key==='rate'?profitRate(r):money(r.gross));
    }
    else if(["overall","product"].includes(state.menu))lineChart(root,rows);
    else if(state.menu==="category")composition(root,rows);else bars(root,rows);
    state.chartWidth=root.clientWidth;
    if(key) {
      const target=[...root.querySelectorAll('button[data-key],g[role="button"][data-key]')].find(e=>e.dataset.key===key);
      if(target)target.focus({preventScroll:true});
    }
    hideChartTooltip();
  }
  const profitRate=r=>r.rate===null?'―':r.rate.toFixed(1)+'%';
  function renderProfit(r){
    const s=r.summary.selected,mode=$('profit-mode'),title=mode.selectedOptions[0].textContent;
    summaryCards([['原価登録済み商品の売上金額',money(s.amount)],['推計原価',money(s.cost)],
      ['推計粗利益',money(s.gross)],['推計粗利率',profitRate(s)]]);
    $('analysis-results').hidden=false;
    $('analysis-chart-title').setAttribute('aria-label',title);
    $('analysis-result-title').textContent=title;
    $('analysis-basis').textContent=r.start+'～'+r.end+'｜税込・推計｜仕入単価がない商品・月を除外（対象外売上 '+money(r.excluded)+'）';
    $('analysis-chart-note').textContent='各月の仕入単価は登録単価の単純平均です。未登録月は直近の過去月から引き継ぎます。';
    const graph=settings().representation==='graph';
    document.querySelectorAll('#analysis-representation button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.representation===settings().representation)));
    $('analysis-chart').hidden=!graph;$('analysis-table-wrap').hidden=graph;
    const rows=currentRows(),ranking=mode.value.endsWith('_rank');
    if(graph)drawChart();
    const columns=[[quantityLabel(),p=>number(p.quantity)+(tobaccoMachine()?'箱':'本')],['売上金額',p=>money(p.amount)],
      ['平均仕入単価',p=>p.average===null?'―':number(p.average)+'円'],['推計原価',p=>money(p.cost)],
      ['推計粗利益',p=>money(p.gross)],['推計粗利率',profitRate]];
    if(!graph)numericTable($('analysis-table'),title,rows,[[ranking?'順位・商品':'年月',p=>ranking?p.rank+'位 '+p.label:p.label],
      ...columns.map(([label,format])=>[label,p=>p.recorded===false?'―':format(p)])]);
    $('profit-products').hidden=false;
    numericTable($('profit-table'),'商品別の利益（対象期間）',r.products,[
      ['画像',p=>p.image?window.VendingPlacementImage({name:p.label,imagePath:p.image}):'―'],
      ['商品名・容量',p=>p.label],...columns]);
    const total=$('profit-table').createTFoot().insertRow(),label=node('th','合計');
    label.scope='row';label.colSpan=2;total.append(label);
    for(const [,format] of columns)total.insertCell().textContent=format(s);
    $('analysis-empty').hidden=!!r.products.length&&rows.length>0;
    $('analysis-empty').textContent='集計対象の記録がありません。';
  }
  function render() {
    const r=state.report;if(!r)return;
    $('analysis-tooltip').classList.toggle('is-comparison',comparisonTarget());
    if(state.menu==='profit'){renderProfit(r);return;}
    if(comparisonTarget()){renderComparison();return;}
    $('analysis-table').classList.remove('analysis-comparison-table');
    $("analysis-metric").querySelector('[value="quantity"]').textContent=quantityLabel();
    clearDetail();kpis();const s=settings();
    const chips=$("analysis-product-temperatures");chips.replaceChildren();chips.hidden=tobaccoMachine()||state.menu!=="product"||!r.has_data;
    if(!chips.hidden)r.temperatures.forEach(t=>{const chip=node("span",t.label+"："+money(t.amount)+" / "+bottleText(t,r.basis==="estimate"));chip.style.color=color(t.label);chips.appendChild(chip);});
    const unitName={month:"月別",week:"週別",year:"年別"}[r.granularity];
    const product=productFilter(),category=categoryFilter();
    const productLabel=product?$("analysis-product").selectedOptions[0]?.textContent:"全商品";
    const categoryLabel=category!==""?(JSON.parse(category)||"未分類"):"全区分";
    const target=state.menu==="overall"?(s.target==="all"?"全商品":s.target==="category"?categoryLabel:productLabel):
      [productLabel,category!==""?categoryLabel:""].filter(Boolean).join(" / ");
    $("analysis-result-title").textContent=(state.menu==="overall"?unitName+(metric()==="amount"?"売上推移":quantityLabel()+"推移"):names[state.menu])+"｜"+target;
    $("analysis-basis").textContent=r.start+"～"+r.end+"｜"+kind()+"・"+unit()+"｜日本時間"+(tobaccoMachine()?"":"｜温度："+(s.temperature==="all"?"すべて（未設定を含む）":s.temperature));
    const warnings=$("analysis-warnings");warnings.replaceChildren();
    r.warnings.forEach(w=>warnings.appendChild(node("li","確認#"+w.confirmation_id+"："+w.message+" 実績 "+money(w.amount)+" / "+bottleText(w))));
    if(r.legacy_item_count)warnings.appendChild(node("li","分析拡張前の明細は保存済み分類・商品IDで集計します。後からの設定を過去へ遡及しません。"));
    warnings.hidden=!warnings.children.length;
    $("analysis-empty").hidden=r.has_data;$("analysis-results").hidden=!r.has_data;
    if(!r.has_data) {$("analysis-empty").textContent=r.warnings.length?"日付按分できる記録がありません。売上履歴で保存済み実績を確認してください。":"販売記録なし。期間や条件を確認してください。";return;}
    const title={overall:"売上・"+quantityLabel()+"の推移",category:"区分別の構成比",
      product:"選択商品の売上推移",ranking:"商品別ランキング"}[state.menu];
    $("analysis-chart-title").setAttribute("aria-label",title+"（"+unit()+"・"+kind()+"）");
    $("analysis-chart-note").textContent=state.report.summary.selected.quantity_unit==="box"?"販売箱数を表示します。販売対象の記録がある0箱も表示し、記録なしの期間は線で結びません。週・月別の数量と金額は日付按分の推計です。":["overall","product"].includes(state.menu)&&state.report.unit_series?.length?"飲料は本、たばこは箱の別系列で表示します。金額は円で合算します。":state.menu==="category"&&state.report.summary.selected.quantity_unit==="mixed"?"数量の構成比は飲料（本）とたばこ（箱）を分け、それぞれの単位で算出します。金額は円で合算します。":trendSeries().length?"温度別に表示します。販売対象と確認できる期間は0本も点で表示します。販売対象外・記録なしは線で結ばず、数値表で区別できます。温度未設定はHOT・ICEへ振り分けません。":state.menu==="category"?"区分を選択すると商品内訳へ進みます。":
      state.menu==="ranking"?"商品を選択すると商品別分析へ進みます。":
      state.menu==="product"?"選択商品のみを表示。期間を選択すると商品・温度別の内訳を確認できます。":
      "期間を選択すると内訳と元確認を確認できます。塗りつぶしは確認記録あり、白抜きは記録なしです。記録なしの期間は線で結びません。";
    document.querySelectorAll("#analysis-representation button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.representation===s.representation)));
    $("analysis-chart").hidden=s.representation!=="graph";$("analysis-table-wrap").hidden=s.representation!=="table";
    const series=trendSeries(),rows=series.length?currentRows().flatMap((_,i)=>series.map(s=>s.points[i])):currentRows();
    if(s.representation==="graph")drawChart();else $("analysis-chart").replaceChildren();
    const columns=[["項目",r=>buttonFor(r,r.label)],[kind()+"売上（円）",r=>recorded(r)?money(r.amount):"—","amount"],
      [kind()+quantityLabel()+"（"+(metric()==="quantity"?unit():state.report.summary.selected.quantity_unit==='box'?'箱':state.report.summary.selected.quantity_unit==='mixed'?'本・箱':'本')+"）",r=>recorded(r)?quantityCell(r):"—","quantity"]];
    if(series.length)columns.splice(1,0,[state.report.unit_series?.length?"数量の単位":"温度",r=>r.quantity_unit==='box'?"たばこ（箱）":r.quantity_unit==='bottle'?"飲料（本）":r.temperature||"温度未設定"]);
    if(["overall","product"].includes(state.menu))columns.push(["対象日・部分期間",r=>r.start?(r.start+"～"+r.end+(r.partial?"（部分期間）":"")):"保存済み確認回"],["確認記録",r=>recorded(r)?(BigInt(r.amount)===0n?"記録あり・売上0円":"記録あり"):unavailable(r)]);
    if(state.menu==="ranking")columns.unshift(["順位",r=>String(r.rank)]);
    if(state.menu==="category")columns.push(["構成比",r=>rate(r.share_percentage)]);
    numericTable($("analysis-table"),caption(title+"の数値表"),rows,columns);
  }
  function renderEmptyComparison(parameters) {
    state.report=null;clearDetail();
    $('analysis-result-title').textContent='商品比較';$('analysis-basis').textContent='';$('analysis-chart-note').textContent='';
    $('analysis-chart-title').setAttribute('aria-label','商品比較：商品を選択してください');
    $('analysis-empty').hidden=true;$('analysis-results').hidden=false;
    if(parameters!==undefined)$('analysis-results').dataset.query=parameters;
    const message=node('p','商品を選択してください','analysis-empty analysis-comparison-empty');message.setAttribute('role','status');
    $('analysis-chart').replaceChildren(message);$('analysis-chart').hidden=false;
    $('analysis-table').replaceChildren();$('analysis-table-wrap').hidden=true;$('analysis-tooltip').replaceChildren();
    document.querySelectorAll('#analysis-representation button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.representation===settings().representation)));
  }
  function renderComparison() {
    const r=state.report,s=settings(),series=r.comparison_series;
    clearDetail();kpis();$('analysis-product-temperatures').hidden=true;
    $('analysis-result-title').textContent='商品比較｜'+series.length+'商品';
    $('analysis-basis').textContent=r.start+'～'+r.end+'｜推計・'+unit()+'｜日本時間'+(tobaccoMachine()?'':'｜温度：'+(s.temperature==='all'?'すべて（未設定を含む）':s.temperature));
    $('analysis-chart-note').textContent='商品ごとの推移を表示します。週・月へカーソルを合わせると選択商品の値を確認できます。確認済みの0は表示し、販売対象外・記録なしは線を結びません。';
    const warnings=$('analysis-warnings');warnings.replaceChildren();r.warnings.forEach(w=>warnings.append(node('li',w.product_label+'：'+w.message+' '+money(w.amount)+' / '+bottleText(w))));warnings.hidden=!warnings.children.length;
    $('analysis-empty').hidden=r.has_data;$('analysis-empty').textContent='販売記録なし。期間や条件を確認してください。';$('analysis-results').hidden=false;
    $('analysis-chart-title').setAttribute('aria-label',caption('商品比較'));
    document.querySelectorAll('#analysis-representation button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.representation===s.representation)));
    $('analysis-chart').hidden=s.representation!=='graph';$('analysis-table-wrap').hidden=s.representation!=='table';
    if(s.representation==='graph')drawChart();else $('analysis-chart').replaceChildren();
    const table=$('analysis-table');table.replaceChildren();table.classList.add('analysis-comparison-table');table.append(node('caption',caption('商品比較の数値表')));
    const head=node('thead'),hr=node('tr'),body=node('tbody');const first=node('th','期間');first.scope='col';hr.append(first);
    series.forEach(item=>{const th=node('th',item.label+'（'+unit()+'）');th.scope='col';th.dataset.productId=item.product_id;th.style.borderTop='3px solid '+comparisonColor(item.product_id);hr.append(th);});head.append(hr);
    r.timeline.forEach((period,i)=>{const tr=node('tr'),th=node('th',period.label);th.scope='row';tr.dataset.period=period.label;tr.append(th);
      series.forEach(item=>{const point=item.points[i],td=node('td',recorded(point)?number(value(point)):'—');td.dataset.productId=item.product_id;td.dataset.recordState=point.record_state;if(recorded(point))td.dataset.value=value(point);tr.append(td);});body.append(tr);
    });table.append(head,body);
  }
  function openProduct(row) {
    const key=JSON.parse(row.id),s=state.menus.product;
    s.product=String(key[1]);
    s.mode=settings().mode;s.temperature=settings().temperature;s.category=settings().category;s.granularity=settings().granularity;
    if(s.mode==="separate"&&["HOT","ICE"].includes(key.at(-1)))s.temperature=key.at(-1);
    s.search="";s.representation="graph";
    if(state.menu==="product"){controls();loadReport();}else selectMenu("product");$("analysis-product").focus();
  }
  function resetDetailContent() {
    state.detailData=null;
    for(const id of ["analysis-detail-summary","analysis-zero-control","analysis-detail-empty","analysis-sources"])$(id).hidden=true;
    $("analysis-detail-summary").replaceChildren();$("analysis-source-list").replaceChildren();
    $("analysis-sources").open=false;$("analysis-show-zero").checked=false;
  }
  const exactZero = row => BigInt(row.amount)===0n && BigInt(row.quantity_exact.numerator)===0n;
  function renderDetailSummary() {
    const d=state.detailData,selected=d.summary.selected,status=d.detail.record_state;
    const text={sales:"売上確認記録あり",zero:"売上確認記録あり・売上0円",none:"該当する売上確認記録がありません",unallocated:"売上確認記録あり・日付按分対象外"}[status];
    const root=$("analysis-detail-summary"),basis="推計";
    root.dataset.recordState=status;root.hidden=false;
    root.replaceChildren(node("span",text),node("strong",basis+"売上："+(["none","unallocated"].includes(status)?"—":money(selected.amount))),
      node("span",basis+quantityLabel()+"："+(["none","unallocated"].includes(status)?"—":bottleText(selected,basis==="推計"))));
  }
  function renderDetailRows() {
    const d=state.detailData;if(!d)return;
    const all=d.products,zero=exactZero;
    const count=all.filter(zero).length,rows=$("analysis-show-zero").checked?all:all.filter(r=>!zero(r));
    const zeroQuantity=d.summary.selected.quantity_unit==='box'?'0箱':d.summary.selected.quantity_unit==='mixed'?'0本・0箱':'0本';
    $("analysis-zero-control").hidden=count===0;$("analysis-zero-label").textContent="0円・"+zeroQuantity+"の明細も表示（"+count+"件）";
    const empty=$("analysis-detail-empty");empty.hidden=rows.length>0;
    empty.textContent=!d.has_data?(d.detail.record_state==="unallocated"?"日付按分の対象外です。元の売上確認で実績を確認できます。":"該当する売上確認記録がありません。"):count?"0円・"+zeroQuantity+"の明細を省略しています。チェックすると確認できます。":"この売上確認に商品明細はありません。";
    numericTable($("analysis-detail-table"),tobaccoMachine()?"銘柄別の内訳":"商品・温度別の内訳",rows,[
      ["商品",r=>{const b=node("button",r.label,"analysis-item-link");b.type="button";b.addEventListener("click",()=>openProduct(r));return b;}],
      ["売上（円）",r=>money(r.amount),"amount"],[quantityLabel(),r=>quantityCell(r),"quantity"]]);
  }
  function renderSources() {
    const d=state.detailData,root=$("analysis-source-list");root.replaceChildren();
    $("analysis-sources").hidden=d.detail.sources.length===0;
    $("analysis-sources-heading").textContent="明細（"+d.detail.sources.length+"件）";
    d.detail.sources.forEach(source=>{
      const period=confirmationPeriod(source);
      const article=node("article",undefined,"analysis-source"),h=node("h5",period);
      article.dataset.confirmationId=source.id;
      article.append(h,node("p",dateText(source.previous_checked_at)+"～"+dateText(source.checked_at)),
        node("p","元データの販売期間計："+money(source.original.amount)+"・"+bottleText(source.original)),
        node("p","この期間・条件への"+(d.basis==="estimate"?"推計":"実績")+"："+(source.allocated?money(source.allocated.amount)+"・"+bottleText(source.allocated,d.basis==="estimate"):"日付按分の対象外")));
      const detail=node("details"),summary=node("summary","按分元の明細（"+source.items.length+"件・対象外を含む）"),wrap=node("div",undefined,"table-wrap"),table=node("table",undefined,"product-table");
      numericTable(table,period+"：保存済み明細と対象期間への割当",source.items,[
        ["商品",r=>r.product_name+" / "+r.capacity+(tobaccoMachine()?"":" / "+(r.temperature||"未設定"))],["保存単価（円）",r=>money(r.unit_price)],
        ["元実績（円）",r=>money(r.original.amount)],["元の販売数量",r=>bottleText(r.original)],
        ["期間内（円）",r=>r.allocated?money(r.allocated.amount):r.in_scope?"按分対象外":"対象外"],["期間内の販売数量",r=>r.allocated?bottleText(r.allocated):r.in_scope?"按分対象外":"対象外"]]);
      wrap.appendChild(table);detail.append(summary,wrap);article.appendChild(detail);root.appendChild(article);
    });
  }
  async function openDetail(selection) {
    hideChartTooltip();
    const generation=++state.detailGeneration;if(state.detailAbort)state.detailAbort.abort();
    const abort=new AbortController();state.detailAbort=abort;
    $("analysis-main-view").hidden=true;$("analysis-representation").hidden=true;$("analysis-drilldown").hidden=false;
    $("analysis-detail-error").hidden=true;$("analysis-detail-table").replaceChildren();$("analysis-detail-loading").hidden=false;
    $("analysis-detail-title").textContent=selection.row.label+"の詳細";
    $("analysis-detail-note").textContent="";resetDetailContent();
    try {
        const q=query(),row=selection.row;
        if(selection.type==="period"){q.set("start",row.start);q.set("end",row.end);}
        if(selection.type==="category")q.set("category",row.id);
        q.set("include_sources","true");
        const data=await request("/api/analysis/statistics?"+q,{signal:abort.signal});
        if(generation!==state.detailGeneration)return;
        if(data.machine_id!==state.machine.id)throw new Error("明細の対象自販機が一致しません。");
        $("analysis-detail-note").textContent=data.start+"～"+data.end+" / "+(data.basis==="estimate"?"推計":"実績")+"。商品を選択すると商品別分析へ進みます。";
        state.detailData=data;renderDetailSummary();renderDetailRows();renderSources();
    } catch(e) {
      if(e.name==="AbortError"||generation!==state.detailGeneration)return;
      $("analysis-detail-error").textContent=e.message;$("analysis-detail-error").hidden=false;
    } finally {if(generation===state.detailGeneration)$("analysis-detail-loading").hidden=true;}
  }
  function selectMenu(menu) {
    if(!Object.hasOwn(names,menu))menu="overall";
    if(state.menu===menu){controls();return;}settings().detailsOpen=$("analysis-details").open;state.menu=menu;controls();loadReport();
  }
  async function ensureLoaded() {
    if(!state.machine){selectMachine(window.VendingMachines.selectedMachine);if(!state.machine)return;}
    if(state.dashboardReady){if(!state.report&&!state.pending)await loadReport(state.menu!=="profit");return;}
    if(state.pending)return state.pending;
    const epoch=state.contextGeneration,mid=state.machine.id,controller=new AbortController();state.optionsAbort=controller;filterBusy(true);
    const job=(async()=>{try{
      const o=await request('/api/analysis/options?machine_id='+mid,{signal:controller.signal});if(epoch!==state.contextGeneration||mid!==state.machine.id)return;
      if(o.machine_id!==mid)throw new Error('分析候補の対象自販機が一致しません。');
      state.options=o;state.dashboardReady=true;state.machine=o.machine;
      const carry=state.carryProduct;state.carryProduct=null;
      if(carry&&o.products.some(p=>String(p.id)===carry))settings().product=carry;
      productChoices();categoryChoices();
      if(productTarget()&&!settings().product){state.menu='overall';settings().target='all';}
      if(state.menu==='overall'&&settings().target==='category'&&!settings().category)settings().target='all';
      const now=today();if(!state.common.start)state.common.start=o.min_date||now.slice(0,7)+'-01';if(!state.common.end)state.common.end=o.max_date||now;
      updateNotice(o.data_notice);controls();filterBusy(false);await loadReport();
    }catch(e){if(e.name!=='AbortError'&&epoch===state.contextGeneration){$('analysis-error').textContent=e.message;$('analysis-error').hidden=false;}}
    finally{if(epoch===state.contextGeneration){state.pending=null;filterBusy(false);if(!state.dashboardReady){$('analysis-loading').hidden=true;$('analysis-results').setAttribute('aria-busy','false');}}}})();
    state.pending=job;return job;
  }
  function wireDashboard() {
    const panel=$("panel-analysis");
    document.addEventListener("vending-machine-selected",event=>selectMachine(event.detail));
    document.addEventListener('sales-confirmations-changed',()=>{
      state.generation++;if(state.abort)state.abort.abort();state.cache.clear();state.report=null;clearDetail();
      if(!panel.hidden&&state.dashboardReady)loadReport(true);
    });
    new MutationObserver(()=>{if(panel.hidden)hideChartTooltip();else ensureLoaded();}).observe(panel,{attributes:true,attributeFilter:["hidden"]});
    document.addEventListener("keydown",e=>{if(e.key==="Escape")hideChartTooltip();});
    document.addEventListener("pointerdown",e=>{if(!$("analysis-chart").contains(e.target)&&!$("analysis-tooltip").contains(e.target))hideChartTooltip();});
    $('analysis-tooltip').addEventListener('pointerleave',e=>{if(comparisonTarget()&&!$('analysis-chart').contains(e.relatedTarget))hideChartTooltip();});
    $('analysis-comparison-search').addEventListener('input',e=>{state.comparison.search=e.target.value;comparisonChoices();});
    $('analysis-comparison-list').addEventListener('change',e=>{const check=e.target.closest('[data-comparison-product]');if(!check)return;const id=Number(check.dataset.comparisonProduct),selected=new Set(state.comparison.selected);if(check.checked)selected.add(id);else selected.delete(id);state.comparison.selected=[...selected];comparisonChoices();loadReport();});
    for(const [id,all] of [['analysis-comparison-all',true],['analysis-comparison-none',false]])$(id).addEventListener('click',()=>{state.comparison.selected=all?comparisonCandidates().map(p=>p.id):[];comparisonChoices();loadReport();});
    document.addEventListener("scroll",scrollChartTooltip,true);
    window.addEventListener("resize",hideChartTooltip);
    $('profit-toggle').onclick=()=>selectMenu(state.menu==='profit'?'overall':'profit');
    $('profit-mode').onchange=render;
    document.addEventListener('purchases-changed',()=>{
      if(state.menu!=='profit')return;
      state.generation++;state.abort?.abort();state.report=null;
      if(!panel.hidden)loadReport();
    });
    $("analysis-view").addEventListener("change",e=>selectMenu(e.target.value));
    $("analysis-trend-back").addEventListener("click",()=>selectMenu("overall"));
    $("analysis-filters").addEventListener("submit",e=>{e.preventDefault();if(!state.dashboardReady)ensureLoaded();else loadReport(true);});
    $("analysis-filters").addEventListener("change",e=>{
      const id=e.target.id,s=settings();s.detailsOpen=$("analysis-details").open;
      const common={"analysis-period":"period","analysis-metric":"metric","analysis-start":"start","analysis-end":"end"};
      const keys={"analysis-granularity":"granularity","analysis-temperature":"temperature","analysis-category":"category","analysis-target":"target",
        "analysis-product":"product","analysis-product-mode":"mode",
        "analysis-limit":"limit","analysis-ranking-order":"rankingOrder"};
      if(common[id])state.common[common[id]]=e.target.value;
      else if(keys[id])s[keys[id]]=e.target.value;else return;
      if(id==='analysis-target'&&comparisonTarget()&&!state.comparison.started){state.comparison.started=true;s.granularity='week';state.common.metric='quantity';s.representation='graph';}
      if(id==="analysis-period"&&state.common.period==="custom")s.detailsOpen=true;
      if(id==="analysis-product-mode")productChoices();
      if(["analysis-period","analysis-target","analysis-temperature"].includes(id))controls();
      if(id==="analysis-limit"){if(state.report)render();}
      else loadReport();
    });
    $("analysis-search").addEventListener("input",e=>{settings().search=e.target.value;productChoices();});
    $("analysis-details").addEventListener("toggle",()=>{settings().detailsOpen=$("analysis-details").open;});
    $("analysis-representation").addEventListener("click",e=>{
      const b=e.target.closest("[data-representation]");if(!b)return;settings().representation=b.dataset.representation;if(state.report)render();
      else if(comparisonTarget()&&state.options&&!comparisonIds().length)renderEmptyComparison();
    });
    $("analysis-show-zero").addEventListener("change",renderDetailRows);
    $("analysis-detail-back").addEventListener("click",()=>{clearDetail();$("analysis-chart-title").focus();});
    let resizeTimer;new ResizeObserver(entries=>{
      const width=Math.round(entries[0].contentRect.width);
      if(width<=0||width===state.chartWidth)return;
      clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{
        if(panel.hidden||!state.report||$("analysis-results").hidden||!$("analysis-drilldown").hidden||settings().representation!=="graph")return;
        if($("analysis-chart").clientWidth===state.chartWidth)return;
        drawChart();
      },80);
    }).observe($("analysis-chart"));
    controls();if(!panel.hidden)ensureLoaded();
  }

  function initialize() { wireDashboard(); }
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",initialize,{once:true});else initialize();
}());
