// Test du widget de la carte (core/template/dashboard/cmd.info.string.map.html)
// dans Chromium avec Playwright, sur une Jeedom simulée : l'objet jeedom.cmd est
// remplacé, et mydreameMap.php renvoie la carte fabriquée par make_map.py.
//
// Usage : python3 -I make_map.py /tmp/mapw 0 && node test_widget.js /tmp/mapw [captures]
// Vérifie : barre d'outils visible, chaque mode envoie la bonne commande avec les
// bonnes coordonnées, message si les zones sont anciennes.
const { chromium } = require('playwright')
const fs = require('fs')
const path = require('path')

const dir = process.argv[2]
const shots = process.argv[3]
const template = fs.readFileSync(path.join(__dirname, '../../core/template/dashboard/cmd.info.string.map.html'), 'utf8')
const baseZones = JSON.parse(fs.readFileSync(path.join(dir, 'map.json')))
const png = fs.readFileSync(path.join(dir, 'map.png'))

function page(zones) {
  let tpl = template
  const rep = { '#id#': '42', '#uid#': 'cmd42', '#version#': 'dashboard', '#eqLogic_id#': '7', '#history#': '',
    '#hide_name#': '', '#name_display#': 'Carte', '#value#': '1700000000', '#state#': '1700000000',
    '#valueDate#': '', '#collectDate#': '', '#alertLevel#': '', '#unite#': '' }
  for (const [k, v] of Object.entries(rep)) tpl = tpl.split(k).join(v)
  tpl = tpl.replace(/\{\{(.*?)\}\}/g, '$1') // traduction Jeedom : texte français inchangé
  return `<html><head><meta charset="utf-8"></head><body style="background:#fff;width:520px;font-family:sans-serif"><script>
window.executed = []
var jeedom = { cmd: { fns: {}, addUpdateFunction(id, f) { this.fns[id] = f },
  refreshValue(a) { a.forEach(o => this.fns[o.cmd_id] && this.fns[o.cmd_id](o)) },
  execute(o) { window.executed.push({ id: o.id, message: o.value.message }); o.success && o.success() } } }
var jeedomUtils = { showAlert() {} }
</script>${tpl}</body></html>`
}

let failures = 0
function check(label, ok, detail) {
  console.log((ok ? 'OK    ' : 'ÉCHEC ') + label + (detail ? ' : ' + detail : ''))
  if (!ok) failures++
}

async function open(browser, zones) {
  const p = await browser.newPage({ viewport: { width: 560, height: 700 } })
  p.on('pageerror', e => check('aucune erreur JavaScript', false, e.message))
  p.on('dialog', d => d.type() == 'prompt' ? d.accept('Bureau') : d.accept())
  await p.route('**/mydreameMap.php**', r => r.request().url().includes('format=json')
    ? r.fulfill({ contentType: 'application/json', body: JSON.stringify(zones) })
    : r.fulfill({ contentType: 'image/png', body: png }))
  await p.route('http://jeedom.test/', r => r.fulfill({ contentType: 'text/html', body: page(zones) }))
  await p.goto('http://jeedom.test/')
  await p.waitForTimeout(400)
  return p
}

;(async () => {
  const browser = await chromium.launch()
  const zones = Object.assign({}, baseZones, { rooms: { 1: 'Séjour', 2: 'Cuisine', 3: 'Chambre 2' },
    clean_rooms_id: 1, clean_zones_id: 2, go_to_id: 3, map_edit_id: 4 })
  const p = await open(browser, zones)
  const box = await (await p.$('.mydreameMap')).boundingBox()
  const at = (fx, fy) => [box.x + box.width * fx, box.y + box.height * fy]
  const click = async (fx, fy) => { const [x, y] = at(fx, fy); await p.mouse.click(x, y) }
  const drag = async (a, b, c, d) => {
    const [x0, y0] = at(a, b), [x1, y1] = at(c, d)
    await p.mouse.move(x0, y0); await p.mouse.down(); await p.mouse.move((x0 + x1) / 2, (y0 + y1) / 2); await p.mouse.move(x1, y1); await p.mouse.up()
  }
  const last = async () => (await p.evaluate(() => window.executed)).slice(-1)[0] || {}
  const shot = async name => shots && await p.screenshot({ path: path.join(shots, name + '.png') })

  check('barre d\'outils visible', await p.isVisible('.mydreameTools'))
  check('liste Édition visible', await p.isVisible('.mydreameEdit'))
  check('pas de message « relire la carte »', !(await p.isVisible('.mydreameStale')))
  await shot('1-outils')

  // Pièces : Séjour (gauche) puis Cuisine (bas droite ; pièce 2 = y < 40, donc en bas à l'écran)
  await click(0.2, 0.5); await click(0.7, 0.75)
  check('pièces sélectionnées affichées', (await p.textContent('.mydreameSelNames')) == 'Séjour, Cuisine')
  await shot('2-pieces')
  await p.click('.mydreameGo')
  let e = await last()
  check('Nettoyer la sélection -> clean_rooms « 1,2 »', e.id == 1 && e.message == '1,2', JSON.stringify(e))

  // Zone : rectangle dans le Séjour
  await p.click('.mydreameMode[data-mode=zone]')
  await drag(0.08, 0.2, 0.3, 0.4)
  await shot('3-zone')
  await p.click('.mydreameGo')
  e = await last()
  let z = JSON.parse(e.message || '[]')[0] || []
  check('Nettoyer les zones -> clean_zones dans le Séjour (x < -500)', e.id == 2 && z.length == 4 && z[0] < -500 && z[2] < -500, JSON.stringify(e))

  // Point : centre de la carte ≈ (0, 0) mm
  await p.click('.mydreameMode[data-mode=point]')
  await click(0.5, 0.5)
  await p.click('.mydreameGo')
  e = await last()
  let pt = (e.message || '').split(',').map(Number)
  check('Aller à ce point -> go_to près de (0, 0)', e.id == 3 && Math.abs(pt[0]) < 100 && Math.abs(pt[1]) < 100, JSON.stringify(e))

  // Édition
  await p.selectOption('.mydreameEdit', 'rename'); await click(0.2, 0.5)
  e = await last()
  check('Renommer -> map_edit rename pièce 1', e.id == 4 && e.message == '{"op":"rename","room":1,"name":"Bureau"}', JSON.stringify(e))
  await p.selectOption('.mydreameEdit', 'merge'); await click(0.7, 0.25); await click(0.7, 0.75)
  await shot('4-fusion')
  await p.click('.mydreameGo')
  e = await last()
  check('Fusionner -> map_edit merge [3,2]', e.message == '{"op":"merge","rooms":[3,2]}', JSON.stringify(e))
  await p.selectOption('.mydreameEdit', 'split'); await drag(0.55, 0.25, 0.85, 0.25)
  e = await last()
  check('Découper -> map_edit split pièce 3', JSON.parse(e.message).op == 'split' && JSON.parse(e.message).room == 3, JSON.stringify(e))
  for (const op of ['add_no_go', 'add_no_mop', 'add_wall']) {
    await p.selectOption('.mydreameEdit', op); await drag(0.1, 0.1, 0.3, 0.3)
    e = await last()
    const m = JSON.parse(e.message)
    check(`Édition ${op} -> map_edit avec 4 coordonnées`, m.op == op && m.coords.length == 4, JSON.stringify(e))
  }
  await p.selectOption('.mydreameEdit', 'clear_virtual')
  e = await last()
  check('Supprimer zones et murs -> map_edit clear_virtual', e.message == '{"op":"clear_virtual"}', JSON.stringify(e))
  await p.close()

  // Fichier de zones d'une ancienne version (sans « transform ») : outils visibles + message
  const old = Object.assign({}, zones); delete old.transform
  const p2 = await open(browser, old)
  check('ancienne carte : barre d\'outils visible', await p2.isVisible('.mydreameTools'))
  check('ancienne carte : message « relire la carte »', await p2.isVisible('.mydreameStale'))
  if (shots) await p2.screenshot({ path: path.join(shots, '5-ancienne-carte.png') })
  await p2.close()

  await browser.close()
  console.log(failures ? `${failures} échec(s)` : 'Tous les tests sont passés')
  process.exit(failures ? 1 : 0)
})()
