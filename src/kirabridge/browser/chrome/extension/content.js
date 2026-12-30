// Runs in a page only while its switch is on. Isolated from the page's own scripts.
(() => {
  if (globalThis.__kiraTab) return
  globalThis.__kiraTab = true
  const SECRET = 'input[type=password],[autocomplete~=webauthn i],[autocomplete~="one-time-code" i],' +
    '[autocomplete*=password i],[autocomplete*="cc-" i]'
  let strip = null, human = 0, mouse = null, on = false, clock = 0
  const kira = () => window.__kiraBridge
  // A login or a payment on the page: everything of ours goes away, the person is on their own.
  function secret(root = document) {
    for (const e of root.querySelectorAll(SECRET)) if (e.getClientRects().length) return true
    for (const e of root.querySelectorAll('*')) if (e.shadowRoot && secret(e.shadowRoot)) return true
    return false
  }

  const frame = () => ({x: window.screenX, y: window.screenY, breite: outerWidth, hoehe: outerHeight})
  const sameFrame = m => m && m.breite === innerWidth && m.hoehe === innerHeight &&
    m.dpr === devicePixelRatio && Object.entries(frame()).every(([k, v]) => m.window[k] === v)

  function touched(e) {
    if (!e.isTrusted) return
    if (e.type !== 'pointermove') human = Date.now()
    else mouse = {window: frame(), dpr: devicePixelRatio, sx: e.screenX, sy: e.screenY, cx: e.clientX, cy: e.clientY, breite: innerWidth, hoehe: innerHeight}
  }
  const EVENTS = ['pointerdown', 'keydown', 'pointermove']
  function begin(options) {
    end()
    if (secret()) return {pausiert: true}
    on = true
    globalThis.__kiraSheet({...options, guard: () => { if (!secret()) return false; end(); chrome.runtime.sendMessage({pausiert: true}); return true }})
    EVENTS.forEach(n => addEventListener(n, touched, {capture: true, passive: true}))
    strip = document.createElement('div')
    strip.setAttribute('data-kirabridge', '')
    strip.style.cssText = 'all:initial;position:fixed;left:12px;bottom:12px;z-index:2147483647'
    const root = strip.attachShadow({mode: 'closed'}), style = new CSSStyleSheet()
    style.replaceSync(`div{display:flex;gap:10px;align-items:center;font:600 13px -apple-system,sans-serif;color:#fff;
      background:#166534;border-radius:999px;padding:6px 6px 6px 14px;box-shadow:0 2px 10px #0005}
      button{font:600 13px -apple-system,sans-serif;border:0;border-radius:999px;padding:6px 12px;background:#fff;color:#14532d;cursor:pointer}
      button:focus-visible{outline:3px solid #facc15}`)
    root.adoptedStyleSheets = [style]
    const box = document.createElement('div'), button = document.createElement('button')
    box.setAttribute('role', 'status'); box.append('Atlas-Schablone an')
    button.textContent = 'Ausschalten'; button.type = 'button'
    button.onclick = e => { if (e.isTrusted) { end(); chrome.runtime.sendMessage({aus: true}) } }
    box.append(button); root.append(box); document.documentElement.append(strip)
    makeWay(); clock = setInterval(makeWay, 400)
    return {pausiert: false}
  }
  // The strip must never lie on something the person or KiraBridge wants to press.
  function makeWay() {
    if (!strip || strip.matches(':hover')) return
    const {width: w, height: h} = strip.getBoundingClientRect()
    const count = kira().overlapCounter()
    const lies = (x, y) => count({left: x, top: y, right: x + w, bottom: y + h})
    const spots = []
    for (const y of [innerHeight - h - 12, 12, (innerHeight - h) / 2]) for (const x of [12, innerWidth - w - 28]) spots.push([x, y])
    const now = strip.getBoundingClientRect()
    if (now.bottom <= innerHeight && now.right <= innerWidth && strip.style.top && !lies(now.left, now.top)) return
    const [x, y] = spots.reduce((a, b) => lies(...b) < lies(...a) ? b : a)
    strip.style.left = `${x}px`; strip.style.top = `${y}px`; strip.style.bottom = 'auto'
  }
  function end() {
    clearInterval(clock); on = false; kira()?.stop(); strip?.remove(); strip = null; mouse = null
    EVENTS.forEach(n => removeEventListener(n, touched, {capture: true}))
  }

  const no = (fehler, hinweis) => { throw Object.assign(new Error(hinweis), {fehler}) }
  const wait = ms => new Promise(r => setTimeout(r, ms))
  function current(code, before) {
    if (!on || secret()) no('pausiert', 'Seite pausiert. Nichts erneut auslösen.')
    if (Date.now() - human < 1200) no('mensch_bedient', 'Der Mensch bedient die Seite gerade selbst.')
    const t = kira().target(code)
    if (!t || (before && (t.e !== before.e || t.press !== before.press ||
        t.destination !== before.destination || t.form !== before.form)))
      no('kennung_weg', `${code} hat sich geändert. Mit browser.sehen neu nachsehen.`)
    return t
  }
  async function target(code) {
    let t = current(code)
    if (t.grund === 'ausserhalb' && !t.gesperrt) {
      t.press.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'})
      await wait(80)
      t = current(code, t)
    }
    if (!t.frei) no('nicht_klickbar', `${code} ist nicht bedienbar (${t.grund}). Mit browser.sehen neu prüfen.`)
    kira().mark(code)
    return t
  }
  const fire = (e, name, more = {}) => e.dispatchEvent(new (more.data !== undefined ? InputEvent : Event)(name, {bubbles: true, ...more}))
  const DO = {
    look: () => ({...kira().look(), geburt: performance.timeOrigin, bereit: document.readyState !== 'loading'}),
    rows: () => kira().rows(), text: () => kira().text(), about: c => kira().about(c),
    note: o => kira().note(o), pictures: () => kira().pictures(), surface: () => kira().surface(),
    configure: o => kira().configure(o),
    geometry: () => ({...kira().geometry(), maus: sameFrame(mouse) ? mouse : null}),
    // Leaving what may be thrown away: an emptied document has nothing unsaved left, so Chrome does
    // not ask "Leave site?". Opening it anew also takes the page's own listeners away.
    leave() { document.open(); document.close(); return true },
    async click(code) {
      const t = current(code, await target(code))
      if (!t.frei) no('nicht_klickbar', 'Das Ziel ist nicht mehr frei. Mit browser.sehen neu prüfen.')
      const {press: e, x, y} = t
      const at = {bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, view: window}
      // A pointer handler can replace the control. Never retry after the first event.
      const uncertain = () => no('unbestaetigt', 'Ziel während des Klicks geändert. Ergebnis vor jedem weiteren Versuch prüfen.')
      for (const [kind, name] of [['P', 'pointerdown'], ['M', 'mousedown'], ['P', 'pointerup'], ['M', 'mouseup']]) {
        e.dispatchEvent(kind === 'P' ? new PointerEvent(name, {...at, pointerType: 'mouse', isPrimary: true}) : new MouseEvent(name, at))
        if (!on || secret() || !kira()?.stillAt(code, t)) uncertain()
      }
      e.click()
      return true
    },
    async fill(code, value) {
      const {e} = await target(code)
      if (e.matches(SECRET)) no('geheim', 'Das gibt nur der Mensch selbst ein.')
      e.focus({preventScroll: true})
      if (e.isContentEditable) { document.getSelection().selectAllChildren(e); document.execCommand('insertText', false, value) }
      else {
        const kind = e.localName === 'textarea' ? HTMLTextAreaElement : HTMLInputElement
        Object.getOwnPropertyDescriptor(kind.prototype, 'value').set.call(e, value)
        fire(e, 'input', {inputType: 'insertText', data: value}); fire(e, 'change')
      }
      const focused = document.hasFocus()
      e.blur()
      if (!focused) { e.dispatchEvent(new FocusEvent('blur')); e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})) }
      return true
    },
    async choose(code, label) {
      const {e} = await target(code), clean = t => t.replace(/\s+/g, ' ').trim()
      const hit = [...e.options].filter(o => clean(o.innerText).slice(0, 120) === label)
      if (hit.length !== 1) no('auswahl_unklar', `'${label}' ist nicht eindeutig.`)
      e.value = hit[0].value; hit[0].selected = true; fire(e, 'input'); fire(e, 'change')
      return true
    },
    async files(code, list) {
      const e = kira().find(code)
      if (!e || e.type !== 'file') no('kennung_weg', 'Das Feld für Fotos ist nicht mehr da.')
      const box = new DataTransfer()
      for (const f of list) box.items.add(new File([Uint8Array.from(atob(f.data), c => c.charCodeAt(0))], f.name, {type: 'image/jpeg'}))
      e.files = box.files; fire(e, 'input'); fire(e, 'change')
      return true
    },
  }
  chrome.runtime.onMessage.addListener((m, sender, answer) => {
    if (sender.id !== chrome.runtime.id || sender.tab) return
    if (m.fn === 'start') { answer(begin(m.args[0])); return }
    if (m.fn === 'stop') { end(); answer(true); return }
    if (on && secret()) end()
    if (!on) { answer(secret() ? {pausiert: true} : {fehler: 'nicht_geladen', hinweis: 'Die Schablone ist hier nicht geladen.'}); return }
    Promise.resolve().then(() => DO[m.fn](...(m.args || []))).then(
      wert => answer({wert}), e => answer({fehler: e.fehler || 'seite', hinweis: String(e.message || e)}))
    return true
  })
})()
