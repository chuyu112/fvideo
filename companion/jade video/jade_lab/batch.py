"""Run only missing GPT reviews, with individual recovery for incomplete groups."""
from lab import LIB,MEDIA,NOTES,read
from reason import review
import concurrent.futures, time,sys
def run(group):
    print(time.strftime('%T'),'开始',group,flush=True)
    try:review(group)
    except Exception as ex:print(time.strftime('%T'),group,str(ex),flush=True)
    else:print(time.strftime('%T'),'完成',group,flush=True)
if __name__=='__main__':
    selected=sys.argv[1:] or list(LIB)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for attempt in range(2):
            todo=[k for k in selected if not (NOTES/(k+'.json')).is_file() and (MEDIA/k/'media.json').is_file()]
            size=4 if attempt==0 else 1
            jobs=[pool.submit(run,todo[i:i+size]) for i in range(0,len(todo),size)]
            concurrent.futures.wait(jobs)
            if len(todo)>4 and all(not (NOTES/(k+'.json')).exists() for k in todo):break
    print('未完成',[k for k in selected if not (NOTES/(k+'.json')).exists()])
