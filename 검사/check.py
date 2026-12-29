"""올리기 전 자동 검사. 설치할 것 없이 파이썬과 크롬만 있으면 됩니다.

  python3 검사/check.py

1. 파일: 빠진 그림, 너무 큰 파일, 올리면 안 되는 파일과 글자
2. 화면: 병원 종류 8개의 주요 화면을 휴대폰과 컴퓨터 크기로 열어 오류, 빈 화면, 가로 넘침 확인
3. 동작: 새 병원 등록, 저장한 내용이 다시 열어도 남는지 확인
4. 그림: 사이트로 열 때와 파일을 두 번 눌러 열 때 모두 아래 그림이 움직이는지 확인
5. 거리: 보행 신호에 사람이 건너는지, 건물 안 사람이 창틀이나 커튼 앞으로 나오지 않는지 확인
"""
import base64, functools, http.server, json, os, re, shutil, socket, struct, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, 'site')
TYPES = ['tertiary', 'general', 'hospital', 'longterm', 'rehab', 'psych', 'dental', 'oriental']
SCREENS = ['home', 'hub-{t}', 'plan-{t}', 'hub-{t}-cal', 'check-{t}', 'hub-{t}-imp', 'hub-{t}-ask', 'hub-{t}-file',
           'team-{t}-docs', 'std-{t}', 'team-{t}', 'team-{t}-people', 'hub-{t}-help', 'hub-{t}-bak', 'step-{t}-1']
SIZES = [(1440, 900, 2), (820, 1180, 2), (390, 844, 2), (390, 844, 4), (320, 640, 4), (280, 653, 2)]  # 너비, 높이, 글자 단계(2 보통, 4 가장 크게)
# 저작권이 있는 원문 파일과 비밀 값이 섞여 들어가지 않게 막는다
BAD_FILE = re.compile(r'\.(hwp|hwpx|env|pem|key|sqlite|db)$|규정 사례집|인증기준\(', re.I)
BAD_TEXT = re.compile(r'claude\.ai/artifact|BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9-]{20,}')
fails, count = [], [0]


def ok(name, good, why=''):
    count[0] += 1
    if not good:
        fails.append(f'{name} {why}'.strip())


def files():
    total = 0
    for d, dirs, names in os.walk(ROOT):
        dirs[:] = [x for x in dirs if x != '.git']
        for n in names:
            p = os.path.join(d, n); rel = os.path.relpath(p, ROOT); size = os.path.getsize(p); total += size
            ok('올리면 안 되는 파일', not BAD_FILE.search(n), rel)
            ok('100MB 넘는 파일', size < 100e6, rel)
            if n.endswith(('.html', '.js', '.md', '.yml', '.css', '.json')):
                m = BAD_TEXT.search(open(p, encoding='utf8').read())
                ok('올리면 안 되는 글자', not m, rel)
    ok('전체 크기 1GB 아래', total < 1e9, f'{total/1e6:.0f}MB')
    for page in ('index.html', 'practice.html'):
        h = open(os.path.join(SITE, page), encoding='utf8').read()
        for f in set(re.findall(r'(?:bg|pic|lib)/[\w.-]+\.(?:webp|jpg|png|js)', h)):
            ok('없는 파일', os.path.exists(os.path.join(SITE, f)), f'{page}: {f}')
        ok('인증원과 관련 없다는 안내', '의료기관평가인증원과 관련이 없습니다' in h, page)
    return total


class Tab:
    """크롬과 직접 이야기하는 작은 연결"""
    def __init__(self, url):
        host, path = url[5:].split('/', 1); name, port = host.split(':')
        self.s = socket.create_connection((name, int(port))); self.s.settimeout(60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(f'GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
        b = b''
        while b'\r\n\r\n' not in b:
            b += self.s.recv(1)
        self.i, self.errors = 0, []

    def _read(self, n):
        b = b''
        while len(b) < n:
            x = self.s.recv(min(65536, n - len(b)))
            if not x:
                raise ConnectionError('크롬 연결이 끊김')
            b += x
        return b

    def _message(self):
        data = b''
        while True:
            a, n = self._read(2); n &= 127
            if n == 126: n = struct.unpack('>H', self._read(2))[0]
            elif n == 127: n = struct.unpack('>Q', self._read(8))[0]
            data += self._read(n)
            if a & 128: return json.loads(data)

    def send(self, method, **params):
        self.i += 1
        d = json.dumps({'id': self.i, 'method': method, 'params': params}).encode(); k = os.urandom(4); n = len(d)
        head = bytes([129, 128 | n]) if n < 126 else b'\x81\xfe' + struct.pack('>H', n) if n < 65536 else b'\x81\xff' + struct.pack('>Q', n)
        self.s.sendall(head + k + bytes(c ^ k[i & 3] for i, c in enumerate(d)))
        while True:
            r = self._message()
            if r.get('id') == self.i:
                if 'error' in r: raise RuntimeError(r['error'])
                return r['result']
            if r.get('method') == 'Runtime.exceptionThrown':
                x = r['params']['exceptionDetails']; self.errors.append((x.get('exception', {}).get('description') or x['text'])[:160])

    def run(self, js):
        r = self.send('Runtime.evaluate', expression='(async()=>{const wait=n=>new Promise(r=>setTimeout(r,n));' + js + '})()', awaitPromise=True, returnByValue=True)
        if 'exceptionDetails' in r:
            x = r['exceptionDetails']; raise RuntimeError((x.get('exception', {}).get('description') or x['text'])[:200])
        return r['result'].get('value')


class Chrome:
    def __enter__(self):
        names = [os.environ.get('CHROME'), 'google-chrome', 'chromium', 'chromium-browser', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
        exe = next((shutil.which(n) for n in names if n and shutil.which(n)), None)
        if not exe: sys.exit('크롬을 찾지 못했습니다')
        self.dir = tempfile.mkdtemp()
        opt = ['--no-sandbox'] if sys.platform.startswith('linux') else []
        self.p = subprocess.Popen([exe, '--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + self.dir, '--no-first-run', '--disable-extensions', *opt, 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        f = os.path.join(self.dir, 'DevToolsActivePort')
        for _ in range(200):
            if os.path.exists(f) and '\n' in open(f).read(): break
            time.sleep(.1)
        port = open(f).read().split()[0]
        page = next(x for x in json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json')) if x['type'] == 'page')
        t = Tab(page['webSocketDebuggerUrl']); t.send('Page.enable'); t.send('Runtime.enable')
        return t

    def __exit__(self, *a):
        self.p.terminate(); self.p.wait(); shutil.rmtree(self.dir, ignore_errors=True)


LOOK = '''location.hash=%s;await wait(260);const h=location.hash.slice(1),R=h==='home'?document.getElementById('homeview'):document.getElementById('work'),t=R?R.innerText:'';
return {h,n:t.replace(/\\s/g,'').length,odd:(t.match(/.{0,12}(undefined|NaN|\\[object).{0,12}/)||[''])[0],wide:document.documentElement.scrollWidth>document.documentElement.clientWidth+1,out:R?[...R.querySelectorAll('button,a,input,select,textarea')].filter(e=>e.checkVisibility()&&!e.closest('.hcg,[hidden]')).filter(e=>{const b=e.getBoundingClientRect();if(!b.width||b.right<=document.documentElement.clientWidth+1)return 0;for(let p=e.parentElement;p&&p!==R;p=p.parentElement)if(/auto|scroll/.test(getComputedStyle(p).overflowX))return 0;return 1}).map(e=>(e.innerText||e.id).trim().slice(0,20))[0]||'':'',other:%s&&/요양병원/.test(t)}'''


def screens(base, t):
    with Chrome() as c:
        # 여기서는 화면만 본다. 움직이는 그림은 motion에서 따로 본다
        c.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-reduced-motion', 'value': 'reduce'}])
        for w, h, z in SIZES:
            c.send('Emulation.setDeviceMetricsOverride', width=w, height=h, deviceScaleFactor=1, mobile=w < 600)
            c.send('Page.navigate', url=f'{base}/practice.html?t={t}'); time.sleep(.3)
            c.run("localStorage.setItem('injdemo-fz','%s')" % z)
            c.send('Emulation.setDeviceMetricsOverride', width=w, height=h, deviceScaleFactor=1, mobile=w < 600)
            c.send('Page.navigate', url=f'{base}/practice.html?t={t}'); time.sleep(.3)
            c.run("for(let i=0;i<100&&!(document.readyState==='complete'&&document.getElementById('ptS')?.value);i++)await wait(100);await wait(500)")
            for s in SCREENS:
                s = s.format(t=t); r = c.run(LOOK % (json.dumps(s), 'false' if t == 'longterm' or s == 'home' else 'true')); at = f'{t} {w} 글자{z} {s}'
                ok('다른 화면으로 넘어감', r['h'] == s, f"{at} → {r['h']}"); ok('빈 화면', r['n'] > 60, at); ok('이상한 글자', not r['odd'], f"{at} {r['odd']}")
                ok('가로 넘침', not r['wide'], at); ok('화면 밖으로 나간 단추', not r['out'], f"{at} {r['out']}"); ok('다른 병원 이름이 섞임', not r['other'], at)
        ok('화면 오류', not c.errors, f'{t} {c.errors[:2]}')


def register(base):
    with Chrome() as c:
        c.send('Emulation.setDeviceMetricsOverride', width=390, height=844, deviceScaleFactor=1, mobile=True)
        c.send('Page.navigate', url=f'{base}/index.html'); time.sleep(.3)
        # 화면 검사에만 쓰는 지어낸 값
        r = c.run('''for(let i=0;i<100&&document.readyState!=='complete';i++)await wait(100);await wait(500);location.hash='start-longterm';await wait(500);
const $=i=>document.getElementById(i),put=(i,v)=>{const e=$(i);e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}))};
put('lgh','검사용 병원');put('lgn','검사원');put('lgp','check1234');put('lgq','check1234');const q=$('lqs');put('lqs',[...q.options].find(o=>o.value!=='').value);put('lqa','검사');
$('lgp').closest('form').requestSubmit();for(let i=0;i<60&&!document.querySelector('dialog[open]');i++)await wait(100);
const d=document.querySelector('dialog[open]'),y=new Date();y.setFullYear(y.getFullYear()+1);put('date',y.toISOString().slice(0,10));await wait(100);d.querySelector('form').requestSubmit();await wait(1500);
return {name:document.getElementById('work').innerText.includes('검사용 병원'),at:location.hash}''')
        ok('새 병원 등록', r['name'] and not r['at'].startswith('#start'), json.dumps(r, ensure_ascii=False))
        c.send('Page.navigate', url=f'{base}/index.html?again'); time.sleep(.5)
        ok('다시 열어도 남아 있음', c.run("for(let i=0;i<100&&document.readyState!=='complete';i++)await wait(100);await wait(700);return document.body.innerText.includes('검사용 병원')"))
        ok('등록 화면 오류', not c.errors, str(c.errors[:2]))


def motion(base, page, t, click, dark=False):
    """아래 그림이 켜지고, 잠시 뒤에 찍은 화면이 앞의 화면과 달라지는지 본다"""
    at = f"{'파일' if base.startswith('file') else '사이트'} {page} {t}{' 다크' if dark else ''}"
    with Chrome() as c:
        c.send('Emulation.setDeviceMetricsOverride', width=1280, height=800, deviceScaleFactor=1, mobile=False)
        c.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': 'dark' if dark else 'light'}])
        c.send('Page.navigate', url=f'{base}/{page}?t={t}'); time.sleep(.5)
        r = c.run("for(let i=0;i<100&&!(document.readyState==='complete'&&document.getElementById('ptS')?.value);i++)await wait(100);await wait(400);location.hash='hub-%s';await wait(900);const R=document.documentElement,first=R.dataset.mo!=='off';" % t
                  + ("if(!first)document.querySelector('.urb [data-mob],.urb[data-mob]').click();" if click else '') +
                  "await wait(600);const f=document.getElementById('wsf');for(let i=0;i<480&&!window.WSC?.ready();i++){if(i%10===0)f.scrollIntoView({block:'end',behavior:'instant'});await wait(100)}await wait(1500);f.scrollIntoView({block:'end',behavior:'instant'});await wait(300);const b=f.getBoundingClientRect();"
                  "return {first,ready:!!window.WSC?.ready(),box:[b.x,b.y+scrollY,b.width,b.height],why:window.wsE||''}")
        ok('움직이는 그림이 켜지지 않음', r['ready'], f"{at} {r['why'][:120]}")
        x, y, w, h = r['box']; shot = lambda: c.send('Page.captureScreenshot', format='jpeg', quality=60, captureBeyondViewport=False)['data']
        a = shot(); time.sleep(1.2); ok('그림이 멈춰 있음', shot() != a, at); ok('그림 오류', not c.errors, f'{at} {c.errors[:2]}')
        return r, a


def street(base, t):
    """그림 속 시간을 6분 빨리 돌려 건너는 사람, 가장 오래 기다린 시간, 사람끼리 겹친 시간을 세고, 건물 안 사람이 유리 밖에 그려지는지 본다"""
    with Chrome() as c:
        c.send('Emulation.setDeviceMetricsOverride', width=1280, height=800, deviceScaleFactor=1, mobile=False)
        c.send('Emulation.setEmulatedMedia', features=[{'name': 'prefers-color-scheme', 'value': 'light'}])
        c.send('Page.navigate', url=f'{base}/practice.html?t={t}'); time.sleep(.5)
        r = c.run("for(let i=0;i<100&&!(document.readyState==='complete'&&document.getElementById('ptS')?.value);i++)await wait(100);await wait(400);const T='%s';location.hash='hub-'+T;await wait(900);" % t
                  + "if(document.documentElement.dataset.mo==='off')document.querySelector('.urb [data-mob],.urb[data-mob]').click();await wait(600);const f=document.getElementById('wsf');for(let i=0;i<480&&!window.WSC?.ready();i++){if(i%10===0)f.scrollIntoView({block:'end',behavior:'instant'});await wait(100)}"
                  "if(!window.WSC?.ready())return {no:1};await wait(800);const G=window.SC;G.stop();const [,,a,b]=G.xw(),W=new Map(),S=new Map();let cross=0,longest=0,i=0,hit=0,stuck=0;let P=new Map();const t0=performance.now();"
                  # 사람끼리 겹친 시간. 앉거나 선 사람 둘은 빼고 센다
                  "const at=m=>[(m.fix?m.x:m.qx??m.x)+(m.ex_||0),(m.fix?m.z:m.qz??m.z)+(m.ez||0),m],bump=()=>{const L=G.men().filter(m=>m.on&&!(m.late>0)&&Math.abs(m.x)<70).map(at).sort((a,b)=>a[0]-b[0]),N=new Map();for(let a=0;a<L.length;a++)for(let b=a+1;b<L.length&&L[b][0]-L[a][0]<.42;b++){const m=L[a][2],n=L[b][2];if(m.fix&&n.fix||Math.hypot(L[b][0]-L[a][0],L[b][1]-L[a][1])>=.42)continue;m.no??=Math.random();n.no??=Math.random();const k=Math.min(m.no,n.no)+'|'+Math.max(m.no,n.no),v=(P.get(k)||0)+.05;N.set(k,v);hit+=.05;stuck=Math.max(stuck,v)}P=N};"
                  "for(;i<7200&&performance.now()-t0<25000;i++){G.adv(.05);for(const m of G.men()){if(!m.cr)continue;const on=!m.s&&m.z>a+.3&&m.z<b-.3;if(on&&!S.get(m))cross++;S.set(m,on);if(!m.s){W.delete(m);continue}if(!W.has(m))W.set(m,i);longest=Math.max(longest,(i-W.get(m))*.05)}bump()}"
                  "const I=new Image();I.src='pic/'+T+'-g.webp';await I.decode();const C=G.ly()[0],w=C.width,h=C.height,px=(e,...q)=>{const c=document.createElement('canvas');c.width=w;c.height=h;const g=c.getContext('2d');g.drawImage(e,...q);return g.getImageData(0,0,w,h).data},A=px(I,0,0,1800,600,0,0,w,h),B=px(I,0,600,1800,600,0,0,w,h),V=new Uint8Array(w*h);"
                  "for(const q of G.nb().w)if(q.cov)for(let y=Math.ceil(q.y0*h);y<q.y1*h;y++)for(let x=Math.ceil(q.x0*w);x<q.x1*w;x++)V[y*w+x]=1;let seen=0,out=0;"
                  "for(let n=0;n<6;n++){G.adv(1.5);G.fit();const d=px(C,0,0);for(let p=0;p<V.length;p++)if(d[p*4+3]>60){seen++;if(Math.max(A[p*4+3],B[p*4+3])<150||V[p]&&A[p*4+3]<150)out++}}"
                  "return {min:i/1200,cross,longest,seen,out,hit:hit/(i/1200),stuck}")
        ok('거리 그림이 켜지지 않음', not r.get('no'), t)
        if r.get('no'): return
        ok('사람이 횡단보도를 건너지 않음', r['cross'] >= 2 * r['min'], f'{t} {r}')
        ok('횡단보도에서 너무 오래 기다림', r['longest'] < 90, f'{t} {r}')
        ok('사람끼리 겹쳐 걸음', r['hit'] < 15 and r['stuck'] < 12, f'{t} {r}')
        ok('건물 안 사람이 창밖에 그려짐', r['seen'] > 300 and r['out'] <= r['seen'] * .002, f'{t} {r}')
        # 감추기를 누르면 차와 사람이 사라지고, 다시 누르면 돌아온다
        h = c.run("const L=document.querySelector('#wsf .lay'),B=document.querySelector('.moc [data-obb]'),o=()=>+getComputedStyle(L).opacity,r=[o()];for(let n=0;n<2;n++){B.click();await wait(2500);r.push(o())}return r")
        ok('차·사람 감추기가 안 됨', h == [1, 0, 1], f'{t} {h}')
        ok('거리 오류', not c.errors, f'{t} {c.errors[:2]}')


def main():
    start = time.time(); size = files()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=SITE)); server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    with ThreadPoolExecutor(4) as pool:
        jobs = {f'화면 {t}': pool.submit(screens, base, t) for t in TYPES}; jobs['등록'] = pool.submit(register, base)
        for name, j in jobs.items():
            try: j.result()
            except Exception as e: ok(name, False, f'{type(e).__name__}: {e}')
    # 움직이는 그림은 무거워서 두 개씩만 연다
    local = 'file://' + urllib.parse.quote(SITE); some = os.environ.get('MOTION') or 'tertiary longterm'
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(motion, b, 'practice.html', t, True) for b in (base, local) for t in some.split()] + [pool.submit(street, base, t) for t in TYPES]
        for j in jobs:
            try: j.result()
            except Exception as e: ok('움직이는 그림', False, f'{type(e).__name__}: {e}')
    server.shutdown()
    line = f'검사 {count[0]}개, 통과 {count[0]-len(fails)}개, 실패 {len(fails)}개 (전체 {size/1e6:.0f}MB, {time.time()-start:.0f}초)'
    print(line); [print('  실패:', f) for f in fails[:40]]
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf8').write(f'### {line}\n' + ''.join(f'- {f}\n' for f in fails[:40]))
    sys.exit(bool(fails))


if __name__ == '__main__':
    main()
