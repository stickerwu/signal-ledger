import { onBeforeUnmount, onMounted } from 'vue'
import { switchSound, tapSound, useSound } from 'beui-vue'

// A single listener covers Vue portals and the plain HTML timeline. Keep individual
// components' sound props off, so each interaction plays exactly one recipe.
export function useClickSounds(enabled: () => boolean) {
  const tap = useSound(tapSound, { volume: 0.24 })
  const toggle = useSound(switchSound, { volume: 0.20 })
  function click(event: MouseEvent) {
    if (!event.isTrusted || event.button !== 0 || !(event.target instanceof Element)) return
    const control = event.target.closest('button, [role=button], [role=tab], [role=option], [role=switch], [role=checkbox], input[type=checkbox], input[type=radio]')
    if (!control || control.closest(':disabled, [aria-disabled=true], [inert], [hidden], #window-controls')) return
    // At capture time the BeUI switch still reports its old value. Preview enabling only.
    if (control.id === 'sound-enabled' ? control.getAttribute('aria-checked') !== 'false' : !enabled()) return
    if (control.matches('[role=switch], [role=checkbox], input')) toggle()
    else tap()
  }
  onMounted(() => document.addEventListener('click', click, true))
  onBeforeUnmount(() => document.removeEventListener('click', click, true))
}
