// The release page. No card can reach it: cards only work in tabs of the site itself.
const id = location.hash.slice(1), $ = n => document.getElementById(n)
chrome.runtime.sendMessage({seite: id}).then(p => {
  if (!p) { $('titel').textContent = 'Nicht mehr gültig'; return }
  document.title = `KiraBridge: ${p.titel}`
  $('stil').textContent = p.stil; $('titel').textContent = p.titel; $('notiz').textContent = p.notiz
  $('inhalt').innerHTML = p.koerper // escaped by KiraBridge; scripts in it would not run
  if (!p.knopf) return
  const make = (name, text, ja) => {
    const b = document.createElement('button'); b.id = name; b.textContent = text
    b.onclick = e => {
      if (!e.isTrusted) return
      document.querySelectorAll('button').forEach(x => { x.disabled = true })
      chrome.runtime.sendMessage({entscheidung: id, ja})
    }
    $('knoepfe').append(b)
  }
  make('ja', p.knopf, true); make('nein', 'Nicht jetzt', false)
})
