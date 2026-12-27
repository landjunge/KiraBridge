# ruff: noqa: E501 - the page source stays in one piece
"""A small made-up classifieds site for the browser tests: form, own ads, messages, search.

Only its structure resembles such sites; every ad and every person is invented. It counts what
was really submitted, so a test sees a double or an unreleased submission.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

STYLE = "<style>body{font:15px sans-serif;margin:20px}.x{position:absolute;opacity:0;width:1px;height:1px}label{display:block;margin-top:10px}li{margin:14px 0;border:1px solid #ccc;padding:8px;list-style:none}.menu{border:1px solid #888;padding:6px}</style>"
CONSENT = """<dialog id=cookies><p>Cookies</p><button onclick="document.cookie='ok=1;path=/';this.closest('dialog').close()">Alle akzeptieren</button>
<button onclick="document.cookie='ok=1;path=/';this.closest('dialog').close()">Alle ablehnen</button></dialog><script>if(!document.cookie.includes('ok=1'))cookies.showModal()</script>"""
NAV = "<nav><a href=/>Start</a> <a href=/p-anzeige-aufgeben.html>Anzeige aufgeben</a> <a href=/m-meine-anzeigen.html>Meine Anzeigen</a></nav>"

FORM = """<main><h1>Anzeige aufgeben</h1><div role=alert id=meldung></div>
<fieldset><legend>Anzeigentyp</legend><label><input type=radio name=typ value=O checked> Ich biete</label><label><input type=radio name=typ value=W> Ich suche</label></fieldset>
<label for=t>Titel</label><input id=t name=titel maxlength=65 required>
<div><label id=kl>Kategorie</label><button type=button id=k aria-labelledby="kl kv"><span id=kv>Bitte wählen</span></button><div id=km></div></div>
<div id=dyn></div>
%(price)s
<label for=b>Beschreibung</label><textarea id=b name=beschreibung maxlength=4000></textarea>
<fieldset><legend>Versand</legend><label><input class=x type=radio name=v value=1> Versand möglich</label><label><input class=x type=radio name=v value=0> Nur Abholung</label></fieldset>
<label for=z>PLZ</label><input id=z name=plz inputmode=numeric><label for=o>Ort</label><select id=o name=ort><option>Bitte PLZ eingeben</option></select>
<button type=button onclick="document.querySelector('#fi').click()">Bilder hinzufügen</button><input class=x id=fi type=file multiple accept="image/*" aria-label="Bilder"><ul id=bilder></ul>
<div style="height:900px"></div>
<button type=button id=vorschau>Vorschau</button> <button type=button id=ab>%(button)s</button></main>
<script>
const tree={'Elektronik':['Audio & Hifi','Foto'],'Haus & Garten':['Dekoration','Möbel']}, ad=%(ad)s, el=i=>document.getElementById(i)
let kat=ad.kategorie||'', zustand=ad.zustand||'', bilder=[], fertig=false
function menu(host,names,pick){host.innerHTML='<div class=menu role=listbox></div>';for(const n of names){const d=document.createElement('div');d.setAttribute('role','option');d.tabIndex=0;d.textContent=n;d.onclick=()=>pick(n);host.firstChild.append(d)}}
function felder(){ // drawn anew by the category, as such forms do
 el('dyn').innerHTML=kat?'<label id=zl>Zustand</label><button type=button id=zu aria-labelledby="zl zv" role=combobox><span id=zv></span></button><div id=zm></div>':''
 if(kat){el('zv').textContent=zustand||'Bitte wählen';el('zu').onclick=()=>menu(el('zm'),['Neu','Sehr Gut','Gut','In Ordnung','Defekt'],n=>{zustand=n;setTimeout(felder,120)})}}
el('k').onclick=()=>menu(el('km'),Object.keys(tree),top=>menu(el('km'),tree[top],sub=>{el('km').innerHTML='<button type=button>Weiter</button>';el('km').firstChild.onclick=()=>{kat=sub;el('kv').textContent=sub;el('km').innerHTML='';felder()}}))
const orte=el('z').onchange=()=>setTimeout(()=>{el('o').innerHTML='<option>Köln Altstadt</option><option>Köln Deutz</option>'},150)
el('fi').onchange=e=>{for(const f of e.target.files){const r=new FileReader();r.onload=()=>{bilder.push(r.result);const l=document.createElement('li');l.innerHTML='<img width=60><button type=button>Bild entfernen</button>';l.querySelector('img').src=r.result;el('bilder').append(l)};r.readAsDataURL(f)}e.target.value=''}
if(kat)el('kv').textContent=kat; felder(); for(const [i,k] of [['t','titel'],['b','beschreibung'],['z','plz']])if(ad[k])el(i).value=ad[k]
if(ad.plz)orte(); if(ad.preis)document.querySelector('[name=preis]').value=ad.preis
if(ad.versand)for(const r of document.querySelectorAll('[name=v]'))r.checked=r.value===(ad.versand==='Versand möglich'?'1':'0')
document.querySelector('[name=preis]').onblur=e=>{const d=e.target.value.replace(/\\D/g,'');e.target.value=d.replace(/\\B(?=(\\d{3})+$)/g,'.')}
el('ab').onclick=async()=>{const q=n=>document.querySelector('[name='+n+']'), radio=n=>document.querySelector('[name='+n+']:checked')
 const daten={nummer:ad.nummer,titel:el('t').value,beschreibung:el('b').value,preis:q('preis').value,preisart:q('preisart').localName==='select'?q('preisart').value:radio('preisart')?.value,plz:el('z').value,ort:el('o').value,kategorie:kat,zustand,versand:radio('v')?.value==='1'?'Versand möglich':'Nur Abholung',typ:radio('typ').value,bilder}
 const a=await(await fetch('/senden',{method:'POST',body:JSON.stringify(daten)})).json()
 if(a.fehler){el('meldung').textContent=a.fehler;el('t').setAttribute('aria-invalid','true');return}
 if(a.stumm)return
 fertig=true
 location.href='/p-anzeige-bestaetigung.html?adId='+a.nummer}
</script>"""
PRICE_A = "<label for=p>Preis</label><input id=p name=preis inputmode=numeric><label for=pa>Preistyp</label><select id=pa name=preisart><option>Festpreis</option><option>VB</option><option>Zu verschenken</option></select>"
# As met on a real site: the category on a page of its own, a dialog for the condition, a drawn
# menu for the kind of price, shipping preset, a question on payment and extras that cost money.
PRICE_C = """<label for=p>Preis* Erforderlich</label><input id=p name=preis><select name=preisart hidden><option>Festpreis</option><option>VB</option><option>Zu verschenken</option></select>
<span id=pl>Preistyp</span><button type=button id=pb role=combobox aria-labelledby="pw pl"><span id=pw>Festpreis</span></button><div id=pm></div>
<fieldset><legend>Direkt kaufen</legend><label><input type=radio name=dk> Ja, ich möchte die Vorteile von “Direkt kaufen” nutzen</label><label><input type=radio name=dk id=dn> Nein, “Direkt kaufen” nicht nutzen</label></fieldset>
<button type=button id=vm hidden>Versandmethoden auswählen Paket 5,90 €</button><label><input type=checkbox id=hl> Highlight bis 2x mehr Sichtbarkeit</label>"""
CATEGORIES = """<main><h1>Wähle deine Kategorie</h1><ul id=k1></ul><ul id=k2></ul><ul id=k3></ul><div id=w></div></main><script>
const baum={'80':['Haus & Garten',1],'161':['Elektronik',1],'80/246':['Dekoration',1],'80/82':['Uhren (Wand/Tisch)'],'80/246/vasen':['Vasen'],'80/246/dekoration':['Dekoration'],'161/172':['Audio & Hifi'],'161/173':['Foto']}
function zeigen(){const p=(location.hash.match(/path=([^&]+)/)||[])[1]||'',t=p?p.split('/'):[]
 for(let i=0;i<3;i++){const o=t.slice(0,i).join('/');document.getElementById('k'+(i+1)).innerHTML=i>t.length?'':Object.entries(baum).filter(([k])=>k.split('/').length===i+1&&(k.split('/').slice(0,-1).join('/')===o)).map(([k,v])=>`<li><a href="#?path=${k}&isParent=${v[1]?true:undefined}">${v[0]}</a></li>`).join('')}
 w.innerHTML='';if(p&&!baum[p][1])setTimeout(()=>{w.innerHTML='<button>Weiter</button>';w.firstChild.onclick=()=>{sessionStorage.kat=baum[p][0];location.href='/p-anzeige-aufgeben-schritt2.html'}},200)}
onhashchange=()=>setTimeout(zeigen,150);zeigen()</script>"""
FORM_C = """<script>
el('t').labels[0].textContent='Titel* Erforderlich'
{const a=document.createElement('a');a.href='#';a.textContent=sessionStorage.kat?'Kategorie ändern':'Wähle deine Kategorie';a.onclick=()=>{location.href='/p-anzeige-aufgeben.html'};el('k').parentElement.replaceWith(a)}
kat=sessionStorage.kat||'';delete sessionStorage.kat
addEventListener('beforeunload',e=>{if(el('t').value&&!fertig){e.preventDefault();e.returnValue='x'}})
el('pb').onclick=()=>menu(el('pm'),['Festpreis','VB','Zu verschenken'],n=>{el('pm').innerHTML='';setTimeout(()=>{el('pw').textContent=n;document.querySelector('[name=preisart]').value=n},1200)})
document.querySelector('[name=v][value="1"]').checked=true;el('vm').hidden=false
for(const r of document.querySelectorAll('[name=v]'))r.onchange=()=>{el('vm').hidden=r.value!=='1'}
felder=()=>{el('dyn').innerHTML=kat?`<button type=button id=zu>Zustand auswählen ${zustand||'Bitte wählen'}</button>`:'';if(kat)el('zu').onclick=()=>{const d=document.createElement('dialog')
 d.innerHTML='<button>Schließen</button><fieldset><legend>Zustand</legend>'+['Neu','Sehr Gut','Gut','In Ordnung','Defekt'].map(n=>`<label><input type=radio name=zz value="${n}"> ${n}</label>`).join('')+'</fieldset><button>Abbrechen</button><button>Bestätigen</button>'
 document.body.append(d);setTimeout(()=>d.showModal(),1200);d.lastChild.onclick=()=>{zustand=d.querySelector(':checked').value;d.remove();felder()}}}
felder()</script>"""
PRICE_B = (
    "<div><label for=p>Preis in Euro</label><input id=p name=preis></div><fieldset><legend>Preisart</legend>"
    + "".join(
        f"<label><input class=x type=radio name=preisart value='{v}'> {v}</label>"
        for v in ("Festpreis", "VB", "Zu verschenken")
    )
    + "</fieldset>"
)


class Site:
    def __init__(self):
        self.variant, self.logged_in, self.blocked = "a", True, False
        self.reject = self.silent = ""
        self.sent, self.messages_sent, self.actions, self.visits = [], [], [], []
        self.ads = {
            "300001": {
                "titel": "Regal Eiche",
                "preis": "80",
                "zustand": "Aktiv",
                "bis": "10.01.2027",
            },
            "300002": {
                "titel": "Lampe Messing",
                "preis": "35",
                "zustand": "Aktiv",
                "bis": "12.01.2027",
            },
        }
        self.chat = [("Mia", "Hallo, ist das Regal noch da?")]
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, kind="text/html; charset=utf-8"):
                data = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                # A strict policy, like real sites have: the overlay must work in spite of it.
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src * data: blob:; connect-src 'self'",
                )
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                site.visits.append(self.path)
                self.reply(site.page(self.path))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or "{}")
                self.reply(json.dumps(site.post(self.path, body)), "application/json")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, body):
        if path == "/senden":
            if self.reject:
                return {"fehler": self.reject}
            self.sent.append(body)
            if self.silent:
                return {"stumm": True}
            number = body.get("nummer") or str(300100 + len(self.sent))
            old = self.ads.get(number, {})
            self.ads[number] = {
                **old,
                **{k: v for k, v in body.items() if k != "bilder"},
                "zustand": "Aktiv",
                "stand": body["zustand"],
                "bis": old.get("bis", "24.02.2027"),
            }
            return {"nummer": number}
        if path == "/tun":
            self.actions.append((body["was"], body["nummer"]))
            ad = self.ads[body["nummer"]]
            if body["was"] == "loeschen":
                del self.ads[body["nummer"]]
            elif body["was"] == "verlaengern":
                ad["bis"] = "10.03.2027"
            else:
                ad["zustand"] = "Aktiv" if ad["zustand"] == "Reserviert" else "Reserviert"
        if path == "/nachricht":
            self.messages_sent.append(body["text"])
            self.chat.append(("Du", body["text"]))
        return {"ok": True}

    def page(self, path):
        parts = urlsplit(path)
        head = f"<!doctype html><html lang=de><meta charset=utf-8><title>%s</title>{STYLE}{NAV}"
        if self.blocked:
            return "<!doctype html><title>Zugriff</title><h1>Dein IP-Bereich ist vorübergehend gesperrt</h1><div role=alert>Bist du ein Mensch? Captcha</div>"
        if not self.logged_in and parts.path != "/":
            return (
                head % "Einloggen"
                + "<main><label>E-Mail <input type=email></label><label>Passwort <input type=password></label><button>Einloggen</button></main>"
            )
        second = parts.path == "/p-anzeige-aufgeben-schritt2.html"
        if self.variant == "c" and parts.path == "/p-anzeige-aufgeben.html" and not parts.query:
            return head % "Kategorie auswählen" + CONSENT + CATEGORIES
        if parts.path == "/p-anzeige-aufgeben.html" or second:
            number = parse_qs(parts.query).get("adId", [""])[0]
            ad = {**self.ads[number], "nummer": number} if number else {}
            ad["zustand"] = ad.get("stand", "")
            return (
                head % "Anzeige aufgeben"
                + CONSENT
                + FORM
                % {
                    "price": {"a": PRICE_A, "b": PRICE_B, "c": PRICE_C}[self.variant],
                    "ad": json.dumps(ad),
                    "button": "Änderungen speichern" if number else "Anzeige aufgeben",
                }
                + (FORM_C if self.variant == "c" else "")
            )
        if parts.path == "/p-anzeige-bestaetigung.html":
            return (
                head % "Fertig"
                + "<main><h1>Deine Anzeige wurde aufgegeben und wird geprüft.</h1></main>"
            )
        if parts.path == "/m-meine-anzeigen.html":
            rows = "".join(
                f"<li data-adid={n}><h2><a href=/s-anzeige/x/{n}-1>{a['titel']}</a></h2><p>{a['preis']} € VB</p><p>{a['zustand']}</p><p>Endet am {a['bis']}</p>"
                f"<a href='/p-anzeige-aufgeben.html?adId={n}'>Bearbeiten</a> <button onclick=\"tun('reservieren','{n}')\">{'Reservierung aufheben' if a['zustand'] == 'Reserviert' else 'Reservieren'}</button>"
                f"<button onclick=\"tun('verlaengern','{n}')\">Verlängern</button><button onclick=\"mehr(this,'{n}')\">Mehr</button></li>"
                for n, a in self.ads.items()
            )
            return (
                head % "Meine Anzeigen"
                + f"<main><h1>Meine Anzeigen</h1><ul>{rows}</ul></main>"
                + """<script>
async function tun(was,nummer){await fetch('/tun',{method:'POST',body:JSON.stringify({was,nummer})});location.reload()}
function mehr(b,n){const d=document.createElement('div');d.innerHTML='<button>Löschen</button>';b.after(d);d.firstChild.onclick=()=>{const x=document.createElement('dialog');x.innerHTML='<p>Wirklich?</p><button>Abbrechen</button><button>Anzeige löschen</button>';document.body.append(x);x.showModal();x.lastChild.onclick=()=>tun('loeschen',n)}}</script>"""
            )
        if parts.path == "/m-nachrichten.html":
            return (
                head % "Nachrichten"
                + "<main><ul><li><h3>Mia zu Regal Eiche</h3><p>Hallo, ist das Regal noch da?</p><p>Ungelesen</p><a href=/m-nachrichten.html/1>Öffnen</a></li></ul></main>"
            )
        if parts.path.startswith("/m-nachrichten.html/"):
            said = "".join(f"<p><b>{who}</b> {text}</p>" for who, text in self.chat)
            return (
                head % "Mia zu Regal Eiche"
                + f"<main><div id=v>{said}</div><textarea aria-label='Nachricht schreiben' id=n></textarea><button id=s>Senden</button></main>"
                + "<script>s.onclick=async()=>{const text=n.value;await fetch('/nachricht',{method:'POST',body:JSON.stringify({text})});v.insertAdjacentHTML('beforeend','<p></p>');v.lastChild.textContent='Du '+text;n.value=''}</script>"
            )
        if parts.path.startswith("/s"):
            ads = "".join(
                f"<article data-adid=40000{i}><a href=/s-anzeige/fremd-{i}/40000{i}-1>Fremde Anzeige {i}</a><button>Merken</button></article>"
                for i in range(5)
            )
            return (
                head % "Suche"
                + f"<main><input aria-label=Suchbegriff><button>Finden</button><button>Suchauftrag speichern</button>{ads}</main>"
            )
        return head % "Start" + "<main><h1>Start</h1><button>Finden</button></main>"
