import { JSDOM } from 'jsdom'
import { readFileSync } from 'node:fs'

const read = name => readFileSync(new URL('../web/' + name, import.meta.url), 'utf8')
const html = read('index.html')
const bundle = read('assets/beui.js')

/** Exercise the same precompiled components as the desktop build, with no network. */
export async function workspace(state, api) {
  const dom = new JSDOM(html, {url: 'http://localhost/', runScripts:'outside-only', pretendToBeVisual:true})
  const {window} = dom, {document} = window
  window.matchMedia = media => ({media, matches:media.includes('reduced-motion'), addEventListener(){},removeEventListener(){},addListener(){},removeListener(){}})
  window.ResizeObserver = window.IntersectionObserver = class { observe(){} unobserve(){} disconnect(){} }
  window.HTMLElement.prototype.scrollIntoView = () => {}
  window.scrollTo = () => {}
  window.structuredClone = structuredClone
  const defaults = {targets:[],events:[],counts:{},enabled_count:0,running_count:0,bank:{models:[]},
    settings:{provider_schedules:{},interval_minutes:30,parallel_targets:2},catalog:{router_ready:true,providers:[]}}
  let current = {...defaults,...state}
  window.addEventListener('ledger:state', e => {current = e.detail})
  window.ledger = {
    getState:()=>current,getView:()=> 'overview',getTimeline:()=>({groups:[],provider:''}),
    planIds:()=>current.targets.filter(t=>t.enabled && t.auto_enabled!==false && current.settings.provider_schedules?.[t.provider_id]?.auto_enabled!==false).map(t=>t.id),
    api,refresh:async()=>{},toast(){},selectTimeline(){},filterResults(){},colorFor:()=> '#514bea'
  }
  const settle = () => new Promise(resolve => setTimeout(resolve, 12))
  async function click(el) { if (!el) throw new Error('Expected a visible control'); el.click(); await settle() }
  window.eval(read('assets/speed.js'))
  window.eval(bundle)
  await settle()
  return {window,document,click,settle,close:()=>window.close()}
}
