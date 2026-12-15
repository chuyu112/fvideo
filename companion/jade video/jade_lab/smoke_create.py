"""Live acceptance run, using the same endpoint as the FVideo editor."""
from urllib.request import urlopen,Request
import time,json
origin='http://127.0.0.1:18796'
def call(p,obj=None):
    return json.load(urlopen(Request(origin+p,data=json.dumps(obj).encode() if obj else None,headers={'Origin':origin,'Content-Type':'application/json'})))
if __name__=='__main__':
    payload=dict(id='Z05',seconds=22,region='台湾',brief='给第一次买翡翠手镯、担心买错圈口的上班族看。现场有两只不同圈口的飘花手镯、软尺、一只本人戴得合适的旧镯。以揭布动作起镜，花花从展柜外分享一个试戴动作，不报价。',goal='前三秒抓住想买第一只手镯的观众，促成带圈口需求的到店试戴询问')
    j=call('/api/create',payload)['job'];start=time.monotonic();last=''
    while True:
        d=call('/api/job/'+j)
        if d['message']!=last:print(round(time.monotonic()-start,1),d['message'],flush=True);last=d['message']
        if d['status']!='running':break
        time.sleep(.7)
    assert d['status']=='done',d
    out=d['draft']
    assert '拾花集' in out['copy'] and out['seconds']==22
    assert out['key']==call('/api/drafts')['drafts'][0]['key']
    print(out['reference'],out['copy'],out['test'])
