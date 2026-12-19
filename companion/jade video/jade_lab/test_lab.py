"""Read-only catalogue checks and isolated local HTTP tests, no model calls."""
from __future__ import annotations
import hashlib, json, unittest, threading, tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import server, lab, reports, reason

class CorpusTests(unittest.TestCase):
    def test_spoken_script_keeps_hk_copy_and_bangle_reference(self):
        first = "喺香港揀翡翠，妳睇吓邊隻更襯手？"
        last = "呢隻幾靚呀！"
        draft = dict(direction="聲音：地道香港粵語。", shots=[
            dict(visual="展廳，桌上兩隻手鐲。", speech=first),
            dict(visual="花花迎鏡說話。", speech=last),
        ])
        reason.prepare(draft, 12, region="香港")
        self.assertEqual(draft["copy"], first + last)
        self.assertEqual(draft["shots"][0]["speech"], first)
        self.assertIn(f"花花：「{first}」", draft["prompt"])
        self.assertIn(f"花花：「{last}」", draft["prompt"])
        self.assertIn("地道香港粤语", draft["prompt"])
        self.assertNotIn("普通话", draft["prompt"])
        self.assertIn("花花右腕保留手表，左腕只戴一只完整的纯玉手镯。", draft["prompt"])

    def test_tw_dialogue_preserves_approved_characters(self):
        first, last = "是櫃檯就幾件沒法比。", "戴着很踏實。"
        draft = dict(direction="按旁白「戴着很踏實」切镜。", shots=[
            dict(visual="陈列近景。", speech=first), dict(visual="展示试戴。", speech=last),
        ])
        reason.prepare(draft, 12, region="台湾")
        self.assertEqual(draft["copy"], first + last)
        for line in (first, last):
            self.assertIn(f"花花：「{line}」", draft["prompt"])
        self.assertIn(draft["direction"], draft["prompt"])

    def test_new_opening_keeps_spoken_sentence(self):
        first = "在台灣逛夜市一攤接一攤，妳試過坐著挑翡翠也能一盤接一盤嗎？"
        draft = dict(copy=first, shots=[dict(speech=first)], prompt="夜市切展櫃，花花一口氣說完。")
        reason.check_new_opening(draft, "台湾")
        story = "台灣的姐姐約我去台北101吃飯時，我一抬手她就問這只翡翠手鐲哪裡買的。"
        reason.check_new_opening(dict(copy=story, shots=[dict(speech=story)], prompt="台北101"), "台湾")
        for change in [dict(copy="台湾姐姐，" + first), dict(copy="台灣有好消息！" + first),
                       dict(prompt="花花站在窗邊看手鐲"), dict(shots=[dict(speech=first[:12])])]:
            with self.assertRaises(ValueError):
                reason.check_new_opening({**draft, **change})

    def test_real_data(self):
        self.assertEqual(len(lab.LIB),96)
        self.assertEqual(Counter(x['author'] for x in lab.LIB.values()),{'老彭':57,'张圆圆':37,'老苏':2})
        seen=set()
        for k in lab.LIB:
            with self.subTest(k=k):
                d=lab.info(k)
                digest=hashlib.sha256(lab.source(k).read_bytes()).hexdigest()
                self.assertNotIn(digest,seen)
                self.assertEqual(digest,d['sha256']);seen.add(digest)
                self.assertTrue(d['transcript'].strip())
                pos=0
                for s in d['shots']:
                    self.assertEqual(pos,s['start'])
                    self.assertLessEqual(pos,s['frame'])
                    self.assertLess(s['frame'],s['end'])
                    pos=s['end']
                    self.assertTrue((lab.MEDIA/k/Path(s['image']).name).read_bytes().startswith(b'\xff\xd8'))
                    self.assertTrue(s['description'].strip())
                self.assertEqual(pos,d['duration'])
                self.assertTrue(d['corrected'])
                self.assertTrue(d['audit'])
                self.assertEqual(d['status'],'ready')
                self.assertTrue(all(d['analysis'][field] for field in reports.LABELS))
                self.assertEqual(len(lab.read(lab.NOTES/(k+'.json'))['descriptions']),len(d['shots']))
                self.assertIn('gpt-',d['model'])
                r=d['draft']
                self.assertIn('拾花集',r['copy'])
                self.assertNotRegex(r['prompt'],'老彭|张圆圆|張圓圓|老蘇|老苏|锦蝉|錦蟬')
                self.assertEqual(''.join(s['speech'] for s in r['shots']),r['copy'])
                self.assertTrue(r['reference'] and r['test'])
                self.assertEqual(r['seconds'],d['target'])
                cursor=0
                for s in r['shots']:
                    self.assertEqual(s['start'],cursor)
                    self.assertGreater(s['end'],cursor)
                    self.assertIn(s['visual'],r['prompt'])
                    self.assertIn(s['speech'],r['prompt'])
                    cursor=s['end']
                self.assertEqual(cursor,r['seconds'])
                self.assertFalse(r['shots'][-1]['speech'])
                self.assertEqual(r['key'],lab.unique(r))
    def test_summary(self):
        rows=[lab.info(k) for k in lab.LIB]
        stats=reports.summary(rows)
        self.assertEqual((stats['count'],stats['ready'],stats['shots']),(96,96,1092))
        self.assertEqual(stats['median'],22.7)
        self.assertEqual(len(set(d['draft']['copy'] for d in rows)),96)
        self.assertEqual(len(set(d['draft']['key'] for d in rows)),96)
        self.assertEqual(reports.export_all(rows).count('### GPT 复盘'),96)
    def test_retrieval(self):
        refs=reason.select('Z05','飘花手镯试戴','台湾')
        self.assertEqual(len(refs),4)
        self.assertEqual(refs[0]['id'],'Z05')
        self.assertTrue(reason.patterns(refs)['Z05']['拍法'])
        self.assertEqual(len({r['id'] for r in refs}),4)
        with self.assertRaises(ValueError):reason.check_original(lab.LIB['P01'],[])

class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=server.LocalServer(('127.0.0.1',0),server.LabHandler)
        threading.Thread(target=cls.app.serve_forever,daemon=True).start()
        cls.url=server.address(cls.app.server_port)
    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown();cls.app.server_close()
    def api(self,path,data=None,headers=None):
        return urlopen(Request(self.url+path,data=data,headers={'Origin':self.url,**(headers or {})}),timeout=10)
    def test_endpoints(self):
        self.assertIn('FVideo',self.api('/').read().decode())
        self.assertIn('jade-lab-v1',self.api('/api/health').read().decode())
        self.assertGreaterEqual(len(json.load(self.api('/api/cases'))['cases']),96)
        d=json.load(self.api('/api/case/N01'))
        self.assertEqual(d['source_brand'],'老苏翡翠')
        self.assertTrue(self.api(d['cover']).read().startswith(b'\xff\xd8'))
        self.assertIn('新',self.api('/api/export/P01').read().decode())
        self.assertIn('N38',self.api('/api/export/all').read().decode())
    def test_range(self):
        src=lab.source('P01').read_bytes()
        for rng,wanted in [('0-1',src[:2]),('240-540',src[240:541]),('-33',src[-33:]),('266-',src[266:])]:
            with self.api('/video/P01',headers={'Range':'bytes='+rng}) as r:
                self.assertEqual(r.status,206);self.assertEqual(r.read(),wanted)
        with self.assertRaises(HTTPError) as ctx:self.api('/video/P01',headers={'Range':'bytes=50000000-'})
        self.assertEqual(ctx.exception.code,416)
    def test_boundaries(self):
        for path in ['/api/case/unknown','/frame/P01/../mapping.json','/web/../data/mapping.json','/video/..','/api/job/no']:
            with self.assertRaises(HTTPError):self.api(path)
        with self.assertRaises(HTTPError) as err:self.api('/api/create',b'{}',{'Origin':'https://example.org'})
        self.assertEqual(err.exception.code,403)
        with self.assertRaises(HTTPError):self.api('/api/import?name=test.md',b'no',{'Content-Type':'application/octet-stream'})
        with self.assertRaises(HTTPError):self.api('/api/health',headers={'Host':'example.net'})
    def test_metrics(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(lab,'RESULTS',Path(folder)):
            key=lab.info('P01')['draft']['key']
            route='/api/results/'+key
            self.assertEqual(json.load(self.api(route)),{})
            payload={'a':[1000,320,10],'b':[2000,1200,50],'metric':'有效询价'}
            r=json.load(self.api(route,json.dumps(payload).encode(),{'Content-Type':'application/json'}))
            self.assertIn('60.0%',r['summary'])
            self.assertIn('25.00',r['summary'])
            self.assertEqual(r,json.load(self.api(route)))
            for bad in ([0,0,0],[-1,1,2],[2,3,1],[5,3,7],[5,0,True]):
                with self.assertRaises(ValueError):lab.experiment(key,dict(payload,a=bad))
