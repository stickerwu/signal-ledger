// Read-only browser regression: run with the local page loaded, including archived channels.
() => {
 const chart=document.querySelector('#overview-chart'),ruler=document.querySelector('#timeline-ruler');
 const chartSvg=chart.querySelector('svg'),rulerSvg=ruler.querySelector('svg');
 if(!chartSvg||!rulerSvg)throw new Error('Timeline must be loaded before checking layout');
 const a=chartSvg.getBoundingClientRect(),b=rulerSvg.getBoundingClientRect();
 const delta=Math.abs((a.x+a.width*1250/1280)-(b.x+b.width*1250/1280));
 if(delta>1)throw new Error(`Time ruler is ${delta.toFixed(2)}px out of alignment`);
 if(document.documentElement.scrollWidth>window.innerWidth)throw new Error('Page overflows the viewport');
 return {rulerDelta:delta,verticalScroll:chart.scrollHeight>chart.clientHeight,viewport:window.innerWidth};
}
