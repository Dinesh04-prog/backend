"""WhatsApp shopping state. Only server-issued choices can select document IDs."""
import json
from difflib import get_close_matches
import re
import secrets
import time
from decimal import Decimal, ROUND_HALF_UP
from orders import key, rate, unit

ALIASES = ['sugar sakhar साखर शक्कर चीनी', 'rice tandul तांदूळ चावल',
           'oil tel तेल', 'milk dudh दूध', 'salt mith मीठ नमक',
           'pickle loncha लोणचे अचार पिकल', 'atta पीठ आटा', 'dal डाळ दाल',
           'toor tur तूर अरहर', 'amla आमला आवळा']
WORDS = {w: group.split()[0] for group in ALIASES for w in group.split()}


def norm(s):
    s = re.sub(r'([0-9])\s+(?=[a-z])', r'\1', key(s))
    return ' '.join(WORDS.get(w, w) for w in re.split(r'[ ,;/()_-]+', s))


def search(name, rows):
    q = norm(name)
    found = []
    if not q:
        return []
    for uid, row in rows.items():
        names = [norm(row.get(k)) for k in ('name','name_eng','name_marathi','barcode','search_key')]
        hay = ' '.join(names + [norm(row.get('brand')),norm(row.get('net_qty'))])
        if q in names or all((w in hay.split() if any(c.isdigit() for c in w)
                              else w in hay) for w in q.split()):
            found.append((q not in names, len(names[0]), names[0], uid))
    return [v[-1] for v in sorted(found)]


def clean(value):
    return ' '.join(str(value or '').split())


def label(row):
    name = clean(row.get('name') or row.get('name_eng'))
    for field in ('brand','net_qty'):
        extra = clean(row.get(field))
        if extra and key(extra) not in key(name):
            name += ' '+extra
    return name


def amount(row, qty, u):
    if not u or not re.fullmatch(r'\d{1,6}(?:\.\d{1,3})?', qty):
        return
    n = Decimal(qty)
    if n <= 0 or (unit(u) not in ('kg','g','l','ml') and n != int(n)):
        return
    price = rate(row, unit(u))
    if price.is_finite() and price > 0:
        return (price*n).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def prompt(s, stage, body, options=(), title=None):
    s.update(stage=stage, token=secrets.token_hex(8), actions=[])
    if not options:
        return [body]
    result = []
    while len(body)>1000:
        cut = body.rfind('\n', 0, 950)
        cut = cut if cut>0 else 950
        result.append(body[:cut])
        body = body[cut:].strip()
    entries = []
    for i, (action, caption, *description) in enumerate(options):
        s['actions'].append(action)
        entry = {'id':s['token']+'_'+str(i), 'title':clean(caption)[:24 if title else 20]}
        if description:
            entry['description'] = clean(description[0])[:72]
        entries.append(entry)
    action = ({'button':title,'sections':[{'rows':entries}]} if title else
              {'buttons':[{'type':'reply','reply':e} for e in entries]})
    result.append({'type':'list' if title else 'button','body':{'text':body},'action':action})
    return result


def page(s, stage, body, entries, offset, title):
    opts = entries[offset:offset+7]
    if offset:
        opts.append((['page',offset-7],'Previous'))
    if offset+7<len(entries):
        opts.append((['page',offset+7],'More options'))
    opts.append((['back'], 'Back to cart' if stage=='edit' else 'Change search'))
    return prompt(s,stage,body,opts,title)


def choices(s, rows, offset=0):
    item = s['queue'][0]
    ids = search(item['name'],rows)
    if not ids and len(norm(item['name']))>=3:
        # Similar spelling only offers choices. It must never select a product.
        terms={}
        for uid,row in rows.items():
            for field in ('name','name_marathi','name_eng'):
                name=norm(row.get(field))
                for term in [name]+name.split():
                    if term:
                        terms.setdefault(term,[]).append(uid)
        for term in get_close_matches(norm(item['name']),terms,n=3,cutoff=0.74):
            ids.extend(terms[term])
        ids=list(dict.fromkeys(ids))
    if not ids:
        return retry(s)
    entries = []
    for i, uid in enumerate(ids):
        row = rows[uid]
        u = key(row.get('unit'))
        p = amount(row,'1',u)
        desc = (f'₹{p}/{u}' if p else 'Check rate')+' • '+label(row)
        if row.get('barcode'):
            desc = '…'+str(row['barcode'])[-4:]+' • '+desc
        entries.append((['pick',uid], f'{i+1}. '+label(row), desc))
    if len(entries)<=3 and len({e[1][3:][:17] for e in entries})==len(entries):
        body = f"Which {item['name']} did you mean?\n" + '\n'.join(
            f"{i+1}. {label(rows[uid])} • {entries[i][2].split(' • '+label(rows[uid]))[0]}"
            for i,uid in enumerate(ids))
        return prompt(s,'pick',body+'\nTap a product, type its number, or type SKIP.',
                      [(e[0],e[1]) for e in entries])
    return page(s,'pick',f"Which {item['name']} would you like? Check brand and size. Type SKIP to omit.",entries,offset,'Choose product')


def retry(s):
    return prompt(s,'rename',f"Please type a more specific name or barcode for {s['queue'][0]['name']}.",
                  [(['skip'],'Skip item'),(['cancel'],'Cancel')])


def quantity(s, rows):
    item=s['queue'][0]
    row=rows.get(item.get('id'))
    if not row:
        return retry(s)
    base=unit(row.get('unit'))
    example={'kg':'500 g or 2 kg','l':'500 ml or 2 litres','pcs':'2 or 3 pcs'}.get(base,'2 '+base)
    return prompt(s,'qty',f"How much {label(row)} would you like? Please type the quantity, e.g. {example}. Type SKIP to leave this item out.")


def read_qty(text,base):
    word=key(text).strip(' .!?').translate(str.maketrans('०१२३४५६७८९','0123456789'))
    groups={'0.5':'half aadha adha ardha अर्धा आधा 1/2 ½','0.25':'pav paav पाव 1/4 ¼',
            '0.75':'3/4 ¾','1':'one ek एक','1.5':'dedh दीड डेढ़','2':'two don do दोन दो',
            '2.5':'ढाई अडीच','3':'three teen तीन','4':'four char चार','5':'five paanch पाच पांच',
            'kg':'किलो किलोस kgs','g':'ग्रॅम ग्राम gms','l':'लिटर लीटर ltr','ml':'मिली',
            'pcs':'नग पीस'}
    words={w:k for k,group in groups.items() for w in group.split()}
    word=' '.join(words.get(w,w) for w in word.split())
    m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*([^\d\s]*)',word)
    return (m[1],unit(words.get(m[2],m[2]) or base)) if m else ('','')


def propose(s,rows):
    item=s['queue'][0]
    row=rows.get(item.get('id'))
    if not row:
        return retry(s)
    n,u=item['qty'],item['unit']
    val=amount(row,n,u)
    if not val:
        return quantity(s,rows)
    item.update(label=label(row),quoted=str(val))
    return prompt(s,'item',f"Add {label(row)} — {n} {u} for ₹{val} to your list?",
                  [(['accept'],'Yes, add it'),(['changeqty'],'Change quantity'),(['skip'],'No, skip')])


def next_item(s,rows):
    if s['queue']:
        return advance(s,rows)
    if not s['cart']:
        return welcome(s,'Anything else?')
    return prompt(s,'next','What else would you like? Type the next product, send a photo, or review your list.',
                  [(['review'],'Review list'),(['edit'],'Edit list'),(['cancel'],'Cancel')])


def review(s, rows, prefix=''):
    if not s['cart']:
        return welcome(s,'Your cart is empty.')
    lines, total = [], Decimal(0)
    for i,item in enumerate(s['cart']):
        row = rows.get(item['id'])
        cost = amount(row,item['qty'],item['unit']) if row else None
        if not cost:
            s['queue']=[s['cart'].pop(i)]
            return ['This item or rate is no longer available. Please choose again.']+choices(s,rows)
        total += cost
        lines.append(f"{i+1}. {label(row)} — {item['qty']} {item['unit']} = ₹{cost}")
    s['summary']='\n'.join(lines)+f'\nTotal ₹{total}'
    if len(s['summary'])>3000:
        return edit(s,'Please remove some items and split this order.')
    return prompt(s,'review',prefix+'Please check your order\n'+s['summary']+
                  '\nStock subject to shop verification. Confirm within 30 minutes.',
                  [(['confirm'],'Confirm order'),(['edit'],'Edit cart'),(['cancel'],'Cancel')])


def edit(s, body='What would you like to change?', offset=0):
    entries = [(['add'],'Add products')]
    for i,item in enumerate(s['cart']):
        entries.append((['modify',i],f"{i+1}. {item['label']}",f"{item['qty']} {item['unit']} • {item['label']}"))
    return page(s,'edit',body,entries,offset,'Edit items')


def welcome(s, intro='Welcome to Rajendra Gruh Vastu Bhandar!'):
    s.clear()
    s.update(cart=[],queue=[])
    return prompt(s,'home',intro+'\nHow can we help? You can also send a list photo.',
                  [(['add'],'Shop now'),(['price'],'Check price'),(['photo'],'Send list photo')])


def advance(s,rows):
    item=s['queue'][0]
    ids=search(item['name'],rows)
    if len(ids)!=1:
        return choices(s,rows)
    item['id']=ids[0]
    return selected(s,rows)


def selected(s,rows):
    item=s['queue'][0]
    row=rows.get(item['id'])
    if not row:
        return retry(s)
    if not s.get('inquiry'):
        return propose(s,rows)
    n,u=item['qty'] or '1',item['unit'] or key(row.get('unit'))
    cost=amount(row,n,u)
    if not cost:
        return retry(s)
    return prompt(s,'price',f'{label(row)} — {n} {u} = ₹{cost}\nWould you like to buy it?',
                  [(['buy'],'Add to list'),(['skip'],'Next / finish'),(['cancel'],'Cancel')])


def route(s, text, button, parse, catalog, chat):
    word=key(text)
    stage=s.get('stage')
    a=['input']
    if button:
        token,_,index=button.rpartition('_')
        if not token or token!=s.get('token') or not index.isdigit() or int(index)>=len(s['actions']):
            return ['That menu has expired. Use the latest message or type CART.']
        a=s['actions'][int(index)]
    elif word in ('cancel','cancel order'):
        a=['cancel']
    elif word in ('no','नाही','नहीं','nahi','done','बस','bas','checkout','review','finish'):
        if s['queue']:
            if word in ('done','बस','bas','checkout','review','finish'):
                return ['One item is still pending. Type SKIP to leave it out, or CART to see it again.']
            a=['skip']
        elif stage=='review':
            return edit(s,'Your order has not been sent. What should we change?')
        else:
            a=['review']
    elif word.rstrip('!. ') in ('yes','yes please','y','ok','confirm','हो','होय','हाँ','हां','haan','ha','ho'):
        if stage=='item':
            a=['accept']
        elif stage=='price':
            a=['buy']
        elif stage=='review' and word not in ('ok','y'):
            a=['confirm']
        elif stage=='next':
            a=['add']
        else:
            return ['Please choose the product or type its quantity first.']
    elif word=='skip' and s['queue']:
        a=['skip']
    elif word in ('cart','menu','hi','hello','नमस्कार','hey','start'):
        if s['queue']:
            if stage in ('qty','item','price'):
                return quantity(s,catalog()) if stage=='qty' else selected(s,catalog())
            return choices(s,catalog())
        return review(s,catalog()) if s['cart'] else welcome(s)
    op=a[0]
    if op=='review':
        return review(s,catalog()) if s['cart'] else welcome(s,'Your list is empty.')
    if op=='accept':
        item=s['queue'][0]
        rows=catalog()
        row=rows.get(item['id'])
        if not row or label(row)!=item['label'] or str(amount(row,item['qty'],item['unit']))!=item['quoted']:
            return ['The product or price changed. Please check again.']+propose(s,rows)
        s['cart'].append(s['queue'].pop(0))
        return [f"Added {item['label']} — {item['qty']} {item['unit']}."]+next_item(s,rows)
    if op=='changeqty':
        return quantity(s,catalog())
    if op=='cancel':
        return welcome(s,'Order cancelled.')
    if op in ('add','photo','price'):
        s['inquiry']=op=='price'
        return prompt(s,'entry',{'add':'Send a product name, shopping list or photo.',
                       'price':'Which product and pack size would you like a price for?',
                       'photo':'Attach a clear photo of your list here. You can check everything before confirming.'}[op])
    if op=='edit':
        return edit(s)
    if op=='modify':
        s['editing']=a[1]
        return prompt(s,'modify',s['cart'][a[1]]['label'],
                      [(['change'],'Change quantity'),(['remove'],'Remove'),(['back'],'Back')])
    if op in ('remove','change'):
        item=s['cart'].pop(s['editing'])
        if op=='remove':
            return review(s,catalog())
        s['queue']=[item]
        s['inquiry']=False
        return quantity(s,catalog())
    if op=='page':
        return edit(s,offset=a[1]) if stage=='edit' else choices(s,catalog(),a[1])
    if op=='back':
        return retry(s) if stage=='pick' else review(s,catalog())
    if op=='confirm':
        old=s['summary']
        result=review(s,catalog([i['id'] for i in s['cart']]),'Your prices changed. Please check again.\n')
        if s['stage']!='review' or old!=s['summary']:
            return result
        return None
    if op=='skip':
        s['queue'].pop(0)
        if not s['queue'] and not s['cart']:
            return welcome(s,'Anything else?')
        return next_item(s,catalog())
    if op=='reselect':
        return choices(s,catalog())
    if op=='pick':
        s['queue'][0]['id']=a[1]
        return selected(s,catalog())
    if op=='buy':
        s['inquiry']=False
        return quantity(s,catalog())
    if s['queue']:
        if not text:
            return ['Please finish this item first or type SKIP.']
        item=s['queue'][0]
        rows=catalog()
        if stage in ('qty','item'):
            row=rows.get(item['id'])
            if not row:
                return retry(s)
            n,u=read_qty(word,row.get('unit'))
            if not n:
                answer=parse(dict(product=label(row),base_unit=row.get('unit'),stage='quantity'))
                if answer.get('intent')=='quantity' and len(answer.get('items',[]))==1:
                    candidate=answer['items'][0]
                    n,u=read_qty(clean(candidate.get('qty'))+' '+clean(candidate.get('unit')),row.get('unit'))
            if not amount(row,n,u):
                return ['I could not verify that amount.']+quantity(s,rows)
            item.update(qty=n,unit=u)
            return propose(s,rows)
        if stage=='pick' and word.isdecimal() and len(word)<=2:
            picks=[act for act in s['actions'] if act[0]=='pick']
            if 1<=int(word)<=len(picks) and len(s['actions'])<=3:
                item['id']=picks[int(word)-1][1]
                return selected(s,rows)
        old_ids=search(item['name'],rows)
        new_ids=search(text,rows)
        narrowed=[uid for uid in old_ids if uid in new_ids]
        if len(narrowed)==1:
            item['id']=narrowed[0]
            return selected(s,rows)
        item.update(name=clean(text)[:150])
        return choices(s,rows)
    if text and len(word)<130 and not re.search(r'[,&\n]|\band\b',text):
        simple=re.fullmatch(r'(?:(?:can (?:you|u) tell (?:me )?)|(?:what is the ))?(.+?)\s+(?:price|rate|किंमत|भाव)\?*',word)
        prefix=re.fullmatch(r'(?:what is the )?(?:price|rate) of (.+?)\?*',word)
        if simple or prefix:
            return start(s,[dict(name=(simple or prefix)[1])],True,catalog)
        if stage=='entry' and s.get('inquiry'):
            return start(s,[dict(name=text)],True,catalog)
        if stage in ('entry','next') and len(word.split())<=3 and not any(c.isdigit() for c in word) and search(word,catalog()):
            return start(s,[dict(name=text)],False,catalog)
    if text and len(word)<85 and not any(c.isdigit() for c in word) and word in WORDS:
        return start(s,[dict(name=text)],False,catalog)
    result=parse()
    if result['intent']=='chat' and text:
        return [chat()]+(review(s,catalog()) if s['cart'] else welcome(s,'How else can we help?'))
    if result['intent']=='unclear' or not result.get('items'):
        return ['Please send a clearer photo or type the product names and quantities.']
    items=result['items']
    output=start(s,items,bool(text and result['intent']=='price'),catalog)
    if not text and s.get('queue') and s.get('stage') in ('pick','qty','rename','item'):
        preview='I read these items. Please check the names and quantities.\n'
        for i,item in enumerate(items,1):
            line=f"{i}. {clean(item.get('name'))[:100]} — {clean(item.get('qty'))[:12] or '?'} {clean(item.get('unit'))[:12]}\n"
            if len(preview)+len(line)>3800:
                preview+='More items follow in the cart.'
                break
            preview+=line
        return [preview]+output
    return output


def start(s,items,inquiry,catalog):
    if len(items)+len(s['cart'])>40:
        return ['Please split your list into orders of up to 40 items.']
    s['inquiry']=inquiry
    s['queue']=[{k:clean(i.get(k))[:150] for k in ('name','qty','unit')} for i in items]
    return advance(s,catalog())


def handle(db,sender,msg,parse,catalog,chat,notify,send):
    now=time.time()
    mid=msg['id']
    text=msg.get('text',{}).get('body','').strip()
    reply=msg.get('interactive',{})
    button=reply.get(reply.get('type'),{}).get('id')
    if msg['type']=='interactive' and not button:
        return
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, ts REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS carts(phone TEXT PRIMARY KEY, ts REAL, data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, phone TEXT, body TEXT, status TEXT)')
        db.execute('DELETE FROM events WHERE ts < ?', (now-8*86400,))
        db.execute('DELETE FROM carts WHERE ts < ?', (now-1800,))
        if not db.execute('INSERT OR IGNORE INTO events VALUES (?,?)',(mid,now)).rowcount:
            return
        old=db.execute('SELECT data FROM carts WHERE phone=?',(sender,)).fetchone()
    s=json.loads(old[0]) if old else dict(cart=[],queue=[])
    result=route(s,text,button,parse,catalog,chat)
    if result is None:
        with db:
            db.execute('INSERT INTO orders VALUES (?,?,?,?)',(mid,sender,s['summary'],'pending'))
            db.execute('DELETE FROM carts WHERE phone=?',(sender,))
        try:
            receipt=notify(sender,s['summary'])
        except Exception:
            send('Your confirmation was recorded but shop notification is unverified. Call 7350614455 before reordering.')
            return
        with db:
            db.execute('UPDATE orders SET status=? WHERE id=?',(receipt,mid))
        send('Order confirmed. Thank you!\n'+s['summary'])
        return
    if button and isinstance(result[0],str) and result[0].startswith('That menu has expired'):
        send(result[0])
        return
    # Under the sender lock, only enable a newly quoted total after sending it.
    with db:
        db.execute('DELETE FROM carts WHERE phone=?',(sender,))
    for part in result:
        send(part)
    with db:
        db.execute('INSERT INTO carts VALUES (?,?,?)',(sender,now,json.dumps(s)))
