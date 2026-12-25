import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

test('One BeUI recipe per trusted click, even outside the Vue root; no audio on poll or disabled buttons', async t => {
  const {window} = new JSDOM('<main></main><button><svg></svg></button><button disabled></button><label for="mute">Sound</label><button id="mute" role="switch"></button><button id="sound-enabled" role="switch" aria-checked="false"></button>')
  t.after(() => window.close())
  const {document, Element, SVGElement} = window
  Object.assign(globalThis, {window, document, Element, SVGElement})
  window.matchMedia = () => ({ matches:false, addEventListener(){}, removeEventListener(){} })
  const {createApp, ref} = await import('vue')
  const {tapSound, switchSound} = await import('beui-vue')
  const {useClickSounds} = await import('../ui/sounds.ts')
  const plays = []
  t.mock.method(tapSound, 'play', () => plays.push('tap'))
  t.mock.method(switchSound, 'play', () => plays.push('switch'))
  const listeners = t.mock.method(document,'addEventListener')
  const enabled = ref(true)
  const app = createApp({setup(){useClickSounds(() => enabled.value); return () => null}})
  app.mount('main')
  t.after(() => app.unmount())
  // jsdom creates only untrusted DOM events. Drive the actual registered handler with a
  // simulated user click; keep the native jsdom click as the negative control.
  const handlers = listeners.mock.calls.filter(c => c.arguments[0] === 'click').map(c => c.arguments[1])
  const click = selector => handlers.forEach(fn => fn({button:0, target:document.querySelector(selector), isTrusted:true}))
  document.querySelector('button').click()
  window.dispatchEvent(new window.CustomEvent('ledger:state'))
  click('button:disabled')
  click('label')
  assert.deepEqual(plays,[])
  click('svg')
  click('[role=switch]')
  enabled.value = false
  click('svg')
  click('[role=switch]')
  assert.deepEqual(plays,['tap','switch'])
  click('#sound-enabled')
  enabled.value = true
  document.querySelector('#sound-enabled').setAttribute('aria-checked','true')
  click('#sound-enabled')
  assert.deepEqual(plays,['tap','switch','switch'],'only unmuting previews the sound')
})
