import json
import re
import time
import unicodedata
from decimal import Decimal, ROUND_HALF_UP


def key(s):
    return ' '.join(unicodedata.normalize('NFC', str(s or '')).casefold().split())


def unit(s):
    s = key(s)
    for group in ('kg kilo kilos kilogram kilograms', 'g gm gram grams',
                  'l lit litre liter litres liters', 'ml millilitre milliliter',
                  'pcs pc piece pieces nos unit units', 'dozen dz dzn dozens',
                  'packet packets', 'pack packs', 'box boxes'):
        if s in group.split():
            return group.split()[0]
    return s


def rate(row, requested):
    base = unit(row.get('unit'))
    rates = {unit(k): v for k, v in (row.get('unit_rates') or {}).items()}
    rates.setdefault(base, row.get('price'))
    if requested in rates:
        return Decimal(str(rates[requested] or 0))
    for big, small, factor in [('kg','g',1000), ('l','ml',1000), ('dozen','pcs',12)]:
        if {requested, base} == {big, small}:
            p = Decimal(str(rates[base] or 0))
            return p * factor if requested == big else p / factor
    return Decimal(0)


def quote(items, catalog, inquiry=False):
    index = {}
    for uid, row in catalog.items():
        for field in ('name', 'name_marathi', 'name_eng', 'barcode', 'search_key'):
            alias = key(row.get(field))
            if alias:
                index.setdefault(alias, {})[uid] = row
    lines, ids, total = [], [], Decimal(0)
    ready = bool(items)
    for item in items:
        name, qty, u = (key(item.get(k)) for k in ('name','qty','unit'))
        matches = index.get(name, {})
        prefix = f'{name or "?"} — {qty or "?"} {u}'.strip()
        if len(matches) != 1:
            options = matches or {i:r for i,r in catalog.items()
                                  if name and name in key(r.get('name'))}
            hints = ', '.join(str(r['name']) for r in list(options.values())[:3])
            lines.append(prefix + ' • Check name/brand' + (' ('+hints+')' if hints else ''))
            ready = False
            continue
        uid, row = next(iter(matches.items()))
        if inquiry:
            qty, u = qty or '1', u or key(row.get('unit'))
        if not u or not re.fullmatch(r'\d{1,6}(?:\.\d{1,3})?', qty) or Decimal(qty) <= 0:
            lines.append(prefix + ' • Specify quantity and unit')
            ready = False
            continue
        price = rate(row, unit(u))
        if not price.is_finite() or price <= 0:
            lines.append(prefix + ' • No verified rate for this unit')
            ready = False
            continue
        amount = (price * Decimal(qty)).quantize(Decimal('.01'), ROUND_HALF_UP)
        if amount <= 0:
            ready = False
        ids.append(uid)
        lines.append(f"{row['name']} — {qty} {u} = ₹{amount}")
        total += amount
    body = '\n'.join(lines)
    if ready:
        body += f'\nTotal ₹{total}'
    return body, ids if ready else []


def process(db, sender, mid, text, parse, prices, notify, chat):
    now = time.time()
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, ts REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS drafts(phone TEXT PRIMARY KEY, ts REAL, data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, phone TEXT, body TEXT, status TEXT)')
        db.execute('DELETE FROM events WHERE ts < ?', (now-8*86400,))
        db.execute('DELETE FROM drafts WHERE ts < ?', (now-1800,))
        if not db.execute('INSERT OR IGNORE INTO events VALUES (?,?)', (mid,now)).rowcount:
            return
        old = db.execute('SELECT data FROM drafts WHERE phone=?', (sender,)).fetchone()
        db.execute('DELETE FROM drafts WHERE phone=?', (sender,))
    if key(text) in ('no','cancel','नाही','नहीं'):
        return 'Draft cancelled.' if old else 'No pending draft.'
    yes = key(text) in ('yes','confirm','हो','हाँ','हां','haan')
    if yes:
        if not old:
            return 'No pending list. Please resend your list.'
        draft = json.loads(old[0])
        items = draft['items']
        inquiry = False
    else:
        result = parse()
        if result['intent'] == 'chat' and text:
            return chat() + ('\nPrevious draft cleared. Resend the complete list.' if old else '')
        items = result['items']
        inquiry = result['intent'] == 'price' and bool(text)
        if not items or len(items)>40 or result['intent']=='unclear':
            return 'Please send a clearer photo or type the complete list with quantities (up to 40 items).'
    body, ids = prices(items, inquiry)
    if len(body)>3000:
        return 'Please split your list into smaller orders.'
    if inquiry:
        return body + ('\nPrevious draft cleared.' if old else '')
    if not ids:
        return body + '\nPlease resend the complete corrected list. No order placed.'
    data = dict(items=items, body=body, ids=ids)
    if not yes or draft != data:
        with db:
            db.execute('INSERT OR REPLACE INTO drafts VALUES (?,?,?)', (sender,now,json.dumps(data)))
        return ('Prices or items changed.\n' if yes else '') + body + '\nReply YES to order within 30 min, NO to cancel, or resend the full corrected list.'
    with db:
        db.execute('INSERT INTO orders VALUES (?,?,?,?)',(mid,sender,body,'pending'))
    try:
        receipt = notify(sender, body)
    except Exception:
        return 'Your confirmation was recorded but shop notification is unverified. Call 7350614455 before reordering.'
    with db:
        db.execute('UPDATE orders SET status=? WHERE id=?',(receipt,mid))
    return 'Order confirmed.\n' + body
