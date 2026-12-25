(() => {
  'use strict';
  const clock = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  const clamp = (x,min,max) => Math.max(min,Math.min(x,max));
  const minSpanSeconds = 5 * 60;

  function attach(root,getView,paint) {
    const make = tag => root.ownerDocument.createElement(tag);
    function slider(name,label) {
      const el = make('div');
      el.className = 'brush-' + name;
      el.tabIndex = 0;
      el.setAttribute('role','slider');
      el.setAttribute('aria-label',label);
      return el;
    }
    const chart = make('canvas'), start = slider('start','开始时间'), middle = slider('window','平移观测范围'), end = slider('end','结束时间');
    chart.setAttribute('aria-hidden','true');
    let samples = null, drag = null;
    const geometry = () => {
      const {left,width} = root.getBoundingClientRect();
      const grip = Math.min(24,width / 3);
      return {left,width,grip,track:width - grip*2};
    };
    function drawBars(v,track,grip) {
      const ratio = globalThis.devicePixelRatio || 1, width = Math.round(track*ratio), height = 24;
      if(chart.width!==width || chart.height!==Math.round(height*ratio)) {
        chart.width = width;
        chart.height = Math.round(height*ratio);
      }
      chart.style.left = grip + 'px';
      chart.style.width = track + 'px';
      const ctx = chart.getContext('2d');
      ctx.setTransform(ratio,0,0,ratio,0,0);
      ctx.clearRect(0,0,track,height);
      const n = Math.max(1,Math.floor(track / 8)), step = track / n;
      const counts = new Uint32Array(n), selected = new Uint8Array(n);
      let peak = 1;
      for(const t of samples) {
        if(!Number.isFinite(t) || t<v.domainMin || t>v.domainMax) continue;
        const i = Math.min(n-1,Math.floor((t-v.domainMin)/v.fullSpan*n));
        peak = Math.max(peak,++counts[i]);
        if(t>=v.min && t<=v.max) selected[i] = 1;
      }
      counts.forEach((count,i) => {
        if(!count) return;
        const h = Math.round(10+10*Math.sqrt(count/peak));
        ctx.fillStyle = selected[i] ? '#b5b5fc' : '#dce0e8';
        ctx.fillRect(Math.round(i*step)+1,Math.floor((height-h)/2),Math.max(1,Math.round((i+1)*step)-Math.round(i*step)-2),h);
      });
    }
    function place(el,x,width,min,max,now,text) {
      el.style.left = x + 'px';
      el.style.width = width + 'px';
      el.setAttribute('aria-valuemin',min);
      el.setAttribute('aria-valuemax',max);
      el.setAttribute('aria-valuenow',now);
      el.setAttribute('aria-valuetext',text);
      el.title = text;
    }
    function redraw() {
      if(!samples) return;
      const v = getView(), {track,grip} = geometry();
      if(track<=0 || !(v.fullSpan>0)) return;
      drawBars(v,track,grip);
      // Keep a separate pan target even at five minutes on a thirty-day axis.
      const size = Math.max(grip,track*v.span/v.fullSpan);
      const center = track*((v.min-v.domainMin)+v.span/2)/v.fullSpan;
      const x = clamp(center-size/2,0,track-size);
      const from = clock.format(v.min*1000), to = clock.format(v.max*1000);
      const limit = Math.min(minSpanSeconds,v.fullSpan);
      place(start,x,grip,v.domainMin,v.max-limit,v.min,from);
      place(middle,x+grip,size,v.domainMin,v.domainMax-v.span,v.min,from+' 至 '+to);
      place(end,x+grip+size,grip,v.min+limit,v.domainMax,v.max,to);
      middle.setAttribute('aria-disabled',String(v.isFull));
      middle.tabIndex = v.isFull ? -1 : 0;
    }
    function change(part,min,max,delta) {
      const v = getView(), limit = Math.min(minSpanSeconds,v.fullSpan);
      if(part===start) min = clamp(min+delta,v.domainMin,max-limit);
      else if(part===end) max = clamp(max+delta,min+limit,v.domainMax);
      else {
        const shift = clamp(delta,v.domainMin-min,v.domainMax-max);
        min += shift;
        max += shift;
      }
      if(min===v.min && max===v.max) return;
      v.setWindow(min,max-min);
      paint();
    }
    function stop(e) {
      if(!drag || (e && e.pointerId!==drag.id)) return;
      const {id} = drag;
      drag = null;
      if(root.hasPointerCapture(id)) root.releasePointerCapture(id);
    }
    root.addEventListener('pointerdown',e => {
      if(drag || !samples || e.button!==0 || e.isPrimary===false) return;
      const v = getView(), {left,track,grip} = geometry();
      if(track<=0 || !(v.fullSpan>0)) return;
      const part = e.target===start || e.target===end ? e.target : middle;
      if(part===middle && v.isFull) return;
      e.preventDefault();
      part.focus({preventScroll:true});
      if(part===middle && e.target!==middle) {
        const at = v.domainMin + (e.clientX-left-grip)/track*v.fullSpan;
        change(middle,v.min,v.max,at-v.min-v.span/2);
      }
      drag = {id:e.pointerId,x:e.clientX,part,min:v.min,max:v.max,scale:v.fullSpan/track,view:v,fullSpan:v.fullSpan};
      root.setPointerCapture(e.pointerId);
    });
    root.addEventListener('pointermove',e => {
      if(!drag || e.pointerId!==drag.id) return;
      change(drag.part,drag.min,drag.max,(e.clientX-drag.x)*drag.scale);
    });
    for(const type of ['pointerup','pointercancel','lostpointercapture']) root.addEventListener(type,stop);
    root.addEventListener('keydown',e => {
      if(!samples || drag || ![start,end,middle].includes(e.target) || e.altKey || e.ctrlKey || e.metaKey) return;
      const v = getView(), step = clamp(Math.round(v.span/20),1,300);
      const deltas = {ArrowLeft:-step,ArrowRight:step,ArrowDown:-step,ArrowUp:step,Home:-v.fullSpan,End:v.fullSpan,PageDown:-v.fullSpan/10,PageUp:v.fullSpan/10};
      if(!Number.isFinite(deltas[e.key])) return;
      e.preventDefault();
      change(e.target,v.min,v.max,deltas[e.key]);
    });
    if(typeof ResizeObserver!=='undefined') new ResizeObserver(redraw).observe(root);
    return {
      render(stamps) {
        if(!samples) root.replaceChildren(chart,start,middle,end);
        samples = stamps || [];
        const v = getView();
        if(drag && (v!==drag.view || v.fullSpan!==drag.fullSpan)) stop();
        redraw();
      },
      reset() {
        stop();
        samples = null;
        root.replaceChildren();
      }
    };
  }
  globalThis.LedgerBrush = {attach};
})();
