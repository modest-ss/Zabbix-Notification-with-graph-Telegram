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

def event_info(s):
    """Discovery and autoregistration are observations, not trigger problems."""
    source=s.get('eventsource','')
    if source not in ('1','2','3','4'): return None
    def value(key):
        v=s.get(key,'').strip()
        return '' if not v or v in ('*UNKNOWN*','UNKNOWN','-') or re.fullmatch(r'\{[^{}]+\}',v) else v[:(2000 if key in ('item_error','trigger_error','lld_error','rootcause','description') else 500)]
    if source=='1':
        fields=[('IP','ip'),('DNS','dns'),('Статус устройства','device_status'),('Время в статусе','device_uptime'),('Сервис','service'),('Порт','port'),('Статус сервиса','service_status'),('Время сервиса в статусе','service_uptime'),('Правило обнаружения','rule')]
        if s.get('eventobject')=='1': fields=fields[:4]+fields[8:]
        status=value('service_status') if s.get('eventobject')=='2' else value('device_status')
        title='Сетевое обнаружение'; label='DISCOVERY'; accent=TEAL; tag='#discovery'
        if status=='DOWN': accent=DOWN
        elif status=='UP': accent=UP
    elif source=='3':
        kind=s.get('eventobject','')
        phase=s.get('phase','problem')
        label='INTERNAL RECOVERY' if phase=='recovery' else 'INTERNAL PROBLEM'
        accent=UP if phase=='recovery' else ORANGE
        tag='#internal #internal_recovery' if phase=='recovery' else '#internal #internal_problem'
        title='Внутренняя проблема Zabbix' if phase!='recovery' else 'Внутреннее восстановление Zabbix'
        fields=[('Узел','host'),('IP','ip'),('Событие','eventname')]
        if kind=='4':
            title+=' · Item'; tag+=' #item'
            fields += [('Элемент данных','item_name'),('Ключ','item_key'),('Состояние','item_state'),('Причина ошибки','item_error')]
        elif kind=='0':
            title+=' · Trigger'; tag+=' #trigger'
            fields += [('Триггер','trigger_name'),('Состояние','trigger_state'),('Причина ошибки','trigger_error')]
        elif kind=='5':
            title+=' · LLD'; tag+=' #lld'
            fields += [('Правило LLD','lld_name'),('Ключ LLD','lld_key'),('Состояние','lld_state'),('Причина ошибки','lld_error')]
        else:
            fields += [('Тип объекта','eventobject')]
        if phase=='recovery':
            fields += [('Дата восстановления','recovery_date'),('Время восстановления','recovery_time'),('Длительность','duration'),('ID восстановления','recoveryid')]
    elif source=='4':
        phase=s.get('phase','problem')
        title,label,accent,tag={
            'recovery':('Сервис восстановлен','SERVICE RECOVERY',UP,'#service #service_recovery'),
            'update':('Изменение состояния сервиса','SERVICE UPDATE',BLUE,'#service #service_update'),
        }.get(phase,('Проблема сервиса','SERVICE PROBLEM',DOWN,'#service #service_problem'))
        fields=[('Сервис','service_name'),('ID сервиса','serviceid'),('Событие','eventname'),('Статус события','eventstatus'),('Важность события','severity')]
        if phase=='recovery':
            fields += [('Дата восстановления','recovery_date'),('Время восстановления','recovery_time'),('Длительность','duration'),('ID восстановления','recoveryid')]
        elif phase=='update':
            fields += [('Новое состояние','update_status'),('Новая важность','update_severity'),('Дата изменения','update_date'),('Время изменения','update_time')]
        fields += [('Первопричины','rootcause'),('Описание','description')]
    else:
        fields=[('Узел','host'),('IP','ip'),('Порт агента','port'),('Метаданные','metadata')]
        title='Авторегистрация агента'; label='AUTOREGISTRATION'; accent=VIOLET; tag='#autoregistration'
    fields += [('Прокси','proxy'),('Действие','action'),('Дата','date'),('Время','time'),('ID события','eventid')]
    return {'title':title,'label':label,'accent':accent,'tag':tag,'rows':[(n,value(k)) for n,k in fields if value(k)]}

def links(s,cfg,period):
    base=cfg.get('frontend_url',cfg['zabbix_url']).rstrip('/')+'/'
    def u(page,params): return base+page+'?'+urllib.parse.urlencode(params)
    out=[]
    if s.get('eventsource')=='1': return [('Результаты обнаружения',u('zabbix.php',{'action':'discovery.view'}))]
    if s.get('eventsource')=='2':
        return [('Поиск узла',u('zabbix.php',{'action':'search','search':s['host']}))] if s.get('host') and not re.fullmatch(r'\{[^{}]+\}',s['host']) else [('Узлы мониторинга',u('zabbix.php',{'action':'host.view'}))]
    if s.get('eventsource')=='3':
        if s.get('host') and not re.fullmatch(r'\{[^{}]+\}',s['host']) and s['host']!='*UNKNOWN*':
            out.append(('Поиск узла',u('zabbix.php',{'action':'search','search':s['host']})))
        if valid_id(s.get('hostid')):
            out.append(('Последние данные',u('zabbix.php',{'action':'latest.view','filter_set':1,'hostids[]':s['hostid']})))
        return out or [('Узлы мониторинга',u('zabbix.php',{'action':'host.view'}))]
    if s.get('eventsource')=='4':
        params={'action':'service.list'}
        if valid_id(s.get('serviceid')): params['serviceid']=s['serviceid']
        return [('Сервисы Zabbix',u('zabbix.php',params))]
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
    for key,prefix in [('eventid','eid'),('triggerid','tid'),('hostid','hid'),('actionid','aid'),('itemid','iid'),('serviceid','sid'),('recoveryid','rid')]:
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
            order={itemid:i for i,itemid in enumerate(ids)}
            for item in sorted(items,key=lambda item:order.get(item['itemid'],len(ids))):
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

# Ordered neon accents: independent of metric names; status colors are reserved.
BG, PANEL, INK, MUTED = '#12101b', '#201b2d', '#f4efff', '#bfb6d3'
OLIVE, ORANGE, VIOLET, TEAL, BLUE, PINK = '#d1f24a', '#ff8a24', '#b16cff', '#2fe5d5', '#5299ff', '#ff69cf'
AMBER = '#ffbc58'
UP, DOWN, UNKNOWN = '#55d6a0', '#ff758c', '#8c86a3'
PALETTE = (OLIVE, ORANGE, VIOLET, TEAL, BLUE, PINK)

def metric_color(index=0):
    return PALETTE[index % len(PALETTE)]

def plot(m,data,availability=False,index=0):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.dates as md
    from matplotlib.lines import Line2D
    accent=TEAL if availability else metric_color(index)
    fig,ax=plt.subplots(figsize=(8,3.2),dpi=140,facecolor=BG)
    ax.set_facecolor(PANEL); fig.subplots_adjust(left=.10,right=.96,bottom=.19,top=.72)
    p=m['points']; x=[dt.datetime.fromtimestamp(t,dt.timezone.utc) for t,_ in p]; y=[v for _,v in p]
    start,end=data['start'],data['end']; ax.set_xlim(dt.datetime.fromtimestamp(start,dt.timezone.utc),dt.datetime.fromtimestamp(end,dt.timezone.utc))
    if availability:
        ax.scatter(x,y,c=[UP if v else DOWN for v in y],s=13,zorder=3)
        ax.set_ylim(-.2,1.2); ax.set_yticks([0,1],['DOWN','UP'])
        metrics=[('УСПЕШНО',f'{100*sum(y)/len(y):.2f}%',UP),('ПРОБЫ',str(len(y)),INK),('DOWN',str(sum(v==0 for v in y)),DOWN)]
    else:
        gaps=[b[0]-a[0] for a,b in zip(p,p[1:]) if b[0]>a[0]]; typical=statistics.median(gaps) if gaps else 0
        xx=[]; yy=[]
        for i,(t,v) in enumerate(zip(x,y)):
            if i and typical and p[i][0]-p[i-1][0]>typical*4: xx.append(t); yy.append(float('nan'))
            xx.append(t); yy.append(v)
        mean=statistics.mean(y)
        ax.fill_between(xx,yy,min(y),color=accent,alpha=.14)
        ax.plot(xx,yy,color=accent,linewidth=2,marker='.' if len(p)<40 else None,zorder=3)
        avg_color=ORANGE if accent==OLIVE else OLIVE
        ax.axhline(mean,color=avg_color,linestyle=(0,(4,4)),linewidth=1,alpha=.8)
        ax.scatter(x[-1],y[-1],color=accent,edgecolor=INK,linewidth=.7,s=30,zorder=4,clip_on=False)
        ax.set_ylabel(m['units'],color=MUTED,parse_math=False)
        units=(' '+m['units']) if m['units'] else ''
        metrics=[(label,val+units,col) for label,val,col in zip(('LAST','MIN','AVG','MAX'),stats(m),(accent,TEAL,avg_color,AMBER))]
    fig.text(.10,.945,m['name'][:65],color=accent,fontsize=14,fontweight='bold',va='top',parse_math=False)
    fig.add_artist(Line2D([.10,.96],[.865,.865],transform=fig.transFigure,color=accent,alpha=.65,linewidth=1.5))
    for i,(label,val,col) in enumerate(metrics):
        xpos=.10+i*.86/len(metrics)
        fig.text(xpos,.825,label,color=MUTED,fontsize=8,fontweight='bold',va='top')
        fig.text(xpos,.782,val[:28],color=col,fontsize=10,fontweight='bold',va='top',parse_math=False)
    ax.grid(alpha=.22,color='#756a92'); ax.set_axisbelow(True); ax.tick_params(colors=MUTED,labelsize=9)
    ax.xaxis.set_major_formatter(md.DateFormatter('%d.%m %H:%M',tz=dt.timezone.utc))
    ax.set_xlabel('UTC · наблюдения'+(' · среднее: пунктир' if not availability else ''),color=MUTED,fontsize=8)
    for spine in ax.spines.values(): spine.set_color('#514765')
    out=io.BytesIO(); fig.savefig(out,format='png',facecolor=BG); plt.close(fig); return out.getvalue()

def render_rich(subject,body,s,data,urls,tagtext,images):
    chunks=[f'<h2>{E(subject[:600])}</h2>',f'<p>{E(body[:5000]).replace(chr(10),"<br>")}</p>']
    info=data.get('event_info')
    if info:
        chunks.append(f'<h3>{E(info["title"])}</h3>')
        if info['rows']: chunks.append('<table bordered striped>'+''.join(f'<tr><td><b>{E(k)}</b></td><td>{E(v)}</td></tr>' for k,v in info['rows'])+'</table>')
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
    info=data.get('event_info')
    if info:
        accent=info['accent']
        # Bounded compact card; full details remain in the main message.
        rows=''.join(f'<div class="row"><b>{E(k)}</b><span>{E(v[:100])}{"…" if len(v)>100 else ""}</span></div>' for k,v in info['rows'] if k not in ('Метаданные','ID события','Причина ошибки','Первопричины','Описание'))
        doc=f'<style>body{{margin:0;padding:12px;background:{BG};color:{INK};font:13px sans-serif}}h3{{margin:4px 0 8px;color:{accent};border-bottom:2px solid {accent};padding-bottom:8px;overflow-wrap:anywhere}}small{{color:{ORANGE};font-weight:bold}}.row{{display:flex;justify-content:space-between;gap:8px;margin:4px 0;padding:5px 8px;border-radius:6px;background:{PANEL}}}b{{color:{OLIVE};flex:1}}span{{flex:2;text-align:right;overflow-wrap:anywhere}}</style><small>{E(info["label"])}</small><h3>{E(subject[:140])}</h3>'+rows
        b=doc.encode()
        if len(b)>32768 or len(zlib.compress(b,9))>4096: raise ValueError('Widget exceeds Telegram limits')
        return doc
    # Compact self-contained card: no network or external scripts.
    card=[f'<h3>{E(subject[:140])}</h3>']
    if data['counts']:
        card.append('<p class="counts"><u>История аварий</u> · '+E(' · '.join(f'{d}д: {v} PROBLEM' for d,v in data['counts'].items()))+'</p>')
    a=data['availability']
    if a:
        bars=[]
        for i in range(24):
            start=a['start']+i*3600; vs=[v for t,v in a['points'] if start<=t<start+3600]
            color=UNKNOWN if not vs else DOWN if not any(vs) else UP if all(vs) else AMBER
            bars.append(f'<rect x="{i*12+4}" y="4" width="10" height="20" rx="2" fill="{color}"/>')
        status=UP if a['percent']==100 else DOWN if a['percent']==0 else AMBER
        card.append(f'<div class="section availability"><p class="section-title">ДОСТУПНОСТЬ · 24 Ч</p><p><strong style="color:{status}">{a["percent"]:.2f}%</strong> успешных проб · {a["samples"]}</p><svg viewBox="0 0 300 30" width="100%">'+''.join(bars)+'</svg><p class="legend"><span style="color:'+UP+'">● UP</span> · <span style="color:'+DOWN+'">● DOWN</span> · <span style="color:'+AMBER+'">● смеш.</span> · <span style="color:'+UNKNOWN+'">● нет данных</span></p></div>')
    for index,m in enumerate(data['metrics'][:2]):
        accent=metric_color(index); p=m['points']; stride=max(1,math.ceil(len(p)/80)); sample=p[::stride]; sample=sample if sample[-1]==p[-1] else sample+[p[-1]]
        ylo=min(v for _,v in p); yhi=max(v for _,v in p); span=yhi-ylo or 1
        start,end=data['start'],data['end']
        coord=lambda t,v: f'{10+280*(t-start)/max(1,end-start):.1f},{90-70*(v-ylo)/span:.1f}'
        gaps=[b[0]-a[0] for a,b in zip(p,p[1:]) if b[0]>a[0]]; typical=statistics.median(gaps) if gaps else 0
        # Mark observed gaps before downsampling so they are not bridged.
        cuts=[b[0] for a,b in zip(p,p[1:]) if typical and b[0]-a[0]>typical*4]
        segments=[]; group=[]; prev=None
        for t,v in sample:
            if prev is not None and any(prev<c<=t for c in cuts): segments.append(group); group=[]
            group.append(coord(t,v)); prev=t
        if group: segments.append(group)
        curves=''.join(f'<polyline points="{" ".join(g)}" fill="none" stroke="{accent}" stroke-width="2.5"/>' if len(g)>1 else f'<circle cx="{g[0].split(",")[0]}" cy="{g[0].split(",")[1]}" r="2" fill="{accent}"/>' for g in segments)
        avg_y=90-70*(statistics.mean(v for _,v in p)-ylo)/span
        vals=stats(m); unit=E(m['units'][:20]); cells=''.join(f'<div><small>{label}</small><b style="color:{color}">{E(val)} {unit}</b></div>' for label,val,color in zip(('MIN','AVG','MAX'),vals[1:],(TEAL,ORANGE if accent==OLIVE else OLIVE,AMBER)))
        card.append(f'<div class="section metric"><p class="section-title" style="color:{accent}">{E(m["name"][:100])}</p><p><strong style="color:{accent}">{E(vals[0])} {unit}</strong> · LAST</p><svg viewBox="0 0 300 110" width="100%"><line x1="10" y1="{avg_y:.1f}" x2="290" y2="{avg_y:.1f}" stroke="{ORANGE if accent==OLIVE else OLIVE}" stroke-dasharray="4 4"/>{curves}<text x="10" y="12" font-size="10" fill="{MUTED}">{E(fmt(yhi))}</text><text x="10" y="104" font-size="10" fill="{MUTED}">{E(fmt(ylo))}</text></svg><div class="stats">{cells}</div></div>')
    if len(data['metrics'])>2: card.append('<p class="legend">Ещё '+str(len(data['metrics'])-2)+' граф. в основном сообщении.</p>')
    css=f'<style>body{{margin:0;padding:12px;background:{BG};color:{INK};font:13px sans-serif;border-radius:12px}}h3{{color:{ORANGE};margin:0 0 8px;padding-bottom:7px;border-bottom:2px solid {ORANGE};font-size:17px;overflow-wrap:anywhere}}p{{margin:5px 0}}.counts{{color:{AMBER}}}.section{{background:{PANEL};border:1px solid #514765;border-radius:9px;padding:8px;margin-top:8px}}.section-title{{color:{OLIVE};font-weight:bold;text-decoration:underline;text-underline-offset:3px;overflow-wrap:anywhere}}strong{{font-size:23px}}.legend{{font-size:11px;color:{MUTED}}}.stats{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:5px}}.stats div{{background:{BG};border-radius:5px;padding:5px;overflow-wrap:anywhere}}small{{display:block;color:{MUTED};font-size:10px}}.stats b{{font-size:12px}}.metric svg{{display:block;max-height:86px}}</style>'
    doc=css+''.join(card); b=doc.encode()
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
    if data.get('event_info'): summary.extend(f'{k}: {v}' for k,v in data['event_info']['rows'])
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
    info=event_info(s)
    if info and not a.demo:
        data['event_info']=info; graph_on=False
    elif a.demo:
        body='ДЕМОНСТРАЦИЯ — искусственные данные, не авария Zabbix'; subject='🧪 TEST · CPU'; data=demo_data(now,period)
    elif s:
        try: data=Zabbix(cfg).collect(s,period,graph_on)
        except (RuntimeError,KeyError,ValueError): data['notes'].append('API недоступен; отправлено базовое уведомление')
    images=[]
    if graph_on:
        try:
            for index,m in enumerate(data['metrics']): images.append((m['name'],plot(m,data,index=index)))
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
    deliver(Telegram(cfg['telegram_token'],cfg),a.chat,subject,body,s,data,links(s,cfg,period) if s else [],' '.join(x for x in (hashtags(s,tags),info['tag'] if info and not a.demo else '') if x),images,mode,'not_notify' in commands)
    print('Telegram alert delivered')
if __name__=='__main__':
    try: main()
    except Exception as exc:
        # Do not expose tokens or API request URLs in alert logs.
        warn(str(exc) if isinstance(exc,(Rejected,RuntimeError,ValueError)) and not isinstance(exc,json.JSONDecodeError) else 'Configuration or execution error: '+type(exc).__name__); sys.exit(1)
