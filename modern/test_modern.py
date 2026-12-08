import json
import unittest
import zlib
from unittest.mock import patch
import zbxTelegramModern as z

class FakeTelegram:
    def __init__(self,fail=None): self.calls=[]; self.fail=fail or {}
    def call(self,method,payload,files=None):
        self.calls.append((method,payload,files))
        if method in self.fail:
            exc=self.fail.pop(method); raise exc
        return {'message_id':10}

class FakeZabbix(z.Zabbix):
    def __init__(self): self.calls=[]
    def call(self,m,p):
        self.calls.append((m,p))
        if m=='event.get': return '3' if p['time_from']==100000-86400 else '7'
        if m=='item.get':
            if 'hostids' in p: return [{'itemid':'7','value_type':'3','name':'ICMP','key_':'icmpping','delay':'60s'}]
            return [{'itemid':'1','value_type':'0','name':'CPU','units':'%','key_':'cpu'}]
        if m=='history.get':
            if p['itemids']==['7']: return [{'clock':'99940','value':'0'},{'clock':'99880','value':'1'}]
            return [{'clock':'99990','value':'80'},{'clock':'99900','value':'20'},{'clock':'99800','value':'NaN'}]
        raise AssertionError(m)

class TestModern(unittest.TestCase):
    def setUp(self): self.data=z.demo_data(200000,86400)
    def test_xml_and_tags(self):
        settings,body=z.parse_message('<root><body><messages><![CDATA[a & b]]></messages></body><settings><eventtagsjson><![CDATA[[{"tag":"ZNTSettings","value":"period=3600"},{"tag":"ZNTSettings","value":"format=rich"}]]]></eventtagsjson></settings></root>')
        self.assertEqual(body,'a & b'); self.assertEqual(z.options(settings,{})[2:],(3600,'rich'))
    def test_xml_invalid(self):
        self.assertEqual(z.parse_message('<root><broken>')[0],{})
        with self.assertRaises(ValueError): z.parse_message('<!DOCTYPE root><root/>')
    def test_availability_gaps(self):
        a=z.availability([(0,1),(60,0),(240,1)],0,300,'60s')
        self.assertAlmostEqual(a['percent'],200/3); self.assertEqual(a['coverage'],60); self.assertAlmostEqual(a['observed_uptime'],200/3)
    def test_availability_unknown_schedule(self): self.assertNotIn('coverage',z.availability([(0,1)],0,300,'{$DELAY}'))
    def test_api_collection(self):
        api=FakeZabbix()
        with patch.object(z.time,'time',return_value=100000): data=api.collect({'triggerid':'22','hostid':'5','itemid':'1'},3600)
        self.assertEqual(data['counts'],{1:3,7:7}); self.assertEqual(z.stats(data['metrics'][0]),['80','20','50','80']); self.assertEqual(data['availability']['percent'],50)
        self.assertEqual([x for x in api.calls if x[0]=='history.get'][0][1]['time_from'],96400)
    def test_no_graph(self):
        api=FakeZabbix()
        with patch.object(z.time,'time',return_value=100000): data=api.collect({'triggerid':'22','hostid':'5','itemid':'1'},3600,False)
        self.assertEqual(len(api.calls),2); self.assertEqual(data['metrics'],[])
    def test_rich_media(self):
        rich,files=z.render_rich('<evil>','A & B',{},self.data,[('Incident','https://example.com/a?x=1&y=2')],'#test',[('CPU',b'png')])
        self.assertIn('&lt;evil&gt;',rich['html']); self.assertIn('A &amp; B',rich['html']); self.assertIn('<table bordered',rich['html']); self.assertIn('tg://photo?id=graph0',rich['html']); self.assertEqual(rich['media'][0]['media']['media'],'attach://graph0'); self.assertEqual(files['graph0'][1],b'png')
    def test_slideshow(self):
        rich,files=z.render_rich('s','b',{'_gallery':'slideshow'},self.data,[],'',[('CPU',b'a'),('RAM',b'b')])
        self.assertIn('<tg-slideshow>',rich['html']); self.assertEqual(len(files),2)
    def test_widget_limit(self):
        doc=z.render_widget('<script>',self.data); self.assertNotIn('<script>',doc); self.assertIn('&lt;script&gt;',doc); self.assertLessEqual(len(zlib.compress(doc.encode(),9)),4096); self.assertLessEqual(len(doc.encode()),32768)
    def test_rich_widget_private(self):
        tg=FakeTelegram(); z.deliver(tg,'123','s','b',{},self.data,[],'',[],'both',False)
        self.assertEqual([x[0] for x in tg.calls],['sendRichMessage','sendWidget']); self.assertTrue(tg.calls[1][1]['disable_notification'])
    def test_group_topic_no_widget(self):
        tg=FakeTelegram(); z.deliver(tg,'-100123:5','s','b',{},self.data,[],'',[],'both',False)
        self.assertEqual([x[0] for x in tg.calls],['sendRichMessage']); self.assertEqual(tg.calls[0][1]['message_thread_id'],5)
    def test_rich_fallback(self):
        tg=FakeTelegram({'sendRichMessage':z.Rejected(400,'bad format')}); z.deliver(tg,'123','s','b',{},self.data,[],'',[('CPU',b'a'),('RAM',b'b')],'both',False)
        self.assertEqual([x[0] for x in tg.calls],['sendRichMessage','sendMessage','sendMediaGroup']); self.assertIn('Avg',tg.calls[1][1]['text']); self.assertIn('ICMP',tg.calls[1][1]['text'])
    def test_unknown_delivery_no_fallback(self):
        tg=FakeTelegram({'sendRichMessage':RuntimeError('timeout')})
        with self.assertRaises(RuntimeError): z.deliver(tg,'123','s','b',{},self.data,[],'',[],'both',False)
        self.assertEqual(len(tg.calls),1)
    def test_widget_error_does_not_duplicate(self):
        tg=FakeTelegram({'sendWidget':z.Rejected(400,'bad widget')}); z.deliver(tg,'123','s','b',{},self.data,[],'',[],'both',False)
        self.assertEqual(len(tg.calls),2)
    def test_fallback_links(self):
        tg=FakeTelegram({'sendMessage':z.Rejected(400,'bad URL')}); z.deliver(tg,'123','s','b',{},self.data,[('Event','http://10.0.0.1/event')],'',[],'classic',False)
        self.assertIn('http://10.0.0.1/event',tg.calls[1][1]['text'])
    def test_png(self):
        png=z.plot(self.data['metrics'][0],self.data); self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
    def test_metric_palette(self):
        self.assertEqual(tuple(z.metric_color(i) for i in range(6)),(z.OLIVE,z.ORANGE,z.VIOLET,z.TEAL,z.BLUE,z.PINK))
        self.assertEqual(z.metric_color(6),z.OLIVE)
    def test_widget_chromatic_sections(self):
        doc=z.render_widget('CPU',self.data)
        for color in (z.ORANGE,z.OLIVE,z.TEAL,z.AMBER,z.UP,z.DOWN,z.UNKNOWN):
            self.assertIn(color,doc)
        self.assertIn('text-decoration:underline',doc)
        self.assertIn('stroke-dasharray',doc)
        self.assertIn('stroke="'+z.OLIVE+'" stroke-width="2.5"',doc)
        self.assertIn('stroke="'+z.ORANGE+'" stroke-width="2.5"',doc)
        self.assertLessEqual(len(zlib.compress(doc.encode(),9)),4096)
    def test_widget_gap_segments(self):
        data=z.empty_data(1000,1000)
        data['metrics']=[{'name':'CPU','units':'%','points':[(0,1),(1,2),(2,3),(900,4),(901,5)],'truncated':False}]
        self.assertEqual(z.render_widget('CPU',data).count('<polyline '),2)

    def test_autoregistration_event(self):
        s={'eventsource':'2','host':'new-node','ip':'192.0.2.1','port':'10050','metadata':'linux & <tag>','proxy':'{PROXY.NAME}','eventid':'100'}
        info=z.event_info(s); self.assertEqual(info['accent'],z.VIOLET)
        self.assertNotIn('Прокси',dict(info['rows'])); self.assertEqual(info['tag'],'#autoregistration')
        data=z.empty_data(1000,3600); data['event_info']=info
        urls=z.links(s,{'zabbix_url':'https://example.com'},3600)
        self.assertIn('action=search',urls[0][1]); self.assertNotIn('triggerid',urls[0][1])
        rich,_=z.render_rich('New agent','message',s,data,urls,info['tag'],[])
        self.assertIn('linux &amp; &lt;tag&gt;',rich['html']); self.assertNotIn('PROBLEM за',rich['html'])
        widget=z.render_widget('New agent',data); self.assertIn(z.VIOLET,widget); self.assertNotIn('linux',widget)
        tg=FakeTelegram({'sendRichMessage':z.Rejected(400,'bad format')}); z.deliver(tg,'123','s','b',s,data,urls,'',[],'both',False)
        self.assertIn('new-node',tg.calls[1][1]['text']); self.assertEqual(len(tg.calls),2)
    def test_discovery_device_and_service(self):
        s={'eventsource':'1','eventobject':'1','device_status':'UP','service_status':'DOWN','service':'SSH','ip':'192.0.2.2','rule':'LAN'}
        info=z.event_info(s); self.assertEqual(info['accent'],z.UP); self.assertNotIn('Сервис',dict(info['rows']))
        s['eventobject']='2'; info=z.event_info(s); self.assertEqual(info['accent'],z.DOWN); self.assertEqual(dict(info['rows'])['Сервис'],'SSH')
        self.assertIn('action=discovery.view',z.links(s,{'zabbix_url':'https://example.com'},3600)[0][1])
        data=z.empty_data(1000,3600); data['event_info']=info
        widget=z.render_widget('Discovery',data); self.assertIn(z.DOWN,widget); self.assertNotIn('<polyline',widget)
        self.assertIsNone(z.event_info({'eventsource':'0'})); self.assertIsNone(z.event_info({}))
    def test_new_action_templates(self):
        from pathlib import Path
        for name,source in [('discovery','1'),('autoregistration','2')]:
            s,body=z.parse_message(Path(z.HERE / f'actions-{name}.example').read_text())
            self.assertEqual(s['eventsource'],source); self.assertFalse(z.enabled(s,'graphs')); self.assertTrue(body)
            self.assertNotIn('triggerid',s); self.assertNotIn('itemid',s)
    def test_new_event_skips_api(self):
        import tempfile
        from pathlib import Path
        for source in ('1','2','3','4'):
            with tempfile.TemporaryDirectory() as d:
                cfg=Path(d)/'config.json'; cfg.write_text(json.dumps({'telegram_token':'dummy','zabbix_url':'https://example.com'}))
                message=f'<root><settings><eventsource>{source}</eventsource><graphs>True</graphs></settings></root>'
                with patch.object(z.sys,'argv',['znt','123','subject',message,'--config',str(cfg)]), patch.object(z,'Zabbix') as api, patch.object(z,'deliver') as send:
                    z.main(); api.assert_not_called(); self.assertEqual(send.call_args.args[9],'both'); self.assertEqual(send.call_args.args[8],[])

    def test_internal_objects_and_recovery(self):
        for kind,name,key,tag in [('0','Trigger','trigger_error','#trigger'),('4','Item','item_error','#item'),('5','LLD','lld_error','#lld')]:
            s={'eventsource':'3','eventobject':kind,'phase':'problem',key:'failure <unsafe>','host':'node','hostid':'12'}
            info=z.event_info(s); self.assertIn(name,info['title']); self.assertIn(tag,info['tag']); self.assertEqual(info['accent'],z.ORANGE)
            self.assertEqual(dict(info['rows'])['Причина ошибки'],'failure <unsafe>')
            data=z.empty_data(1000,3600); data['event_info']=info
            rich,_=z.render_rich('Internal','body',s,data,[],info['tag'],[])
            self.assertIn('failure &lt;unsafe&gt;',rich['html'])
            self.assertNotIn('failure',z.render_widget('Internal',data))
            s.update(phase='recovery',duration='5m',recoveryid='23')
            info=z.event_info(s); self.assertEqual(info['accent'],z.UP); self.assertEqual(dict(info['rows'])['Длительность'],'5m')
            self.assertIn('latest.view',z.links(s,{'zabbix_url':'https://example.com'},3600)[1][1])
    def test_service_lifecycle(self):
        for phase,color in [('problem',z.DOWN),('recovery',z.UP),('update',z.BLUE)]:
            s={'eventsource':'4','phase':phase,'serviceid':'42','service_name':'WAN','rootcause':'CPU < 1','update_status':'High','duration':'5m'}
            info=z.event_info(s); self.assertEqual(info['accent'],color); self.assertEqual(dict(info['rows'])['Сервис'],'WAN')
            self.assertIn('serviceid=42',z.links(s,{'zabbix_url':'https://example.com'},3600)[0][1])
            data=z.empty_data(1000,3600); data['event_info']=info
            rich,_=z.render_rich('Service','body',s,data,[],info['tag'],[])
            self.assertIn('CPU &lt; 1',rich['html']); self.assertNotIn('CPU',z.render_widget('Service',data))
            tg=FakeTelegram({'sendRichMessage':z.Rejected(400,'bad format')})
            z.deliver(tg,'123','s','b',s,data,[],info['tag'],[],'both',False)
            self.assertIn('WAN',tg.calls[1][1]['text'])
            self.assertIn('#sid_42',z.hashtags(s,[]))
    def test_remaining_action_templates(self):
        from pathlib import Path
        for name,source,phase in [('internal-problem','3','problem'),('internal-recovery','3','recovery'),('service-problem','4','problem'),('service-recovery','4','recovery'),('service-update','4','update')]:
            s,body=z.parse_message(Path(z.HERE / f'actions-{name}.example').read_text())
            self.assertEqual((s['eventsource'],s['phase']),(source,phase)); self.assertFalse(z.enabled(s,'graphs')); self.assertTrue(body)

    def test_actual_payload_encoding(self):
        with patch('zbxTelegramModern.requests.Session') as factory:
            r=factory.return_value.post.return_value; r.json.return_value={'ok':True,'result':{'message_id':1}}
            tg=z.Telegram('dummy',{}); tg.call('sendRichMessage',{'chat_id':'1','rich_message':{'html':'<h2>test</h2>'}}, {'graph':('graph.png',b'png','image/png')})
            kw=factory.return_value.post.call_args.kwargs; self.assertEqual(json.loads(kw['data']['rich_message']),{'html':'<h2>test</h2>'}); self.assertEqual(kw['files']['graph'][1],b'png')

if __name__=='__main__': unittest.main()
