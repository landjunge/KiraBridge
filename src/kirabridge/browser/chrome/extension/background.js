// Owns the switch of each tab and the line to KiraBridge. While a tab is off, nothing of this
// extension runs in it: no script is injected, nothing is read and nothing is drawn.
importScripts('site.js') // SITE = {base, name, host}, written by the set-up
const SITE = globalThis.SITE
const NEEDS = {click: 1, fill: 1, choose: 1, files: 1}
let port = null, connected = false, working = new Map(), pieces = new Map(), shownPages = new Map()

// ---- the switch ----
const supported = url => { try { return new URL(url).origin === SITE.base } catch { return false } }
const all = async () => (await chrome.storage.session.get('tabs')).tabs || {}
// Changes one after the other: two events at once must not undo each other's switch.
let turn = Promise.resolve()
const change = f => (turn = turn.catch(() => {}).then(async () => {
  const tabs = await all(); const r = f(tabs); await chrome.storage.session.set({tabs}); return r
}))
const stateOf = async id => (await all())[id] || {an: false}
const voice = async () => (await chrome.storage.local.get({sprache: true})).sprache

async function status(tab) {
  const s = await stateOf(tab.id)
  if (!supported(tab.url)) return s.an ? 'pausiert' : 'nicht_unterstuetzt'
  if (!s.an) return 'aus'
  if (!connected) return 'nicht_verbunden'
  return s.pause ? 'pausiert' : working.has(tab.id) ? 'arbeitet' : 'an'
}
const LOOK = {
  an: ['AN', '#166534', 'Schablone an: KI kann diesen Tab bedienen'],
  arbeitet: ['KI', '#1d4ed8', 'KI bedient gerade diesen Tab'],
  pausiert: ['II', '#b45309', 'Pausiert: Anmeldung oder geschützte Eingabe'],
  aus: ['AUS', '#6b7280', `${SITE.name} erkannt. Schablone aus: KI hat keinen Zugriff auf diesen Tab`],
  nicht_verbunden: ['!', '#b91c1c', 'Schablone an, aber KiraBridge ist nicht verbunden'],
  nicht_unterstuetzt: ['', '#6b7280', 'Diese Seite wird nicht unterstützt'],
}
async function paint(id) {
  try {
    const tab = await chrome.tabs.get(id), [text, color, title] = LOOK[await status(tab)]
    await chrome.action.setBadgeText({tabId: id, text})
    await chrome.action.setBadgeBackgroundColor({tabId: id, color})
    await chrome.action.setTitle({tabId: id, title})
  } catch {} // the tab is gone
}
async function turnOff(id, by) {
  // Off by the person's own hand stays off until the person turns it on again.
  await change(t => { t[id] = {an: false, seit: Date.now(), gesperrt: by === 'mensch' || (by !== 'freigabe' && !!t[id]?.gesperrt)} })
  try { await chrome.tabs.sendMessage(id, {fn: 'stop'}) } catch {}
  await stay(id, false)
  working.delete(id); await paint(id)
}
// Chrome puts tabs to sleep that lie in the background; what was filled in would be lost.
async function stay(id, on) { try { await chrome.tabs.update(id, {autoDiscardable: !on}) } catch {} }
async function turnOn(id, by) {
  const tab = await chrome.tabs.get(id)
  if (!supported(tab.url)) throw fail('fremde_seite', `Nur auf ${SITE.host} einschaltbar.`)
  if (by !== 'mensch') {
    if (!await voice()) throw fail('nicht_erlaubt', 'Einschalten über KiraBridge ist in der Erweiterung abgeschaltet.')
    if ((await stateOf(id)).gesperrt) throw fail('vom_menschen_aus', 'Von Hand ausgeschaltet. Nur der Mensch schaltet hier wieder ein.')
  }
  await change(t => { t[id] = {an: true, von: by, seit: Date.now()} })
  await stay(id, true)
  send({ereignis: 'bereit', tab: id, url: tab.url})
  await paint(id)
}

// ---- the page ----
const fail = (fehler, hinweis) => Object.assign(new Error(hinweis), {fehler, hinweis})
const pause = ms => new Promise(r => setTimeout(r, ms))
async function talk(id, message) { return await chrome.tabs.sendMessage(id, message, {frameId: 0}) }
async function allowed(id) {
  let tab
  try { tab = await chrome.tabs.get(id) } catch { throw fail('tab_weg', 'Diesen Tab gibt es nicht mehr.') }
  if (!(await stateOf(id)).an) throw fail('schablone_aus', 'Die Schablone ist in diesem Tab aus.')
  if (!supported(tab.url)) throw fail('pausiert', 'Diese Seite liest und bedient nur der Mensch.')
  if (tab.discarded) { // asleep all the same: wake it, the page is a new one
    await chrome.tabs.reload(id)
    throw fail('nicht_geladen', 'Der Tab war schlafen gelegt und lädt neu.')
  }
  return tab
}
async function load(id, options) {
  await allowed(id)
  for (let i = 0; ; i++) {
    try {
      await chrome.scripting.executeScript({target: {tabId: id}, files: ['sheet.js', 'content.js']})
      const r = await talk(id, {fn: 'start', args: [options]})
      if (!(await stateOf(id)).an) { await turnOff(id, 'niemand'); throw fail('schablone_aus', 'Gerade ausgeschaltet.') }
      await change(t => { if (t[id]) t[id].pause = r.pausiert })
      await paint(id)
      return r
    } catch (e) {
      if (e.fehler || i > 20) throw e
      await allowed(id); await pause(200)
    }
  }
}
async function run(id, fn, args) {
  await allowed(id)
  if (NEEDS[fn]) {
    clearTimeout(working.get(id)); working.set(id, setTimeout(() => { working.delete(id); paint(id) }, 1500)); paint(id)
  }
  let r
  try { r = await talk(id, {fn, args}) } catch (e) {
    // A page being replaced: reading may be asked again, an action may not.
    throw /Receiving end does not exist/.test(e.message) || !NEEDS[fn]
      ? fail('nicht_geladen', 'Die Seite lädt.') : fail('unklar', e.message)
  }
  if (r?.pausiert) { await change(t => { if (t[id]) t[id].pause = true }); await paint(id); throw fail('pausiert', 'Pausiert: Anmeldung oder geschützte Eingabe. Das macht der Mensch selbst.') }
  if (r?.fehler) throw fail(r.fehler, r.hinweis)
  if ((await stateOf(id)).pause) { await change(t => { if (t[id]) t[id].pause = false }); paint(id) }
  return r?.wert
}

// ---- what KiraBridge may ask ----
const OPS = {
  async tabs() {
    const list = []
    for (const t of await chrome.tabs.query({})) {
      if (supported(t.url) || (await stateOf(t.id)).an) {
        const seen = supported(t.url)
        list.push({id: t.id, url: seen ? t.url : '', titel: seen ? t.title : '(andere Seite)', aktiv: t.active,
          fenster: t.windowId, zuletzt: t.lastAccessed || 0, zustand: await status(t),
          seit: (await stateOf(t.id)).seit || 0, oeffner: t.openerTabId})
      }
    }
    return list
  },
  schalten: async ({tab, an}) => { an ? await turnOn(tab, 'kira') : await turnOff(tab, 'kira'); return true },
  laden: ({tab, optionen}) => load(tab, optionen),
  seite: ({tab, fn, args}) => run(tab, fn, args),
  async gehe({tab, url}) {
    if (!supported(url)) throw fail('fremde_seite', 'Diese Adresse gehört nicht zum Profil.')
    if (tab == null) {
      const w = (await chrome.windows.getAll({windowTypes: ['normal']})).length
      const t = w ? await chrome.tabs.create({url}) : (await chrome.windows.create({url})).tabs[0]
      return t.id
    }
    await allowed(tab)
    await chrome.tabs.update(tab, {url})
    return tab
  },
  async zeigen({tab}) {
    const t = await chrome.tabs.update(tab, {active: true})
    await chrome.windows.update(t.windowId, {focused: true})
    return {titel: t.title}
  },
  async fenster_setzen({tab, zustand, lage}) {
    const t = await allowed(tab), place = {}
    for (const [k, v] of [['x', 'left'], ['y', 'top'], ['breite', 'width'], ['hoehe', 'height']]) if (k in lage) place[v] = lage[k]
    // Chrome takes a state or a place, not both at once.
    // From the taskbar a window first returns to what it was before, on Windows often maximized.
    for (let i = 0; i < 6 && (await chrome.windows.get(t.windowId)).state !== zustand; i++) {
      await chrome.windows.update(t.windowId, {state: zustand}); await pause(200)
    }
    if (Object.keys(place).length) await chrome.windows.update(t.windowId, place)
    return true
  },
  async fenster({tab}) {
    const t = await allowed(tab), w = await chrome.windows.get(t.windowId)
    const x = w.left + w.width / 2, y = w.top + w.height / 2
    const screens = await chrome.system.display.getInfo()
    const s = screens.find(d => x >= d.bounds.left && x < d.bounds.left + d.bounds.width &&
      y >= d.bounds.top && y < d.bounds.top + d.bounds.height) || screens[0]
    return {zoom: await chrome.tabs.getZoom(tab), im_vordergrund: t.active && w.focused, aktiv: t.active, titel: t.title, zustand: w.state,
      fenster: {x: w.left, y: w.top, breite: w.width, hoehe: w.height},
      bildschirm: s && {id: s.id, x: s.bounds.left, y: s.bounds.top, breite: s.bounds.width, hoehe: s.bounds.height}}
  },
  async foto({data, art}) { // a copy without metadata, upright, at most 2000 pixels
    const image = await createImageBitmap(new Blob([bytes(data)], {type: art}), {imageOrientation: 'from-image'})
    const k = Math.min(1, 2000 / Math.max(image.width, image.height))
    const canvas = new OffscreenCanvas(Math.round(image.width * k), Math.round(image.height * k)), p = canvas.getContext('2d')
    p.fillStyle = '#fff'; p.fillRect(0, 0, canvas.width, canvas.height); p.drawImage(image, 0, 0, canvas.width, canvas.height)
    const out = new Uint8Array(await (await canvas.convertToBlob({type: 'image/jpeg', quality: 0.9})).arrayBuffer())
    let s = ''
    for (let i = 0; i < out.length; i += 32768) s += String.fromCharCode(...out.subarray(i, i + 32768))
    return btoa(s)
  },
  async eigene_seite({id, inhalt}) {
    shownPages.set(id, {inhalt})
    // Whole on the screen, also on a small or strongly scaled one.
    const {workArea: a} = (await chrome.system.display.getInfo()).find(d => d.isPrimary)
    const width = Math.min(820, a.width), height = Math.min(860, a.height)
    const w = await chrome.windows.create({url: `freigabe.html#${id}`, type: 'popup', width, height, focused: true,
      left: Math.round(a.left + (a.width - width) / 2), top: Math.round(a.top + (a.height - height) / 2)})
    shownPages.get(id).fenster = w.id
    return true
  },
  async eigene_seite_zu({id}) {
    const p = shownPages.get(id); shownPages.delete(id)
    if (p?.fenster) try { await chrome.windows.remove(p.fenster) } catch {}
    return true
  },
}
const bytes = data => Uint8Array.from(atob(data), c => c.charCodeAt(0))

// ---- the line to KiraBridge ----
function send(message) { try { port?.postMessage(message) } catch {} }
async function onMessage(m) {
  if (m.teil !== undefined) { // Chrome takes at most 1 MB at once
    const list = pieces.get(m.id) || []; list[m.teil] = m.text; pieces.set(m.id, list)
    if (m.teil < m.von - 1) return
    pieces.delete(m.id); m = JSON.parse(list.join(''))
  }
  if (m.hallo) { connected = true; for (const id of Object.keys(await all())) ready(Number(id)); return }
  try { send({id: m.id, wert: await OPS[m.op](m.args || {}) }) }
  catch (e) { send({id: m.id, fehler: e.fehler || 'erweiterung', hinweis: e.hinweis || String(e.message || e)}) }
}
async function ready(id) {
  const s = await stateOf(id)
  try { const t = await chrome.tabs.get(id); if (s.an && supported(t.url)) send({ereignis: 'bereit', tab: id, url: t.url}) } catch {}
  paint(id)
}
function connect() {
  if (port) return
  port = chrome.runtime.connectNative('com.landjunge.kirabridge.atlas')
  port.onMessage.addListener(onMessage)
  port.onDisconnect.addListener(async () => {
    void chrome.runtime.lastError; port = null; connected = false; pieces.clear()
    for (const id of Object.keys(await all())) { try { await chrome.tabs.sendMessage(Number(id), {fn: 'stop'}) } catch {} paint(Number(id)) }
  })
}
chrome.runtime.onStartup.addListener(connect)
chrome.runtime.onInstalled.addListener(connect)
chrome.alarms.create('verbinden', {periodInMinutes: 0.5})
chrome.alarms.onAlarm.addListener(connect)
connect()

// ---- events ----
chrome.tabs.onUpdated.addListener(async (id, info) => {
  if (info.status === 'loading') await change(t => { if (t[id]) t[id].pause = false })
  if (info.status === 'complete') await ready(id)
  else if (info.url || info.status) paint(id)
})
chrome.tabs.onActivated.addListener(({tabId}) => paint(tabId))
chrome.tabs.onRemoved.addListener(id => { change(t => { delete t[id] }); working.delete(id); send({ereignis: 'tab_zu', tab: id}) })
chrome.tabs.onReplaced.addListener((now, before) => change(t => { if (t[before]) { t[now] = t[before]; delete t[before] } }).then(() => ready(now)))
chrome.windows.onRemoved.addListener(w => {
  for (const [id, p] of shownPages) if (p.fenster === w) { shownPages.delete(id); send({ereignis: 'seite_zu', seite: id}) }
})
async function toggle(tab) { (await stateOf(tab.id)).an ? await turnOff(tab.id, 'mensch') : await turnOn(tab.id, 'mensch') }
chrome.commands.onCommand.addListener(async (name, tab) => { if (name === 'schalten' && tab) try { await toggle(tab) } catch {} })

chrome.runtime.onMessage.addListener((m, sender, answer) => {
  if (sender.id !== chrome.runtime.id) return
  const own = !!sender.url?.startsWith(chrome.runtime.getURL(''))
  if (!own) { // the strip in a page can turn off and report, never on
    if (m.aus && sender.tab) turnOff(sender.tab.id, 'mensch')
    if (m.pausiert && sender.tab) change(t => { if (t[sender.tab.id]) t[sender.tab.id].pause = true }).then(() => paint(sender.tab.id))
    return
  }
  (async () => {
    if (m.seite) return shownPages.get(m.seite)?.inhalt || null
    if (m.entscheidung) { send({ereignis: 'entscheidung', seite: m.entscheidung, ja: m.ja === true}); return true }
    const [tab] = await chrome.tabs.query({active: true, lastFocusedWindow: true})
    const target = m.tab ? await chrome.tabs.get(m.tab) : tab
    let hinweis = ''
    if ('an' in m) try { m.an ? await turnOn(target.id, 'mensch') : await turnOff(target.id, 'mensch') } catch (e) { hinweis = e.hinweis }
    if ('sprache' in m) await chrome.storage.local.set({sprache: !!m.sprache})
    const s = target ? await status(target) : 'nicht_unterstuetzt'
    return {tab: target?.id, zustand: s, text: LOOK[s][2], an: !!target && (await stateOf(target.id)).an, verbunden: connected, sprache: await voice(), name: SITE.name, hinweis}
  })().then(answer, () => answer(null))
  return true
})
