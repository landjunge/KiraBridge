// The overlay: a transparent sheet over the page that gives every control a code (F12, K3).
// A code belongs to one control for good. It returns when the same control is drawn again, and
// it is never handed to another one: a code that no longer fits is gone, not reused.
(options) => {
  if (window.__kiraBridge) { window.__kiraBridge.configure(options); return true }
  const CONTROLS = 'input:not([type=hidden]),textarea,select,button,a[href],summary,' +
    '[contenteditable=""],[contenteditable=true],[role=button],[role=link],[role=checkbox],' +
    '[role=radio],[role=switch],[role=combobox],[role=option],[role=tab],[role=menuitem],[role=textbox]'
  const ROW = 'li,article,tr,[role=row],[role=listitem],[data-adid]'
  const SECRET = 'input[type=password],[autocomplete~=webauthn i],[autocomplete~="one-time-code" i],' +
    '[autocomplete*=password i],[autocomplete*="cc-" i]'
  let next = options.start, known = options.known || {}, shown = options.show, hidden = options.hide || null
  const mine = new WeakMap(), byCode = new Map()
  const clean = t => (t || '').replace(/\s+/g, ' ').trim().slice(0, 120)

  function all(root, found = []) {
    for (const e of root.querySelectorAll('*')) {
      if (e === host) continue
      if (e.matches(CONTROLS)) found.push(e)
      if (e.shadowRoot) all(e.shadowRoot, found)
    }
    return found
  }
  const role = e => {
    const r = e.getAttribute('role'), t = e.localName, y = (e.type || '').toLowerCase()
    if (t === 'input' && y === 'file') return 'datei'
    if (t === 'select' || ['checkbox', 'radio', 'combobox', 'option', 'switch'].includes(r) ||
        (t === 'input' && ['checkbox', 'radio'].includes(y))) return 'auswahl'
    if (t === 'input' && ['submit', 'button', 'image', 'reset'].includes(y)) return 'knopf'
    if (t === 'input' || t === 'textarea' || r === 'textbox' || e.isContentEditable) return 'feld'
    return t === 'a' || r === 'link' ? 'link' : 'knopf'
  }
  const LETTER = {feld: 'F', auswahl: 'W', knopf: 'K', link: 'L', datei: 'D'}
  const byIds = (e, name) => clean((e.getAttribute(name) || '').split(/\s+/).filter(Boolean)
    .map(i => { const n = e.getRootNode().getElementById?.(i); return n ? n.innerText : '' }).join(' '))
  function labelOf(e) {
    const own = byIds(e, 'aria-labelledby') || clean(e.getAttribute('aria-label')) ||
      clean([...(e.labels || [])].map(l => l.innerText).join(' '))
    if (own) return own
    if (['submit', 'button', 'reset'].includes((e.type || '')) && e.localName === 'input') return clean(e.value)
    if (!['input', 'textarea', 'select'].includes(e.localName) && !e.isContentEditable) {
      const text = clean(e.innerText)
      if (text) return text
      const image = e.querySelector('img[alt],svg[aria-label],svg title')
      if (image) return clean(image.alt || image.getAttribute('aria-label') || image.textContent)
    }
    return clean(e.placeholder || e.title || e.getAttribute('name') || '')
  }
  // What the control belongs to: its row in a list, else the legend or label beside it.
  function contextOf(e, label) {
    const row = e.closest(ROW)
    if (row) {
      const head = row.querySelector('h1,h2,h3,h4,[role=heading]') || row.querySelector('a[href]')
      const text = head && head !== e ? clean(head.innerText) : ''
      if (text && text !== label) return text
    }
    const group = e.closest('fieldset,[role=radiogroup],[role=group]')
    if (group) {
      const text = byIds(group, 'aria-labelledby') || clean(group.getAttribute('aria-label')) ||
        clean(group.querySelector('legend')?.innerText)
      if (text && text !== label) return text
    }
    for (let p = e.parentElement, i = 0; p && i < 3; p = p.parentElement, i++) {
      const near = [...p.querySelectorAll('label,legend')].filter(l => !l.contains(e))
      if (near.length === 1) { const t = clean(near[0].innerText); if (t && t !== label) return t }
      if (near.length > 1) break
    }
    return ''
  }
  const parentOf = e => e.assignedSlot || e.parentElement || e.getRootNode()?.host
  function proxy(e) {
    // Only the explicit label of a custom radio/checkbox can stand in for it.
    if (!e.matches('input[type=checkbox],input[type=radio]') || !e.labels?.length) return e
    const r = e.getBoundingClientRect()
    if (r.width >= 2 && r.height >= 2 && Number(getComputedStyle(e).opacity) > 0) return e
    return [...e.labels].find(l => l.control === e && l.getClientRects().length) || e
  }
  function visible(e) {
    if (role(e) === 'datei') return true // metadata for the separate file path
    const el = proxy(e), r = el.getBoundingClientRect(), s = getComputedStyle(el)
    return r.width >= 2 && r.height >= 2 && s.visibility === 'visible' && s.display !== 'none'
  }
  function hitAt(x, y, press, control) {
    let top = document.elementFromPoint(x, y)
    const visited = new Set()
    while (top?.shadowRoot && !visited.has(top)) {
      visited.add(top)
      const inner = top.shadowRoot.elementFromPoint?.(x, y)
      if (!inner || inner === top) break
      top = inner
    }
    // A hit on an outer container, a nested action or no node is never a hit on the button.
    for (let p = top; p; p = parentOf(p)) {
      if (p === press || p === control) return true
      if (p.matches(CONTROLS) || p.matches('label,a')) return false
    }
    return false
  }
  // Compute one snapshot per read or frame. Overflow clips the padding box on each axis.
  // Cache ancestors within that snapshot only, never across scrolls or layout changes.
  function bounds(p, cache) {
    if (cache.has(p)) return cache.get(p)
    const s = getComputedStyle(p), box = {opacity: Number(s.opacity), disabled:
      p.matches('[inert],[aria-disabled="true" i]'), hidden: s.display === 'none' ||
      s.contentVisibility === 'hidden' || p.matches('[hidden],[aria-hidden="true" i]')}
    // Positioned boxes escape overflow between themselves and their containing block.
    // Let the layout engine resolve transforms and containment, including fixed wrappers.
    if (s.display !== 'contents' && (s.position === 'absolute' || s.position === 'fixed')) {
      box.container = p.offsetParent || document.documentElement
    }
    if (s.display !== 'contents' && s.display !== 'inline' &&
        (s.overflowX !== 'visible' || s.overflowY !== 'visible')) {
      const r = p.getBoundingClientRect()
      const sx = p.offsetWidth ? r.width / p.offsetWidth : 1
      const sy = p.offsetHeight ? r.height / p.offsetHeight : 1
      if (s.overflowX !== 'visible') {
        box.left = r.left + p.clientLeft * sx
        box.right = box.left + p.clientWidth * sx
      }
      if (s.overflowY !== 'visible') {
        box.top = r.top + p.clientTop * sy
        box.bottom = box.top + p.clientHeight * sy
      }
    }
    cache.set(p, box)
    return box
  }
  function probe(e, cache = new Map(), testHit = true) {
    const press = proxy(e), raw = press.getBoundingClientRect(), s = getComputedStyle(press)
    const t = {e, press, raw, frei: false, im_bild: false,
      gesperrt: e.matches(':disabled,[aria-disabled="true" i],[inert]')}
    const no = grund => { t.grund = grund; return t }
    if (press !== e) {
      for (let p = parentOf(e); p; p = parentOf(p)) {
        if (bounds(p, cache).disabled) t.gesperrt = true
      }
    }
    if (role(e) === 'datei') return no('dateifeld')
    if (!e.isConnected || !press.isConnected || s.visibility !== 'visible' ||
        raw.width < 2 || raw.height < 2) return no('ausgeblendet')
    let {left, top, right, bottom} = raw
    let opacity = 1, container = null
    for (let p = press; p; p = parentOf(p)) {
      const a = bounds(p, cache)
      if (a.disabled) t.gesperrt = true
      if (a.hidden) return no('ausgeblendet')
      opacity *= a.opacity
      if (opacity <= 0.01) return no('transparent')
      // Skip only overflow geometry. Hidden, disabled and opacity still apply on every ancestor.
      if (container && p !== container) continue
      container = a.container
      if (p === press || p === document.documentElement) continue
      if (a.left !== undefined) { left = Math.max(left, a.left); right = Math.min(right, a.right) }
      if (a.top !== undefined) { top = Math.max(top, a.top); bottom = Math.min(bottom, a.bottom) }
    }
    if (right - left < 2 || bottom - top < 2) return no('abgeschnitten')
    const view = window.visualViewport
    const vx = view?.offsetLeft || 0, vy = view?.offsetTop || 0
    left = Math.max(left, vx); right = Math.min(right, vx + (view?.width ?? innerWidth))
    top = Math.max(top, vy); bottom = Math.min(bottom, vy + (view?.height ?? innerHeight))
    if (right - left < 2 || bottom - top < 2) return no('ausserhalb')
    t.im_bild = true
    t.rect = new DOMRect(left, top, right - left, bottom - top)
    t.x = (left + right) / 2; t.y = (top + bottom) / 2
    t.partial = left !== raw.left || top !== raw.top || right !== raw.right || bottom !== raw.bottom
    if (e.matches(SECRET)) return no('geschuetzt')
    if (t.gesperrt) return no('deaktiviert')
    if (s.pointerEvents === 'none') return no('kein_zeiger')
    if (testHit && !hitAt(t.x, t.y, press, e)) return no('verdeckt')
    t.frei = true
    return t
  }
  const kindKey = e => [location.pathname, role(e), labelOf(e), e.getAttribute('name') || '',
    e.localName === 'input' && ['radio', 'checkbox'].includes(e.type) ? e.value : ''].join('|')

  function scan() {
    const rows = all(document).filter(visible).map(e => {
      const label = labelOf(e), context = contextOf(e, label)
      return {e, label, context, key: kindKey(e) + '|' + context}
    })
    const count = {}
    rows.forEach(r => { count[r.key] = (count[r.key] || 0) + 1 })
    byCode.clear()
    for (const r of rows) {
      const had = mine.get(r.e)
      if (count[r.key] > 1) known[r.key] = null // two alike: only the very same element counts
      if (had && had.key === r.key) r.code = had.code
      else {
        r.code = known[r.key]
        if (!r.code || byCode.has(r.code)) {
          r.code = LETTER[role(r.e)] + next++ + (options.suffix || '')
          if (known[r.key] !== null) known[r.key] = r.code
        }
        mine.set(r.e, {key: r.key, code: r.code})
      }
      byCode.set(r.code, r)
    }
    return rows
  }
  function valueOf(e) {
    if (e.localName === 'select') return clean(e.selectedOptions[0]?.innerText)
    if (e.type === 'file') return e.files.length ? e.files.length + ' Dateien' : ''
    if (['checkbox', 'radio'].includes(e.type)) return e.checked
    const state = e.getAttribute('aria-checked') || (e.getAttribute('role') === 'option' ? e.getAttribute('aria-selected') : null)
    if (state) return state === 'true'
    return 'value' in e && !['button', 'submit'].includes(e.type) && e.localName !== 'button' && e.localName !== 'li'
      ? String(e.value) : e.isContentEditable ? e.innerText : null
  }
  function describe(r, t = probe(r.e)) {
    const e = r.e, secret = e.matches(SECRET)
    const redact = secret || ['transparent', 'ausgeblendet', 'abgeschnitten'].includes(t.grund)
    const value = redact ? null : valueOf(e)
    const item = {kennung: r.code, art: role(e), name: r.label}
    if (r.context) item.gehoert_zu = r.context
    if (value !== null && value !== '') item.wert = value
    if (!redact && e.localName === 'select') item.moeglich = [...e.options].map(o => clean(o.innerText)).slice(0, 60)
    if (secret) item.geheim = true
    if (e.type === 'file' && e.multiple) item.mehrere = true
    if (e.required || e.getAttribute('aria-required') === 'true') item.pflicht = true
    if (e.maxLength > 0 && e.maxLength < 100000) item.max_zeichen = e.maxLength
    if (t.gesperrt) item.gesperrt = true
    if (!redact && e.getAttribute('aria-invalid') === 'true') item.fehler = byIds(e, 'aria-describedby') || true
    if (!redact && e.localName === 'a') item.ziel = e.href
    item.im_bild = t.im_bild
    item.bedienbar = t.frei
    if (t.grund) item.grund = t.grund
    if (t.partial) item.teilweise = true
    if (t.grund === 'verdeckt') item.verdeckt = true
    return item
  }

  // Only for the lifetime of a single gesture. Never put destinations into the map or known keys.
  const destination = e => JSON.stringify([e.href, e.target, e.type, e.formAction, e.formMethod,
    e.formTarget, e.form?.action, e.form?.method, e.form?.target])

  // ---- drawing ----
  const host = document.createElement('div')
  host.setAttribute('aria-hidden', 'true')
  host.style.cssText = 'all:initial;position:fixed;inset:0;width:100vw;height:100vh;margin:0;padding:0;border:0;' +
    'background:transparent;overflow:hidden;pointer-events:none;z-index:2147483647'
  const sheet = host.attachShadow({mode: 'closed'}), style = new CSSStyleSheet()
  style.replaceSync(`div{position:absolute;box-sizing:border-box;border:1.5px solid;border-radius:4px;pointer-events:none}
    b{position:absolute;left:-1px;top:-13px;font:700 10px/13px ui-monospace,monospace;color:#fff;padding:0 3px;border-radius:3px}
    .F{border-color:#0a6cff}.F b{background:#0a6cff}.W{border-color:#8a3ffc}.W b{background:#8a3ffc}
    .K{border-color:#c2410c}.K b{background:#c2410c}.L{border-color:#64748b99}.L b{background:#64748b}
    .D{border-color:#047857}.D b{background:#047857}.low b{top:-1px}.on{border-width:3px;box-shadow:0 0 0 3px #facc15}`)
  sheet.adoptedStyleSheets = [style]
  const boxes = new Map()
  let marked = null
  function place(snapshot) {
    if (!host.isConnected) document.documentElement.append(host)
    host.style.display = shown ? 'block' : 'none'
    if (!shown) return
    const used = new Set(), cache = new Map()
    const targets = snapshot || new Map([...byCode].map(([code, r]) => [code, probe(r.e, cache)]))
    for (const [code, t] of targets) {
      if (!t.frei) continue
      const q = t.rect
      let box = boxes.get(code)
      if (!box) {
        box = document.createElement('div')
        const tag = document.createElement('b')
        tag.textContent = code
        box.append(tag); box.className = code[0]; sheet.append(box); boxes.set(code, box)
      }
      box.classList.toggle('on', code === marked)
      box.classList.toggle('low', q.top < 14)
      box.style.cssText = `left:${q.x}px;top:${q.y}px;width:${q.width}px;height:${q.height}px`
      used.add(code)
    }
    for (const [code, box] of boxes) if (!used.has(code)) { box.remove(); boxes.delete(code) }
  }
  function onTop() { // a modal dialog lies in the top layer; so must the sheet
    if (!host.showPopover || !document.querySelector('dialog[open],[popover]')) return
    try { host.popover = 'manual'; if (host.matches(':popover-open')) host.hidePopover(); host.showPopover() } catch {}
  }
  let wait = 0
  const refresh = () => { wait = 0; if (options.guard && options.guard()) return; scan(); onTop(); place() }
  const later = () => { if (!wait) wait = setTimeout(refresh, 80) }
  const watcher = new MutationObserver(list => {
    if (list.some(m => m.target !== host && ![...m.addedNodes, ...m.removedNodes].includes(host))) later()
  })
  watcher.observe(document, {subtree: true, childList: true, attributes: true,
    attributeFilter: ['class', 'style', 'hidden', 'open', 'aria-label', 'disabled', 'aria-expanded',
      'aria-disabled', 'aria-hidden', 'inert']})
  let frame = 0
  const move = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; place() }) }
  addEventListener('scroll', move, {capture: true, passive: true})
  addEventListener('resize', move)
  const clock = setInterval(() => { if (shown && !document.hidden) place() }, 250) // late images, animations

  const notes = {}
  window.__kiraBridge = {
    // Takes everything back: no sheet, no watching, no listener stays behind.
    stop() {
      watcher.disconnect(); clearInterval(clock); clearTimeout(wait); cancelAnimationFrame(frame)
      removeEventListener('scroll', move, {capture: true}); removeEventListener('resize', move)
      host.remove(); byCode.clear(); boxes.clear(); delete window.__kiraBridge
    },
    // Remarks that live as long as this very page: which draft and which photos went into it.
    note(o) { return {...Object.assign(notes, o || {})} },
    // Photos chosen in the form (blob or data) and the other pictures standing in lists.
    pictures() {
      const all = [...document.images]
      const own = all.filter(i => /^(blob:|data:image\/(jpe?g|png|webp|heic))/.test(i.src) && i.naturalWidth > 30)
      // Sites that upload at once show the picture from their server, beside the field for files.
      let area = null
      const file = document.querySelector('input[type=file]')
      for (let p = file?.parentElement; p && !p.querySelector('textarea,select,input:not([type=file]):not([type=hidden])'); p = p.parentElement) area = p
      const drawn = e => { const r = e.getBoundingClientRect(); return r.width >= 40 && r.height >= 40 }
      const near = area ? [...area.querySelectorAll('*')].filter(e => drawn(e) &&
        (e.localName === 'img' ? !/\.svg/.test(e.src) : /url\("?(blob:|https?:)(?!.*\.svg)/.test(getComputedStyle(e).backgroundImage))) : []
      const row = near.length > own.length ? near : own // told apart by the end of their address
      const mark = e => { const s = (e.src || getComputedStyle(e).backgroundImage).split('?')[0]; return s.length + ':' + s.slice(-40) }
      return {eigene: row.length, reihe: row.map(mark), andere: all.filter(i => !own.includes(i) && i.closest('li,figure')).length}
    },
    configure(o) { next = Math.max(next, o.start); known = {...o.known, ...known}; shown = o.show; hidden = o.hide || null; refresh() },
    look() {
      const rows = scan(), cache = new Map()
      const snapshot = new Map(rows.map(r => [r.code, probe(r.e, cache)]))
      place(snapshot)
      // Pages with other people's ads: only the controls of the page, not what the ads say.
      const items = rows.filter(r => !hidden || !(new RegExp(hidden).test(r.e.href || '') || r.e.closest('article,[data-adid]')))
      const notes = [...document.querySelectorAll('[role=alert],[role=status],[aria-live=assertive],[aria-live=polite]')]
        .filter(e => e !== host && e.getClientRects().length).map(e => clean(e.innerText)).filter(Boolean)
      return {url: location.href, titel: document.title, elemente: items.map(r => describe(r, snapshot.get(r.code))),
        ausgelassen: rows.length - items.length, meldungen: [...new Set(notes)].slice(0, 8), next, known}
    },
    // One entry per row of the person's own lists: what it says and which controls are in it.
    rows() {
      const rows = scan(), found = new Map()
      for (const r of rows) {
        const row = r.e.closest(ROW)
        if (!row || row.querySelector(ROW)) continue
        if (!found.has(row)) found.set(row, {text: (row.innerText || '').trim().slice(0, 1500),
          kopf: clean(row.querySelector('h1,h2,h3,h4,[role=heading]')?.innerText),
          nummer: row.dataset.adid || row.dataset.id || '', links: [], bedienung: []})
        const entry = found.get(row)
        if (r.e.href) entry.links.push(r.e.href)
        entry.bedienung.push({kennung: r.code, art: role(r.e), name: r.label})
      }
      return [...found.values()]
    },
    text() { return (document.querySelector('main,[role=main]') || document.body).innerText.slice(0, 20000) },
    // Where a click on this control would land, and whether it really lands there now.
    target(code) {
      scan()
      const r = byCode.get(code)
      if (!r || !r.e.isConnected) return null
      return {...probe(r.e), destination: destination(r.e), form: r.e.form}
    },
    stillAt(code, t) {
      const r = byCode.get(code)
      if (!r || r.e !== t.e || !t.e.isConnected ||
          destination(r.e) !== t.destination || r.e.form !== t.form) return false
      const now = probe(r.e)
      return now.frei && now.press === t.press && t.x === now.x && t.y === now.y &&
        r.key === kindKey(r.e) + '|' + contextOf(r.e, labelOf(r.e))
    },
    forElement(e) {
      const code = mine.get(e)?.code
      const t = code && this.target(code)
      return t?.e === e ? t : null
    },
    // What a map needs: places and names, no values. Rows stand for all rows of their kind.
    surface() {
      const cache = new Map()
      const fixed = e => { for (let p = e; p; p = parentOf(p)) if (['fixed', 'sticky'].includes(getComputedStyle(p).position)) return true; return false }
      return scan().filter(r => !r.e.matches(SECRET) && (!hidden || !(new RegExp(hidden).test(r.e.href || '') || r.e.closest('article,[data-adid]')))).map(r => {
        const t = probe(r.e, cache), q = t.raw, fest = fixed(r.e)
        return {ziel: r.e.href || '', // to tell what belongs to the page from what people wrote; not kept
          // A header inside the content is the head of an ad or a conversation, not the frame of the page.
          rahmen: !!r.e.closest('nav,[role=navigation],[role=tablist],[role=banner],[role=contentinfo]') ||
            (!!r.e.closest('header,footer') && !r.e.closest('main,[role=main],article,section')),
          hier: !!r.e.hash && r.e.pathname === location.pathname, kennung: r.code, art: role(r.e), name: r.label, gruppe: r.context, in_zeile: !!r.e.closest(ROW),
          html: r.e.id || r.e.getAttribute('name') || '', fest, x: q.x + (fest ? 0 : scrollX), y: q.y + (fest ? 0 : scrollY),
          // Saved masks use the full box. Never export its centre for a clipped control.
          breite: q.width, hoehe: q.height, frei: t.frei && !t.partial}
      })
    },
    geometry() {
      const d = document.documentElement
      return {breite: innerWidth, hoehe: innerHeight, dpr: devicePixelRatio, scroll_x: scrollX, scroll_y: scrollY,
        inhalt_breite: d.scrollWidth, inhalt_hoehe: d.scrollHeight, seitenleiste: innerWidth - d.clientWidth}
    },
    find(code) { scan(); const r = byCode.get(code); return r && r.e.isConnected ? r.e : null },
    about(code) { scan(); const r = byCode.get(code); return r ? describe(r) : null },
    mark(code) { marked = code; place() },
    // How many controls a box at this place would lie on.
    overlapCounter() {
      const cache = new Map()
      const rects = [...byCode.values()].map(r => probe(r.e, cache, false).rect).filter(Boolean)
      return b => rects.filter(q => q.left < b.right && q.right > b.left &&
        q.top < b.bottom && q.bottom > b.top).length
    },
    under(b) { return this.overlapCounter()(b) },
    drawn() { return [...boxes].map(([code, b]) => ({code, x: parseFloat(b.style.left), y: parseFloat(b.style.top)})) },
    boxOf(code) { const r = byCode.get(code); if (!r) return null; const q = probe(r.e).rect; return q ? {x: q.x, y: q.y} : null },
  }
  refresh()
  return true
}
