#!/usr/bin/env python3
"""ZNT Modern: optional AlertScript for the ZNT 1.x/monteg-g fork. See README.
Compatible with the standard three-argument ZNT action and documented subset of XML settings.
"""
import argparse, datetime as dt, html, io, json, math, os, re, statistics, sys, time, urllib.parse, zlib
from pathlib import Path
import requests

HERE = Path(__file__).resolve().parent
E = lambda s: html.escape(str(s), quote=True).replace('&#x27;', '&apos;')
ID = re.compile(r'^\d+$')
class Rejected(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(f'Telegram rejected request ({code}): {message}')

def warn(msg): print(msg, file=sys.stderr)
def valid_id(s): return bool(ID.fullmatch(str(s or ''))) and int(s)>0

def parse_message(text):
    import xml.etree.ElementTree as ET
    if not text.lstrip().startswith('<'): return {}, text
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper(): raise ValueError('DTD not allowed')
    try: root = ET.fromstring(text)
    except ET.ParseError: return {}, 'Не удалось прочитать XML-шаблон ZNT. Проверьте шаблон Media Type.'
    if root.tag != 'root': return {}, 'Неизвестный XML-шаблон ZNT.'
    settings = {x.tag: x.text or '' for x in root.findall('settings/*')}
    return settings, root.findtext('body/messages', '')

def options(s, cfg):
    tags = []
    if s.get('eventtagsjson','').lstrip().startswith('['):
        try: tags=[(str(x['tag']),str(x.get('value',''))) for x in json.loads(s['eventtagsjson'])]
        except (ValueError,TypeError,KeyError): tags=[]
    if not tags:
        for t in s.get('eventtags','').split(','):
            k, sep, v = t.strip().partition(':')
            if sep: tags.append((k.strip(),v.strip()))
    commands = [v for k,v in tags if k=='ZNTSettings'] if enabled(s,'zntsettingstag') else []
    period = s.get('graphs_period','default')
    if period=='default': period=cfg.get('period_seconds',86400)
    for cmd in commands:
        if cmd.startswith('period='): period=cmd[7:]
    try: period=max(60,min(int(period),604800))
    except (ValueError,TypeError): period=86400
    mode=cfg.get('mode','both')
    for cmd in commands:
        if cmd.startswith('format='): mode=cmd[7:]
        elif cmd in ('rich','widget','both','classic'): mode=cmd
    if mode not in ('rich','widget','both','classic'): raise ValueError('Invalid mode')
    return tags,commands,period,mode

def enabled(s,k): return str(s.get(k,'true')).lower()=='true'

def links(s,cfg,period):
    base=cfg.get('frontend_url',cfg['zabbix_url']).rstrip('/')+'/'
    def u(page,params): return base+page+'?'+urllib.parse.urlencode(params)
    out=[]
    if enabled(s,'eventlinks') and valid_id(s.get('eventid')) and valid_id(s.get('triggerid')):
        out.append(('Инцидент',u('tr_events.php',{'eventid':s['eventid'],'triggerid':s['triggerid']})))
    if enabled(s,'acklinks') and valid_id(s.get('eventid')):
        out.append(('Подтвердить в Zabbix',u('zabbix.php',{'action':'popup','popup_action':'acknowledge.edit','eventids[0]':s['eventid']})))
    if enabled(s,'hostlinks') and s.get('host'): out.append(('Узел',u('zabbix.php',{'action':'search','search':s['host']})))
    if enabled(s,'graphlinks'):
        for item in item_ids(s): out.append(('График '+item,u('history.php',{'action':'showgraph','itemids[]':item,'from':f'now-{period}s','to':'now'})))
    if enabled(s,'triggerlinks') and s.get('triggerurl','').startswith(('https://','http://')): out.append(('Ссылка триггера',s['triggerurl']))
    return out

def item_ids(s): return list(dict.fromkeys(x for x in s.get('itemid','').split() if valid_id(x)))[:4]

def hashtags(s,tags):
    clean=lambda x: re.sub(r'\W+','_',x).strip('_')
    out=[]
    if enabled(s,'eventtag'):
        out+=['#'+clean(k+'_'+v) for k,v in tags if k not in ('ZNTSettings','ZNTMentions') and clean(k+'_'+v)]
    for key,prefix in [('eventid','eid'),('triggerid','tid'),('hostid','hid'),('actionid','aid'),('itemid','iid')]:
        if enabled(s,key+'tag'):
            out += [f'#{prefix}_{x}' for x in s.get(key,'').split() if valid_id(x)]
    if enabled(s,'zntmentions'):
        out += [x for k,v in tags if k=='ZNTMentions' for x in v.split() if re.fullmatch(r'@[A-Za-z0-9_]{5,32}',x)]
    return ' '.join(dict.fromkeys(out))

class Zabbix:
    def __init__(self,cfg):
        self.url=cfg['zabbix_url'].rstrip('/')+'/api_jsonrpc.php'
        self.session=requests.Session(); self.session.headers.update({'Authorization':'Bearer '+cfg['zabbix_token']})
        self.verify=cfg.get('zabbix_ca',True); self.timeout=(3,6); self.deadline=time.monotonic()+15; self.failed=False
        if self.verify is False: raise ValueError('TLS verification must remain enabled')
    def call(self,method,params):
        remaining=self.deadline-time.monotonic()
        if self.failed or remaining<0.5: raise RuntimeError('Zabbix enrichment time budget exhausted')
        try:
            timeout=(min(self.timeout[0],remaining/2),min(self.timeout[1],remaining/2))
            r=self.session.post(self.url,json={'jsonrpc':'2.0','method':method,'params':params,'id':1},timeout=timeout,verify=self.verify,allow_redirects=False)
            r.raise_for_status(); result=r.json()
        except (requests.RequestException,ValueError):
            self.failed=True; raise RuntimeError('Zabbix API transport error') from None
        if not isinstance(result,dict) or 'error' in result or 'result' not in result: raise RuntimeError(f'Zabbix API error: {method}')
        return result['result']
    def history(self,item,start,end):
        rows=self.call('history.get',{'output':['clock','value'],'history':int(item['value_type']),'itemids':[item['itemid']],'time_from':start,'time_till':end,'sortfield':'clock','sortorder':'DESC','limit':20001})
        points=[]
        for row in reversed(rows[:20000]):
            try:
                x,y=int(row['clock']),float(row['value'])
                if math.isfinite(y): points.append((x,y))
            except (ValueError,TypeError): pass
        return points,len(rows)>20000
    def collect(self,s,period,graphs=True):
        now=int(time.time()); data=empty_data(now,period)
        if valid_id(s.get('triggerid')):
            for days in (1,7):
                try: data['counts'][days]=int(self.call('event.get',{'source':0,'object':0,'objectids':[s['triggerid']],'value':1,'time_from':now-days*86400,'time_till':now,'countOutput':True}))
                except RuntimeError: data['notes'].append(f'Число PROBLEM за {days} дн. недоступно')
        ids=item_ids(s)
        if graphs and not ids and valid_id(s.get('triggerid')):
            try:
                ts=self.call('trigger.get',{'triggerids':[s['triggerid']],'output':['triggerid'],'selectItems':['itemid']})
                ids=[i['itemid'] for t in ts for i in t.get('items',[]) if valid_id(i['itemid'])][:4]
            except RuntimeError: data['notes'].append('Не удалось определить элементы триггера')
        if graphs and ids:
            try: items=self.call('item.get',{'itemids':ids,'output':['itemid','name','units','value_type','key_']})
            except RuntimeError: items=[]; data['notes'].append('Не удалось получить элементы данных')
            for item in items:
                if str(item['value_type']) not in ('0','3'): continue
                try: points,truncated=self.history(item,now-period,now)
                except RuntimeError: data['notes'].append('История недоступна: '+item['name']); continue
                if not points: data['notes'].append('Нет истории: '+item['name']); continue
                data['metrics'].append({'name':item['name'],'units':item['units'],'points':points,'truncated':truncated,'key':item['key_']})
        if graphs and valid_id(s.get('hostid')):
            try:
                items=self.call('item.get',{'hostids':[s['hostid']],'filter':{'key_':'icmpping','status':0},'output':['itemid','name','value_type','key_','delay']})
                if len(items)==1 and str(items[0]['value_type']) in ('0','3'):
                    p,tr=self.history(items[0],now-86400,now)
                    if p and not tr and all(v in (0,1) for _,v in p):
                        data['availability']=availability(p,now-86400,now,items[0].get('delay',''))
                if data['availability'] is None: data['notes'].append('ICMP 24ч: нет однозначной полной истории icmpping')
            except RuntimeError: data['notes'].append('ICMP-история недоступна')
        return data

def empty_data(now,period): return {'metrics':[],'counts':{},'availability':None,'notes':[],'start':now-period,'end':now}

def availability(points,start,end,delay=''):
    """Observed ICMP checks, not SLA. Estimate time coverage only for a simple fixed interval."""
    out={'percent':100*sum(v for _,v in points)/len(points),'samples':len(points),'points':points,'start':start,'end':end,'down':sum(v==0 for _,v in points)}
    m=re.fullmatch(r'(\d+)([smhd]?)',str(delay))
    if m:
        interval=int(m[1])*{'':1,'s':1,'m':60,'h':3600,'d':86400}[m[2]]
        if interval>0:
            covered=up=0
            for i,(t,v) in enumerate(points):
                # Count at most one scheduled interval after each observation. Long gaps remain unknown.
                until=min(t+interval,points[i+1][0] if i+1<len(points) else end,end)
                n=max(0,until-max(t,start)); covered+=n; up+=n*v
            out['coverage']=100*covered/max(1,end-start)
            if covered: out['observed_uptime']=100*up/covered
    return out

def fmt(v): return f'{v:.5g}' 
def stats(m):
    vals=[v for _,v in m['points']]; return [fmt(vals[-1]),fmt(min(vals)),fmt(statistics.mean(vals)),fmt(max(vals))]

def plot(m,data,availability=False):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.dates as md
    fig,ax=plt.subplots(figsize=(8,2.7),dpi=140,facecolor='#111b2b'); ax.set_facecolor('#111b2b')
    p=m['points']; x=[dt.datetime.fromtimestamp(t,dt.timezone.utc) for t,_ in p]; y=[v for _,v in p]
    start,end=data['start'],data['end']; ax.set_xlim(dt.datetime.fromtimestamp(start,dt.timezone.utc),dt.datetime.fromtimestamp(end,dt.timezone.utc))
    if availability:
        # points rather than continuous state; missing observations are not downtime
        ax.scatter(x,y,c=['#36d399' if v else '#fb7185' for v in y],s=12); ax.set_ylim(-.2,1.2); ax.set_yticks([0,1],['DOWN','UP'])
    else:
        # Do not connect across obvious gaps in sampling
        gaps=[b[0]-a[0] for a,b in zip(p,p[1:]) if b[0]>a[0]]; typical=statistics.median(gaps) if gaps else 0
        xx=[]; yy=[]
        for i,(t,v) in enumerate(zip(x,y)):
            if i and typical and (p[i][0]-p[i-1][0])>typical*4: xx.append(t); yy.append(float('nan'))
            xx.append(t); yy.append(v)
        ax.plot(xx,yy,color='#63b3ff',linewidth=1.5,marker='.' if len(p)<40 else None); ax.set_ylabel(m['units'],color='#c4d2e5')
    ax.set_title(m['name'][:100],loc='left',color='#e5edf8',fontsize=12); ax.grid(alpha=.18,color='#94a3b8'); ax.tick_params(colors='#c4d2e5',labelsize=9); ax.xaxis.set_major_formatter(md.DateFormatter('%d.%m %H:%M',tz=dt.timezone.utc)); ax.set_xlabel('UTC · наблюдения',color='#aabbd0',fontsize=8)
    for spine in ax.spines.values(): spine.set_color('#334155')
    fig.tight_layout(); out=io.BytesIO(); fig.savefig(out,format='png',facecolor=fig.get_facecolor()); plt.close(fig); return out.getvalue()

def render_rich(subject,body,s,data,urls,tagtext,images):
    chunks=[f'<h2>{E(subject[:600])}</h2>',f'<p>{E(body[:5000]).replace(chr(10),"<br>")}</p>']
    if data['counts'] or data['availability']:
        rows=[f'<tr><td>PROBLEM за {d} дн.</td><td>{v}</td></tr>' for d,v in data['counts'].items()]
        if data['availability']:
            a=data['availability']; rows.append(f'<tr><td>ICMP 24 ч · успешные проверки</td><td>{a["percent"]:.2f}% · {a["samples"]} проб</td></tr>')
            rows.append(f'<tr><td>Неуспешные проверки</td><td>{a["down"]}</td></tr>')
            if 'coverage' in a:
                rows.append(f'<tr><td>Покрытие наблюдений (оценка)</td><td>{a["coverage"]:.1f}%</td></tr>')
                if 'observed_uptime' in a: rows.append(f'<tr><td>Доступность в наблюдавшееся время (оценка)</td><td>{a["observed_uptime"]:.2f}%</td></tr>')
        chunks.append('<table bordered striped>'+''.join(rows)+'</table>')
    if data['metrics']: chunks.append(f'<p>История: {(data["end"]-data["start"])/3600:g} ч · UTC · среднее по наблюдениям</p>')
    for m in data['metrics']:
        v=stats(m); chunks.append(f'<h3>{E(m["name"][:300])}</h3><table bordered><tr><th>Last</th><th>Min</th><th>Avg</th><th>Max</th></tr><tr>'+''.join('<td>'+E(x+' '+m['units'])+'</td>' for x in v)+'</tr></table>')
        if m['truncated']: chunks.append('<p>История ограничена последними 20 000 значений.</p>')
    media=[]; files={}; figures=[]
    for i,(name,blob) in enumerate(images):
        k=f'graph{i}'; figures.append((name,k)); media.append({'id':k,'media':{'type':'photo','media':'attach://'+k}}); files[k]=(k+'.png',blob,'image/png')
    gallery=s.get('_gallery','figures')
    if len(figures)>1 and gallery in ('slideshow','collage'):
        chunks.append(f'<tg-{gallery}>'+''.join(f'<img src="tg://photo?id={k}"/>' for _,k in figures)+f'<figcaption>{E(" · ".join(n[:100] for n,_ in figures))}</figcaption></tg-{gallery}>')
    else:
        chunks.extend(f'<figure><img src="tg://photo?id={k}"/><figcaption>{E(name[:200])}</figcaption></figure>' for name,k in figures)
    if urls: chunks.append('<p>'+' · '.join(f'<a href="{E(u)}">{E(n)}</a>' for n,u in urls)+'</p>')
    if tagtext: chunks.append(f'<p>{E(tagtext[:2000])}</p>')
    if data['notes']: chunks.append('<details><summary>Технические подробности</summary><p>'+E(('\n'.join(data['notes']))[:4000]).replace('\n','<br>')+'</p></details>')
    return {'html':''.join(chunks),'media':media},files

def render_widget(subject,data):
    # Compact self-contained, no remote resources or external JS.
    card=[f'<h3>{E(subject[:140])}</h3>'];
    if data['counts']: card.append('<p>'+E(' · '.join(f'{d}д: {v} PROBLEM' for d,v in data['counts'].items()))+'</p>')
    a=data['availability']
    if a:
        card.append(f'<p>ICMP 24ч: <b>{a["percent"]:.2f}%</b> ({a["samples"]} проб)</p>')
        bars=[]
        for i in range(24):
            start=a['start']+i*3600; vs=[v for t,v in a['points'] if start<=t<start+3600]
            color=('#334155' if not vs else '#fb7185' if not any(vs) else '#34d399' if all(vs) else '#fbbf24')
            bars.append(f'<rect x="{i*12+4}" y="4" width="10" height="20" rx="2" fill="{color}"/>')
        card.append('<svg viewBox="0 0 300 30" width="100%">'+''.join(bars)+'</svg><p>24 часа · зелёный: UP · красный: DOWN · жёлтый: смешанный · серый: нет данных</p>')
    for m in data['metrics'][:1]:
        p=m['points']; stride=max(1,math.ceil(len(p)/80)); sample=p[::stride]; sample=sample if sample[-1]==p[-1] else sample+[p[-1]]
        ylo=min(v for _,v in p); yhi=max(v for _,v in p); span=yhi-ylo or 1
        start,end=data['start'],data['end']; coords=' '.join(f'{10+280*(t-start)/max(1,end-start):.1f},{100-80*(v-ylo)/span:.1f}' for t,v in sample)
        card.append(f'<p>{E(m["name"][:120])} · <b>{E(stats(m)[0]+" "+m["units"])}</b></p><svg viewBox="0 0 300 120" width="100%"><polyline points="{coords}" fill="none" stroke="#60a5fa" stroke-width="2"/><text x="10" y="12" font-size="10" fill="#aabbd0">{E(fmt(yhi))}</text><text x="10" y="115" font-size="10" fill="#aabbd0">{E(fmt(ylo))}</text></svg><p>Min {stats(m)[1]} · Avg {stats(m)[2]} · Max {stats(m)[3]}</p>')
    doc='<style>body{margin:0;padding:12px;background:#111b2b;color:#e5edf8;font-family:sans-serif;border-radius:12px}h3{margin:0 0 8px}p{margin:6px 0;font-size:13px}</style>'+''.join(card)
    b=doc.encode();
    if len(b)>32768 or len(zlib.compress(b,9))>4096: raise ValueError('Widget exceeds Telegram limits')
    return doc

class Telegram:
    def __init__(self,token,cfg): self.url='https://api.telegram.org/bot'+token+'/'; self.session=requests.Session(); self.timeout=(4,15); self.session.proxies.update(cfg.get('telegram_proxy',{}))
    def call(self,method,payload,files=None):
        try:
            if files:
                form={k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list,bool)) else str(v) for k,v in payload.items()}; r=self.session.post(self.url+method,data=form,files=files,timeout=self.timeout,allow_redirects=False)
            else: r=self.session.post(self.url+method,json=payload,timeout=self.timeout,allow_redirects=False)
            obj=r.json()
        except (requests.RequestException,ValueError): raise RuntimeError('Telegram transport error; delivery uncertain, no automatic duplicate') from None
        if not isinstance(obj,dict): raise RuntimeError('Telegram response invalid; delivery uncertain')
        if not obj.get('ok'): raise Rejected(obj.get('error_code',r.status_code),'API returned an error')
        return obj.get('result',{})

def deliver(tg,chat,subject,body,s,data,urls,tagtext,images,mode,silent):
    common={'chat_id':chat,'disable_notification':silent}
    if ':' in str(chat) and re.fullmatch(r'-?\d+:\d+',str(chat)):
        chat,thread=str(chat).split(':'); common.update(chat_id=chat,message_thread_id=int(thread))
    buttons={'inline_keyboard':[[{'text':n,'url':u}] for n,u in urls[:8]]}
    # Rich message always contains the text and all available PNGs; optional widget is supplementary.
    if mode!='classic':
        rich,files=render_rich(subject,body,s,data,urls,tagtext,images)
        try: result=tg.call('sendRichMessage',{**common,'rich_message':rich},files)
        except Rejected as exc:
            if exc.code not in (400,404): raise
            warn('Rich Message rejected; falling back to classic')
        else:
            if mode in ('widget','both') and re.fullmatch(r'\d+',str(chat)):
                try: tg.call('sendWidget',{**common,'html':render_widget(subject,data),'caption':subject[:500],'disable_notification':True,**({'reply_markup':buttons} if urls else {})})
                except (Rejected,RuntimeError,ValueError): warn('Optional widget failed; primary notification already delivered')
            return result
    # Fallback uses plain text to avoid malformed HTML after truncation; preserve statistics and links.
    summary=[]
    for d,v in data['counts'].items(): summary.append(f'PROBLEM за {d} дн.: {v}')
    a=data['availability']
    if a: summary.append(f'ICMP 24 ч: {a["percent"]:.2f}% успешных проверок ({a["samples"]})')
    for m in data['metrics']:
        v=stats(m); summary.append(f'{m["name"]}: Last {v[0]} | Min {v[1]} | Avg {v[2]} | Max {v[3]} {m["units"]}'+(' (неполная история)' if m['truncated'] else ''))
    txt=(subject[:600]+'\n\n'+body[:1400]+'\n'+'\n'.join(summary)[:1000]+'\n'+tagtext[:350]+'\n'+'\n'.join(data['notes'])[:200])[:3550]
    # Buttons are an enhancement; plain links remain available if Telegram rejects a local URL button.
    payload={**common,'text':txt,**({'reply_markup':buttons} if urls else {})}
    try: result=tg.call('sendMessage',payload)
    except Rejected as exc:
        if exc.code!=400 or not urls: raise
        plain=(txt[:2500]+'\n'+'\n'.join(n+': '+u for n,u in urls))[:3900]
        result=tg.call('sendMessage',{**common,'text':plain,'link_preview_options':{'is_disabled':True}})
    if len(images)>1:
        media=[]; files={}
        for i,(name,blob) in enumerate(images):
            k=f'photo{i}'; files[k]=(k+'.png',blob,'image/png'); media.append({'type':'photo','media':'attach://'+k,'caption':name[:500]})
        try: tg.call('sendMediaGroup',{**common,'media':media,'disable_notification':True},files)
        except (Rejected,RuntimeError): warn('Optional album failed; primary notification already delivered')
    elif images:
        name,blob=images[0]
        try: tg.call('sendPhoto',{**common,'caption':name[:500],'disable_notification':True},{'photo':('graph.png',blob,'image/png')})
        except (Rejected,RuntimeError): warn('Optional PNG failed; primary notification already delivered')
    return result

def demo_data(now,period):
    data=empty_data(now,period)
    pnts=[(now-period+int(i*period/39),20+70*i/39+5*math.sin(i)) for i in range(40)]
    ram=[(x,48+6*math.cos(i/6)) for i,(x,_) in enumerate(pnts)]
    data['metrics']=[{'name':'CPU · DEMO','units':'%','points':pnts,'truncated':False},{'name':'RAM · DEMO','units':'%','points':ram,'truncated':False}]
    data['counts']={1:3,7:9}
    obs=[(now-86400+i*60,0.0 if 1100<=i<1115 else 1.0) for i in range(1440) if not 400<=i<415]
    data['availability']=availability(obs,now-86400,now,'60s')
    return data


def main():
    p=argparse.ArgumentParser(); p.add_argument('chat'); p.add_argument('subject'); p.add_argument('message'); p.add_argument('--config',default=str(HERE/'znt-modern.json')); p.add_argument('--demo',action='store_true'); p.add_argument('--preview',metavar='DIR',help='offline demo, no API or network'); a=p.parse_args()
    if a.preview and not a.demo: raise ValueError('--preview requires --demo (offline)')
    cfg={} if a.preview else json.loads(Path(a.config).read_text()); s,body=parse_message(a.message); tags,commands,period,mode=options(s,cfg)
    if 'no_alert' in commands: return
    for command in commands:
        if command in ('gallery=slideshow','gallery=collage','gallery=figures'): s['_gallery']=command.split('=',1)[1]
    if not re.fullmatch(r'-?\d+(?::\d+)?|@[A-Za-z0-9_]{5,32}',a.chat): raise ValueError('Use numeric Chat ID or public channel @username')
    subject=a.subject
    # Legacy ZNT subject placeholders.
    subject=subject.replace('{PROBLEM}','🔴').replace('{OK}','🟢').replace('{RESOLVED}','🟢')
    graph_on=enabled(s,'graphs') and 'no_graph' not in commands
    now=int(time.time()); data=empty_data(now,period)
    if a.demo:
        body='ДЕМОНСТРАЦИЯ — искусственные данные, не авария Zabbix'; subject='🧪 TEST · CPU'; data=demo_data(now,period)
    elif s:
        try: data=Zabbix(cfg).collect(s,period,graph_on)
        except (RuntimeError,KeyError,ValueError): data['notes'].append('API недоступен; отправлено базовое уведомление')
    images=[]
    if graph_on:
        try:
            for m in data['metrics']: images.append((m['name'],plot(m,data)))
            if data['availability']:
                av=data['availability']; images.append(('ICMP · 24 ч · отдельные наблюдения',plot({'name':'ICMP · 24h','points':av['points']},av,True)))
        except Exception: data['notes'].append('Ошибка построения части графиков'); warn('Graph rendering failed')
    if a.preview:
        d=Path(a.preview); d.mkdir(parents=True,exist_ok=True)
        rich,files=render_rich(subject,body,s,data,[], '#demo',images)
        (d/'rich-message.json').write_text(json.dumps(rich,ensure_ascii=False,indent=2),encoding='utf-8')
        local_html=rich['html']
        for k,(_,blob,_) in files.items():
            (d/(k+'.png')).write_bytes(blob); local_html=local_html.replace('tg://photo?id='+k,k+'.png')
        (d/'rich-message-preview.html').write_text('<meta charset="utf-8"><style>body{font-family:system-ui;max-width:760px;margin:32px auto;padding:16px;background:#f8fafc;color:#17233a}img{max-width:100%}td,th{border:1px solid #cbd5e1;padding:8px}table{border-collapse:collapse;width:100%}figure{margin:16px 0}</style><p><b>Локальный предпросмотр; не скриншот Telegram.</b></p>'+local_html,encoding='utf-8')
        (d/'widget.html').write_text('<meta charset="utf-8">'+render_widget(subject,data),encoding='utf-8')
        print('Offline preview saved'); return
    deliver(Telegram(cfg['telegram_token'],cfg),a.chat,subject,body,s,data,links(s,cfg,period) if s else [],hashtags(s,tags),images,mode,'not_notify' in commands)
    print('Telegram alert delivered')
if __name__=='__main__':
    try: main()
    except Exception as exc:
        # Do not expose tokens or API request URLs in alert logs.
        warn(str(exc) if isinstance(exc,(Rejected,RuntimeError,ValueError)) and not isinstance(exc,json.JSONDecodeError) else 'Configuration or execution error: '+type(exc).__name__); sys.exit(1)
