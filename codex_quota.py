"""Read-only Codex App Server metadata probe. No threads, turns or reset credits."""
import json
import math
import queue
from aieos_codex_binary import resolve_codex
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone

class QuotaProbeError(RuntimeError):
    pass

def normalize(result):
    if not isinstance(result,dict):
        raise QuotaProbeError('Invalid rate-limit response')
    raw=result.get('rateLimitsByLimitId')
    if not isinstance(raw,dict) or not raw:
        single=result.get('rateLimits')
        raw={single.get('limitId') or 'default':single} if isinstance(single,dict) else {}
    windows=[]
    for bucket, data in raw.items():
        if not isinstance(data,dict): continue
        for key in ('primary','secondary'):
            item=data.get(key)
            if not isinstance(item,dict): continue
            used=item.get('usedPercent')
            if isinstance(used,bool) or not isinstance(used,(int,float)) or not math.isfinite(used) or not 0<=used<=100: used=None
            reset=item.get('resetsAt'); reset_utc=None
            if isinstance(reset,(int,float)) and not isinstance(reset,bool):
                try: reset_utc=datetime.fromtimestamp(reset,timezone.utc).isoformat()
                except (OverflowError,OSError,ValueError): pass
            windows.append({'bucket':bucket,'window':key,'used_percent':used,'remaining_percent':round(100-used,3) if used is not None else None,'window_minutes':item.get('windowDurationMins'),'resets_at_utc':reset_utc,'limit_reached_type':data.get('rateLimitReachedType')})
    if not windows or not any(x['used_percent'] is not None for x in windows):
        raise QuotaProbeError('No usable quota windows returned; do not assume quota is available')
    return {'status':'read_only','checked_at_utc':datetime.now(timezone.utc).isoformat(),'windows':windows}

def read_quota(command=None,timeout=30):
    return _metadata(command, timeout, False)


def read_models(command=None, timeout=30):
    return _metadata(command, timeout, True)


@contextmanager
def app_server(command, timeout, *, cwd=None, experimental=False):
    try:
        proc=subprocess.Popen(command,cwd=cwd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,text=True,encoding='utf-8',errors='replace',bufsize=1)
    except OSError as exc:
        raise QuotaProbeError('Unable to start Codex App Server') from exc
    inbox=queue.Queue(); deadline=time.monotonic()+timeout
    write_lock = threading.Lock()
    def reader():
        try:
            for line in iter(lambda: proc.stdout.readline(4 * 1024 * 1024 + 1), ''):
                if len(line) > 4 * 1024 * 1024:
                    break
                try: inbox.put(json.loads(line))
                except ValueError: continue
        finally: inbox.put(None)
    thread=threading.Thread(target=reader,daemon=True); thread.start()
    def send(message):
        try:
            with write_lock:
                proc.stdin.write(json.dumps(message)+'\n'); proc.stdin.flush()
        except (OSError,ValueError) as exc:
            raise QuotaProbeError('App Server input closed') from exc
    def receive():
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0: raise QuotaProbeError('App Server timed out')
            try: msg=inbox.get(timeout=remaining)
            except queue.Empty: raise QuotaProbeError('App Server timed out') from None
            if msg is None: raise QuotaProbeError('App Server closed before reply')
            if not isinstance(msg,dict): continue
            if 'id' in msg and 'method' in msg:
                send({'id':msg['id'],'error':{'code':-32600,'message':'This client grants no tool approvals'}})
                continue
            return msg
    def response(ident, notification=None):
        while True:
            msg=receive()
            if msg.get('id')!=ident:
                if notification:
                    notification(msg)
                continue
            if 'error' in msg:
                err=msg['error']; code=err.get('code') if isinstance(err,dict) else None
                raise QuotaProbeError(f'App Server rejected request {ident} (code {code if isinstance(code,int) else "unknown"}); check Codex login/version')
            if 'result' not in msg: raise QuotaProbeError('Missing App Server result')
            return msg['result']
    try:
        params={'clientInfo':{'name':'aieos','title':'AIEOS','version':'0.3.0'}}
        if experimental:
            params['capabilities']={'experimentalApi':True}
        send({'method':'initialize','id':0,'params':params})
        response(0)
        send({'method':'initialized','params':{}})
        yield send, response, receive
    finally:
        try:
            with write_lock:
                proc.stdin.close()
        except OSError: pass
        try: proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill(); proc.wait(timeout=5)
        thread.join(timeout=1)
        proc.stdout.close()


def _metadata(command, timeout, models):
    if command is None:
        exe=resolve_codex()
        if not exe: raise QuotaProbeError('No verified Codex executable found')
        command=[exe,'app-server']
    with app_server(command,timeout) as (send,response,_):
        if not models:
            send({'method':'account/rateLimits/read','id':6})
            return normalize(response(6))
        rows, params = [], {}
        for ident in range(1, 101):
            send({'method':'model/list','id':ident,'params':params})
            page = response(ident)
            rows.extend(page['data'])
            if not page.get('nextCursor'):
                return rows
            params = {'cursor':page['nextCursor']}
        raise QuotaProbeError('Too many model pages')
