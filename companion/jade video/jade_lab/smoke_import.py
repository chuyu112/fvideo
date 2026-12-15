"""Optional end-to-end check on a non-library clip. Uses GPT only on explicit --gpt."""
from __future__ import annotations
import json, tempfile, time, sys, threading
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import quote
import server, lab, media, reason, reports
from unittest.mock import patch

def smoke(path, use_gpt):
    assert len(lab.LIB)==96 and str(path.relative_to(lab.ROOT)) not in lab.read(lab.BOOK).values()
    start=time.monotonic()
    with tempfile.TemporaryDirectory() as name:
        folder=Path(name)
        imported=folder/'imports'
        imported.mkdir()
        measured=folder/'media'
        measured.mkdir()
        notes=folder/'notes'
        notes.mkdir()
        for k in lab.LIB:
            (measured/k).symlink_to(lab.MEDIA/k)
            if (lab.NOTES/(k+'.json')).exists():(notes/(k+'.json')).symlink_to(lab.NOTES/(k+'.json'))
        for m in (server,lab,reason):
            m.MEDIA=measured
            m.NOTES=notes
            m.UPLOADS=imported
        media.DATA=measured
        with server.LocalServer(('127.0.0.1',0),server.LabHandler) as app:
            threading.Thread(target=app.serve_forever,daemon=True).start()
            url=server.address(app.server_port)
            def api(path,payload=None):
                req=Request(url+path,data=payload,headers={'Origin':url,'Content-Type':'application/octet-stream'})
                with urlopen(req,timeout=15) as response:return json.load(response)
            job=api('/api/import?name='+quote(path.name)+'&gpt='+str(int(use_gpt)),path.read_bytes())['job']
            seen=set()
            while time.monotonic()-start < 880:
                status=api('/api/job/'+job)
                if status['message'] not in seen:
                    seen.add(status['message'])
                    print(round(time.monotonic()-start,1),status,flush=True)
                    if status.get('id'):
                        clip=api('/api/case/'+status['id'])
                        assert clip['shots'] and urlopen(url+clip['cover']).read(2)==b'\xff\xd8'
                if status['status']!='running':break
                time.sleep(.35)
            assert status['status']=='done'
            k=status['id']
            data=api('/api/case/'+k)
            print('转写',data['source'],data['transcript_source'],len(data['transcript']),data['warnings'],flush=True)
            assert data['source']=='import' and data['transcript']
            assert api('/api/summary')['count']==97
            assert api('/api/cases')['cases'][0]['id']==k
            assert len(urlopen(url+'/api/export/'+k).read())>500
            if use_gpt:
                assert data['draft'] and '拾花集' in data['draft']['copy'] and data['analysis']
                print(data['analysis'],data['draft']['copy'],flush=True)
            app.shutdown()
            print('PASS',k,len(data['shots']),'shots',flush=True)

if __name__=='__main__':
    smoke(next(lab.ROOT.glob('张圆圆台湾1/*-123e7ba631d3.mp4')),'--gpt' in sys.argv)
