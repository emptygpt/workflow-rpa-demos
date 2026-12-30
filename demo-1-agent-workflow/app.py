import csv
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import Protocol
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
ORDER = re.compile(r'(?<![A-Z0-9-])SO-\d{4}(?![A-Z0-9-])')
MONEY = re.compile(r'[0-9]{1,10}\.\d{2}')


class ChatCompletions(Protocol):
    """Optional chat.completions.create interface for ranking FAQ topics."""

    def create(self, *, model: str, messages: list[dict[str, str]]) -> object: ...


def retrieve(question, policies, client=None, model=''):
    topic = next((key for key in policies if any(word in question for word in key.split())), '')
    if not topic and client:
        response = client.create(model=model, messages=[
            {'role': 'system', 'content': '只返回一个最相关的完整标题，无法匹配返回空串。\n' + '\n'.join(policies)},
            {'role': 'user', 'content': question},
        ])
        topic = response.choices[0].message.content.strip()
    if topic in policies:
        return {'topic': topic.split()[0], 'text': policies[topic]}
    return None


def lookup(path, order_id):
    with path.open(encoding='utf-8', newline='') as data:
        return [row for row in csv.DictReader(data) if row['order_id'] == order_id]


def consistent(row):
    if not row.get('status') or not re.fullmatch(r'[1-9][0-9]{0,5}', row.get('quantity') or ''):
        return False
    if not all(MONEY.fullmatch(row.get(key) or '') for key in ('unit_price', 'total')):
        return False
    return int(row['quantity']) * Decimal(row['unit_price']) == Decimal(row['total'])


class Workflow:
    def __init__(self, data=ROOT / 'data', out=ROOT / 'out', client: ChatCompletions | None = None, model=''):
        self.orders = data / 'orders.csv'
        sections = (data / 'kb_policies.md').read_text(encoding='utf-8').split('## ')
        self.policies = dict(section.strip().split('\n', 1) for section in sections if section.strip())
        self.client = client
        self.model = model
        self.sessions = {}
        self.lock = Lock()
        out.mkdir(parents=True, exist_ok=True)
        self.log = out / 'run.log'

    def query(self, payload):
        with self.lock:
            result = self._resolve(payload if isinstance(payload, dict) else {})
            result['trace_id'] = uuid4().hex
            result['valid'] = result['status'] == 'ok'
            event = {'time': datetime.now(timezone.utc).isoformat(), **result}
            with self.log.open('a', encoding='utf-8') as audit:
                audit.write(json.dumps(event, ensure_ascii=False) + '\n')
            return result

    def _resolve(self, payload):
        session, question = payload.get('session_id'), payload.get('question')
        result = dict(order=None, knowledge=None, trace=[])

        def finish(status, answer):
            result['trace'].append({'step': '校验结果', 'value': status})
            return dict(result, status=status, answer=answer)

        if not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', session):
            return finish('invalid_input', '请提供有效的会话编号。')
        if not isinstance(question, str) or not question.strip() or len(question) > 500:
            return finish('invalid_input', '请输入 1 至 500 字的订单问题。')
        text = question.upper()
        ids = set(ORDER.findall(text))
        if len(ids) > 1 or 'SO-' in ORDER.sub('', text) or (not ids and re.search(r'\d{4,}', text)):
            self.sessions.pop(session, None)
            return finish('invalid_order', '请一次输入一个订单号，格式如 SO-1042。')
        order_id = next(iter(ids), self.sessions.get(session))
        if not order_id:
            return finish('missing_order', '请补充订单号，例如 SO-1042。')
        self.sessions.pop(session, None)
        rows = lookup(self.orders, order_id)
        result['trace'].extend([
            {'step': '输入订单' if ids else '会话记忆', 'value': order_id},
            {'step': '查询订单表', 'value': f'orders.csv · {len(rows)} 条'},
        ])
        if not rows:
            return finish('not_found', '未找到该订单，请核对订单号或联系人工客服。')
        if len(rows) > 1:
            return finish('duplicate', '命中重复订单，已暂停答复，请人工核对。')
        row = rows[0]
        if not consistent(row):
            return finish('inconsistent', '数量、单价或订单总额异常，请人工核对。')
        policy = retrieve(question, self.policies, self.client, self.model)
        result['knowledge'] = policy
        result['trace'].append({'step': '检索知识库', 'value': policy['topic'] if policy else '无匹配条款'})
        result['order'] = row
        self.sessions[session] = order_id
        if len(self.sessions) > 1024:
            self.sessions.pop(next(iter(self.sessions)))
        answer = f"{order_id} {row['status']}，合计 ¥{row['total']}。"
        if policy:
            answer += policy['text']
        return finish('ok', answer)


class Handler(BaseHTTPRequestHandler):
    def send(self, body, status=200, kind='application/json'):
        if kind == 'application/json':
            body = json.dumps(body, ensure_ascii=False)
        data = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/':
            self.send((ROOT / 'index.html').read_text(encoding='utf-8'), kind='text/html')
        elif path == '/health':
            self.send({'status': 'ok'})
        else:
            self.send({'error': 'not_found'}, 404)

    def do_POST(self):
        if urlsplit(self.path).path != '/query':
            return self.send({'error': 'not_found'}, 404)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 16384:
                return self.send({'error': 'invalid_size'}, 413)
            payload = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            return self.send({'error': 'invalid_json'}, 400)
        self.send(self.server.workflow.query(payload))


def serve(port=18761, workflow=None):
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.workflow = workflow or Workflow()
    return server


if __name__ == '__main__':
    with serve() as server:
        print('http://127.0.0.1:18761/', flush=True)
        server.serve_forever()
