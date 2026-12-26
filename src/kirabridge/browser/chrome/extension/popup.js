const $ = id => document.getElementById(id)
let tab = Number(new URLSearchParams(location.search).get('tab')) || undefined
async function show(message = {}) {
  const s = await chrome.runtime.sendMessage({popup: true, tab, ...message})
  if (!s) return
  tab = s.tab
  $('text').textContent = s.hinweis || s.text + (s.verbunden ? '' : '. KiraBridge ist nicht verbunden.')
  $('schalter').textContent = s.an ? 'Ausschalten' : 'Einschalten'
  $('schalter').setAttribute('aria-checked', s.an)
  $('schalter').disabled = !s.an && s.zustand === 'nicht_unterstuetzt'
  $('sprache').checked = s.sprache
}
$('schalter').onclick = () => show({an: $('schalter').getAttribute('aria-checked') !== 'true'})
$('sprache').onchange = () => show({sprache: $('sprache').checked})
show(); setInterval(show, 800)
