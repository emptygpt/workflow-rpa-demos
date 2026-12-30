import json
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
import yaml

from app import ROOT, Workflow, serve


@pytest.fixture
def flow(tmp_path):
    return Workflow(out=tmp_path)


def ask(flow, text, session='one'):
    return flow.query({'session_id': session, 'question': text})


def test_session_and_citations(flow):
    assert ask(flow, '查 so-1042')['order']['total'] == '298.00'
    assert ask(flow, '如何退货', 'two')['status'] == 'missing_order'
    follow = ask(flow, '如何退货')
    assert follow['order']['order_id'] == 'SO-1042'
    assert '7 天' in follow['knowledge']['text']
    assert follow['trace'][0]['step'] == '会话记忆'
    assert ask(flow, '新问题')['knowledge'] is None


@pytest.mark.parametrize('text,status', [('SO-9999', 'not_found'), ('SO-1044', 'duplicate'),
                                         ('SO-1045', 'inconsistent'), ('SO-101', 'invalid_order'),
                                         ('SO-1042 SO-1043', 'invalid_order')])
def test_fail_closed(flow, text, status):
    ask(flow, 'SO-1042')
    result = ask(flow, text)
    assert result['status'] == status
    assert not result['valid'] and result['order'] is None
    assert ask(flow, '订单呢')['status'] == 'missing_order'


@pytest.mark.parametrize('payload', [{}, [], {'session_id': 'one', 'question': '  '},
                                     {'question': 'SO-1042'}, {'session_id': 1, 'question': []}])
def test_invalid(flow, payload):
    assert flow.query(payload)['status'] == 'invalid_input'


def test_adapter_bound_to_faq(flow):
    class Client:
        def create(self, *, model, messages):
            assert model == 'local' and messages[1]['content'] == 'SO-1042'
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='unknown'))])

    flow.client = Client()
    flow.model = 'local'
    assert ask(flow, 'SO-1042')['knowledge'] is None


def test_http_cases_and_audit(flow):
    with serve(0, flow) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            assert '订单问答' in urlopen(base).read().decode()
            assert json.load(urlopen(base + '/health')) == {'status': 'ok'}
            with pytest.raises(HTTPError) as error:
                urlopen(base + '/query', b'bad')
            assert error.value.code == 400
            cases = json.loads((ROOT / 'cases/query.json').read_text(encoding='utf-8'))
            for case in cases:
                expected = case.pop('expected')
                with urlopen(base + '/query', json.dumps(case).encode()) as response:
                    result = json.load(response)
                assert result['status'] == expected and result['valid'] == (expected == 'ok')
        finally:
            server.shutdown()
    events = [json.loads(line) for line in flow.log.read_text(encoding='utf-8').splitlines()]
    assert len(events) == len({e['trace_id'] for e in events}) == len(cases)
    assert all('question' not in e for e in events)


def test_workflows():
    graph = json.loads((ROOT / 'workflows/n8n-order-agent-workflow.json').read_text())
    nodes = {n['name']: n for n in graph['nodes']}
    branches = graph['connections']['Validation Guard']['main']
    assert [nodes[b[0]['node']]['parameters']['options']['responseCode'] for b in branches] == [200, 422]
    dsl = yaml.safe_load((ROOT / 'workflows/dify-order-agent-dsl.yml').read_text(encoding='utf-8'))
    graph = dsl['workflow']['graph']
    nodes = graph['nodes']
    assert [node['data']['type'] for node in nodes] == ['start','knowledge-retrieval','code','http-request','answer']
    assert [(edge['source'], edge['target']) for edge in graph['edges']] == [
        (start['id'], end['id']) for start, end in zip(nodes, nodes[1:])]
    assert nodes[3]['data']['url'].endswith('/query')
    compile(nodes[2]['data']['code'], 'payload', 'exec')


def test_topic_priority(flow):
    assert ask(flow, '查询 "SO-1042"')['knowledge']['topic'] == '订单'
    assert ask(flow, '这笔订单怎么退货？')['knowledge']['topic'] == '退货'
    assert ask(flow, '订单可以开票吗？')['knowledge']['topic'] == '发票'
