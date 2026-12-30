import json
from pathlib import Path
from shutil import which
from subprocess import run
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import Request, urlopen

from app import Workflow, serve


def screenshot(url, name, size):
    browser = which('google-chrome') or which('chromium') or which('chromium-browser')
    if not browser:
        print('Chrome unavailable. Skipped PNG refresh.')
        return
    Path('assets').mkdir(exist_ok=True)
    with TemporaryDirectory() as profile:
        target = Path(profile) / name
        run([browser, '--headless', '--disable-background-networking', '--no-first-run',
             '--disable-dev-shm-usage', '--hide-scrollbars', '--virtual-time-budget=3000',
             f'--user-data-dir={profile}', f'--window-size={size}', f'--screenshot={target}', url],
            check=True, timeout=30, capture_output=True)
        Path('assets', name).write_bytes(target.read_bytes())


def replay(base):
    with urlopen(base + '/health', timeout=5) as response:
        assert json.load(response)['status'] == 'ok'
    results = []
    lines = []
    for case in json.loads(Path('cases/query.json').read_text(encoding='utf-8')):
        expected = case.pop('expected')
        request = Request(base + '/query', json.dumps(case).encode(), {'Content-Type': 'application/json'})
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        if result['status'] != expected:
            raise RuntimeError(result)
        results.append({'input': case, 'output': result})
        lines.append(f"{result['trace_id']}  {case['question']}  [{result['status']}]  {result['answer']}")
    log = '\n'.join(lines) + '\n'
    print(log, end='')
    Path('out/demo-transcript.txt').write_text(log, encoding='utf-8')
    Path('out/result.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    with serve(0, Workflow()) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            replay(base)
            screenshot(base + '/#preview', 'demo-output.png', '1220,820')
        finally:
            server.shutdown()
