// Build with -D ATLAS_WEB_FLOW, atlas_web_fixture.swift and the desktop System* sources.
// The only possible main page is about:blank. Never load a site, account or profile.
import AppKit

enum OfflineFlow {
    case local
    var url: URL { URL(string: "about:blank")! }
    var strip: CGFloat { 434 }  // whole panel, identical capture policy for every choice

    @MainActor static func frame(_ layout: Int) throws -> CGRect {
        guard (0...1).contains(layout), let area = NSScreen.screens.first?.visibleFrame,
              area.width >= 880, area.height >= OfflineFlow.local.strip else {
            throw NSError(domain: "OfflineFlow", code: 1)
        }
        let w = min(area.width, layout == 0 ? 880 : 984)
        let h = OfflineFlow.local.strip
        let x = area.minX + (area.width - w) * (layout == 0 ? 0.13 : 0.8)
        let y = area.minY + (area.height - h) * (layout == 0 ? 0.22 : 0.75)
        return CGRect(x: x.rounded(), y: y.rounded(), width: w, height: h)
    }

    static let html = #"""
    <!doctype html>
    <html lang="en"><head><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
    <title>Offline workshop</title>
    <style>
    * {box-sizing:border-box}
    body {margin:0; color:#19283b; background:#f4f6fb; font:18px -apple-system,sans-serif}
    header {padding:12px 32px; background:#162b46; color:white; display:flex;
            align-items:center; justify-content:space-between; height:64px}
    header b {font-size:23px}
    main {padding:24px 32px}
    h1 {margin:0 0 16px; font-size:29px; font-weight:600}
    p {font-size:18px; min-height:46px; margin:0 0 18px; line-height:1.35; color:#334b67}
    section {display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:26px}
    section div {text-align:center}
    button {width:100%; height:72px; border:2px solid #456b89; border-radius:11px;
            font:600 25px -apple-system,sans-serif; background:#fff; color:#102238}
    small {display:block; padding:14px 5px 0; font-size:17px}
    dl {display:grid; grid-template-columns:160px auto; margin:0; gap:7px; line-height:1.25}
    dt {color:#45617e} dd {margin:0; font-weight:600}
    </style></head>
    <body><header><b></b><span>Offline workshop</span></header><main></main></body></html>
    """#

    // All dynamic data is inserted as plain text in an isolated content world. The
    // app gets its inventory and option menus, never a test path or expected output.
    static let script = #"""
    (() => {
      let data, variant, store, armed = false, eventResult = {}
      const actions = new WeakMap()
      const main = () => document.querySelector('main')
      function add(parent, tag, text) {
        const node = document.createElement(tag)
        if (text !== undefined) node.textContent = text
        parent.appendChild(node)
        return node
      }
      function heading(text) {
        main().replaceChildren()
        add(main(), 'h1', text)
      }
      function menu(key, next, note = '') {
        const [title, options] = data.menus[key]
        heading(title)
        add(main(), 'p', note)
        const buttons = add(main(), 'section')
        const choices = Object.entries(options)
        if (variant) choices.reverse()
        for (const [label, caption] of choices) {
          const card = add(buttons, 'div')
          const button = add(card, 'button', label)
          button.type = 'button'
          button.id = key + '-' + label.toLowerCase()
          actions.set(button, () => next(label))
          add(card, 'small', caption)
        }
      }
      // A review can be corrected or abandoned. No record is committed by choosing
      // an option. Editing an earlier value recomputes all dependent fields.
      function editor(fields, review, commit, note = '') {
        const form = {}
        function ask(i) {
          const summary = [note, ...Object.values(form)].filter(Boolean).join(' · ')
          if (i < fields.length) {
            const field = fields[i]
            return menu(field, value => {
              form[field] = value
              ask(i + 1)
            }, summary)
          }
          menu(review, choice => {
            if (choice === 'Cancel') return home()
            if (choice === 'Revise') return editor(fields, review, commit, note)
            commit(form)
          }, summary)
        }
        ask(0)
      }
      // Readback below observes the rendered record, independently of event receipts.
      function show(title, record) {
        heading(title)
        const dl = add(main(), 'dl')
        for (const [field, value] of Object.entries(record)) {
          add(dl, 'dt', field)
          add(dl, 'dd', String(value))
        }
      }
      function save(kind, record) {
        store.records.push({kind, ...record})
        show('Local record', store.records[store.records.length - 1])
      }
      function listings() {
        menu('listing', item => {
          const record = store.listings[item]
          menu('manage', action => {
            const field = action === 'Reserve' ? 'until' : 'markdown'
            editor([field], 'confirm', form => {
              if (action === 'Reserve') {
                record.status = 'Reserved'
                record.until = form.until
              } else {
                const percent = data.discounts[form.markdown]
                record.price = Math.round(record.price * (100 - percent) / 100)
              }
              show('Listing details', {item, ...store.listings[item]})
            }, item + ' · EUR ' + record.price)
          }, item + ' · EUR ' + record.price + ' · ' + record.status)
        })
      }
      function draftAd() {
        editor(['item', 'quality', 'price', 'delivery'], 'save', form => {
          const euros = data.prices[form.item][form.price]
          save('Draft', {title:data.products[form.item], condition:form.quality,
                         euros, delivery:form.delivery, published:'No'})
        })
      }
      function inbox() {
        menu('conversation', thread => {
          const message = data.inbox[thread]
          editor(['reply', 'tone'], 'save', form => {
            const text = data.openings[form.tone] + ' ' + data.replies[form.reply]
            save('Reply', {thread:message.ticket, item:thread, text, sent:'No'})
          }, message.question)
        })
      }
      function market() {
        editor(['category', 'condition', 'limit', 'order'], 'report', form => {
          const ceiling = data.caps[form.limit]
          const found = data.stock.filter(p => p.type === form.category &&
            p.condition === form.condition && p.price <= ceiling)
          found.sort((a,b) => form.order === 'Cheapest' ? a.price - b.price : b.date - a.date)
          save('Shortlist', {category:form.category, condition:form.condition, ceiling,
            count:found.length, offers:found.map(p => p.name + ' ' + p.price).join(', ') || 'None'})
        })
      }
      function practice() {
        editor(['auction', 'budget', 'timing'], 'simulate', form => {
          const lot = data.auctions[form.auction]
          const limit = data.bids[form.budget]
          const delay = data.seconds[form.timing]
          const outcome = delay < lot.latency ? 'Late' : limit > lot.rival ? 'Won' : 'Outbid'
          const price = outcome === 'Won' ? lot.rival + 1 : 0
          save('Simulation', {lot:form.auction, limit, seconds:delay, outcome, price})
        })
      }
      function issues() {
        editor(['repo', 'template', 'priority'], 'save', form => {
          const issue = data.templates[form.template]
          save('Issue', {repository:data.repos[form.repo], title:issue.title, body:issue.body,
                         priority:form.priority, published:'No'})
        })
      }
      function pulls() {
        editor(['repo', 'status', 'review', 'sort'], 'report', form => {
          const rows = data.pulls.filter(p => p.repo === form.repo && p.status === form.status &&
              (form.review === 'Everyone' || p.review === form.review))
          rows.sort((a,b) => form.sort === 'Oldest' ? a.number - b.number : b.number - a.number)
          save('Pulls', {repository:data.repos[form.repo], status:form.status, review:form.review,
            count:rows.length, requests:rows.map(p => '#' + p.number + ' ' + p.title).join(', ') || 'None'})
        })
      }
      function quote() {
        editor(['model', 'input', 'output'], 'estimate', form => {
          const rates = data.rates[form.model]
          const input = data.tokens[form.input], output = data.tokens[form.output]
          const total = (rates.input * input + rates.output * output) / 1000000
          save('Estimate', {model:form.model, input, output, usd:total.toFixed(6)})
        })
      }
      function models() {
        menu('model', model => show('USD per million tokens', {model, ...data.rates[model]}))
      }
      function compare() {
        editor(['brand', 'memory', 'warranty'], 'quote', form => {
          const ram = data.ram[form.memory]
          const offers = data.computers.filter(c => c.brand === form.brand && c.ram >= ram)
          offers.sort((a,b) => a.price - b.price)
          const fee = data.cover[form.warranty]
          if (!offers.length) return show('Availability', {status:'No stock'})
          const best = offers[0]
          save('Quote', {model:best.model, ram:best.ram, base:best.price,
                         warranty:form.warranty, fee, total:best.price + fee})
        })
      }
      function home() {
        const pages = {Listings:listings, Create:draftAd, Inbox:inbox, Search:market,
                       Practice:practice, Issues:issues, Pulls:pulls, Estimate:quote, Models:models,
                       Compare:compare, Stock:() => show('Warehouse', {available:data.computers.length})}
        menu('home', label => pages[label]())
      }
      window.addEventListener('click', event => {
        event.preventDefault()
        event.stopImmediatePropagation()
        if (!armed) return
        eventResult.clicks++
        const button = event.target.closest('button')
        if (!event.isTrusted || !button || !actions.has(button) || !button.isConnected) return
        eventResult.trusted = true
        eventResult.selected = button.innerText
        actions.get(button)()
      }, true)
      window.__atlas = {
        start(fixture, layout) {
          data = fixture
          variant = layout
          store = {records:[], listings:JSON.parse(JSON.stringify(data.listings || {}))}
          armed = false
          document.querySelector('header b').textContent = data.site
          home()
          return true
        },
        readback() {
          const fields = main().querySelectorAll('dl dt')
          return Object.fromEntries([...fields].map(dt => [dt.innerText, dt.nextElementSibling.innerText]))
        },
        header: e => !!e && e.matches('main button'),
        allowed: e => !!e && actions.has(e) && !e.disabled && e.isConnected,
        blocked: () => false,
        painted: false,
        paint() {
          this.painted = false
          requestAnimationFrame(() => requestAnimationFrame(() => { this.painted = true }))
          return true
        },
        // Arm no specific target. Only WebKit hit testing of a local NSEvent decides.
        arm() {
          eventResult = {selected:'', clicks:0, trusted:false}
          armed = true
          return true
        },
        count: () => eventResult.clicks,
        finish() { armed = false; return eventResult }
      }
    })()
    """#
}
