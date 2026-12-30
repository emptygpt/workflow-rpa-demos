import csv
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from src.adapters.base import Retryable
from src.adapters.mock_kingdee import MockKingdee
from src.adapters.win_uia_stub import WindowsUIA
from src.engine import SAMPLE, audit_report, run_batch, validate


@pytest.fixture
def rows():
    with SAMPLE.open(encoding='utf-8') as file:
        return list(csv.DictReader(file))


def test_double_run_and_reports(rows, tmp_path):
    ledger = tmp_path / 'ledger.sqlite3'
    mock = MockKingdee({r['number']: r['scenario'] for r in rows})
    waits = []
    first = run_batch(rows, ledger, mock, waits.append)
    assert first['summary'] == dict(verified=5, blocked=1, rejected=4, review=2,
                                    submit_calls=7, retries=3, total=12)
    assert waits == [0.1, 0.1, 0.2]
    assert [r['reason'] for r in first['rows'] if r['status'] == 'review'] == [
        'amount_mismatch', 'number_mismatch']
    assert mock.preparations['V-1009'] == 1 and mock.submissions['V-1009'] == 0
    assert max(mock.submissions.values()) == 1
    fresh = MockKingdee({})
    replay = run_batch(rows, ledger, fresh)
    assert replay['summary'] == dict(verified=0, blocked=9, rejected=3, review=0,
                                     submit_calls=0, retries=0, total=12)
    assert not fresh.preparations and not fresh.submissions
    audit_report(tmp_path, first, replay)
    report = json.loads((tmp_path / 'run_report.json').read_text())
    assert report['replay'] == replay
    with (tmp_path / 'rejected.csv').open(encoding='utf-8-sig') as file:
        assert len(list(csv.DictReader(file))) == 7
    events = (tmp_path / 'idempotency.log').read_text().splitlines()
    assert len(events) == 24 and json.loads(events[-1])['batch'] == replay['batch']


@pytest.mark.parametrize('field,bad', [('amount', v) for v in ('', '-1', '0', '1.234', 'NaN', '1E2')] + [
    ('number', ' '), ('date', '2026-02-29'), ('customer', None), ('category', ''),
    ('tax_id', '91000000DEM100001Y'), ('tax_id', '123')])
def test_validation(rows, field, bad):
    with pytest.raises(ValueError, match=field):
        validate(dict(rows[0], **{field: bad}))


def test_ambiguous_save_never_repeats(rows, tmp_path):
    class LostResponse(MockKingdee):
        def submit(self, voucher):
            super().submit(voucher)
            raise Retryable('ack_timeout')

    mock = LostResponse({})
    replay = dict(rows[0], number=' v-1001 ', amount='1.00')
    result = run_batch([rows[0], replay], tmp_path / 'ledger.sqlite3', mock)
    assert [r['status'] for r in result['rows']] == ['review', 'blocked']
    assert mock.submissions['V-1001'] == 1


def test_read_only_retry(rows, tmp_path):
    class SlowRead(MockKingdee):
        def read_back(self, voucher):
            raise Retryable('network_timeout')

    waits = []
    mock = SlowRead({})
    result = run_batch(rows[:1], tmp_path / 'ledger.sqlite3', mock, waits.append)
    assert waits == [0.1, 0.2]
    assert result['rows'][0]['status'] == 'review'
    assert mock.submissions['V-1001'] == 1


def test_simultaneous_claims(rows, tmp_path):
    start = Barrier(2)

    def claim(_):
        start.wait(timeout=5)
        return run_batch(rows[:1], tmp_path / 'shared.sqlite3', MockKingdee({}))['rows'][0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, range(2)))
    assert sorted(r['status'] for r in results) == ['blocked', 'verified']
    assert sum(r['submit_calls'] for r in results) == 1


def test_interrupted_save_remains_reserved(rows, tmp_path):
    class Crash(MockKingdee):
        def submit(self, voucher):
            raise KeyboardInterrupt

    ledger = tmp_path / 'ledger.sqlite3'
    with pytest.raises(KeyboardInterrupt):
        run_batch(rows[:1], ledger, Crash({}))
    with sqlite3.connect(ledger) as db:
        assert db.execute('SELECT status FROM ledger').fetchone() == ('pending',)
    assert run_batch(rows[:1], ledger, MockKingdee({}))['summary']['blocked'] == 1


def test_windows_stub_requires_integration(rows):
    with pytest.raises(NotImplementedError):
        WindowsUIA().prepare(validate(rows[0]))
