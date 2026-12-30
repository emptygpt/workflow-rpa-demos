"""One SQLite ledger per company book and accounting period."""
import argparse
import csv
import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .adapters.base import Adapter, BusinessRejected, Retryable, Voucher
from .adapters.mock_kingdee import MockKingdee

SAMPLE = Path(__file__).resolve().parents[1] / 'data/sample_vouchers.csv'
ALPHABET = '0123456789ABCDEFGHJKLMNPQRTUWXY'


def valid_tax_id(value):
    if len(value) != 18 or any(c not in ALPHABET for c in value):
        return False
    weighted = sum(ALPHABET.index(c) * pow(3, i, 31) for i, c in enumerate(value[:-1]))
    return ALPHABET[-weighted % 31] == value[-1]


def validate(row):
    fields = {}
    for key in ('number', 'date', 'amount', 'tax_id', 'customer', 'category'):
        fields[key] = (row.get(key) or '').strip()
        if not fields[key]:
            raise ValueError('missing_' + key)
    number = fields['number'].upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9-]{0,39}', number):
        raise ValueError('invalid_number')
    if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,2})?', fields['amount']):
        raise ValueError('invalid_amount')
    amount = Decimal(fields['amount'])
    if amount <= 0:
        raise ValueError('invalid_amount')
    if not valid_tax_id(fields['tax_id']):
        raise ValueError('invalid_tax_id')
    try:
        day = date.fromisoformat(fields['date'])
        if day.isoformat() != fields['date']:
            raise ValueError
    except ValueError:
        raise ValueError('invalid_date') from None
    return Voucher(number, day, amount, fields['tax_id'], fields['customer'], fields['category'])


def dedupe(db, voucher):
    # Commit before touching the desktop. Even a crash leaves the number reserved.
    with db:
        cursor = db.execute('INSERT INTO ledger VALUES (?, ?, ?) ON CONFLICT(number) DO NOTHING',
                            (voucher.number, str(voucher.amount), 'pending'))
    return cursor.rowcount == 1


def retry_safe(action, voucher, trace, sleep):
    for attempt in range(3):
        try:
            return action(voucher)
        except Retryable as error:
            if attempt == 2:
                raise
            delay = 0.1 * 2 ** attempt
            trace.append({'stage': action.__name__, 'error': str(error), 'delay_s': delay})
            sleep(delay)


def execute(adapter: Adapter, voucher, result, sleep):
    try:
        retry_safe(adapter.prepare, voucher, result['retries'], sleep)
    except Retryable:
        return 'rejected', 'prepare_timeout'
    result['submit_calls'] = 1
    # Never retry save. A timeout here can mean the application already posted it.
    adapter.submit(voucher)
    return post_verify(adapter, voucher, result, sleep)


def post_verify(adapter, voucher, result, sleep):
    receipt = retry_safe(adapter.read_back, voucher, result['retries'], sleep)
    result['read_number'] = receipt.number
    result['read_amount'] = str(receipt.amount)
    if receipt.number != voucher.number:
        return 'review', 'number_mismatch'
    if receipt.amount != voucher.amount:
        return 'review', 'amount_mismatch'
    return 'verified', 'matched'


def process(db, row, adapter, sleep):
    result = dict(number=row.get('number'), amount=row.get('amount'), submit_calls=0,
                  read_number='', read_amount='', retries=[])
    try:
        voucher = validate(row)
    except ValueError as error:
        return dict(result, status='rejected', reason=str(error))
    result.update(number=voucher.number, amount=str(voucher.amount))
    if not dedupe(db, voucher):
        return dict(result, status='blocked', reason='duplicate')
    try:
        status, reason = execute(adapter, voucher, result, sleep)
    except BusinessRejected:
        status, reason = 'rejected', 'business_rejected'
    except Exception as error:
        status, reason = 'review', 'uncertain_' + type(error).__name__
    with db:
        db.execute('UPDATE ledger SET status = ? WHERE number = ?', (status, voucher.number))
    return dict(result, status=status, reason=reason)


def run_batch(rows, ledger, adapter: Adapter, sleep=time.sleep):
    with closing(sqlite3.connect(ledger, timeout=10)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS ledger '
                   '(number TEXT PRIMARY KEY, amount TEXT NOT NULL, status TEXT NOT NULL)')
        results = [dict(process(db, row, adapter, sleep), line=i) for i, row in enumerate(rows, 2)]
    counts = Counter(r['status'] for r in results)
    summary = {key: counts[key] for key in ('verified', 'blocked', 'rejected', 'review')}
    summary.update(total=len(results), submit_calls=sum(r['submit_calls'] for r in results),
                   retries=sum(len(r['retries']) for r in results))
    return {'batch': uuid4().hex, 'time': datetime.now(timezone.utc).isoformat(),
            'adapter': type(adapter).__name__, 'summary': summary, 'rows': results}


def audit_report(out, first, replay=None):
    out.mkdir(parents=True, exist_ok=True)
    report = dict(first, replay=replay)
    (out / 'run_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    with (out / 'rejected.csv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=['line', 'number', 'amount', 'status', 'reason',
                                                 'read_number', 'read_amount'], extrasaction='ignore')
        writer.writeheader()
        writer.writerows(row for row in first['rows'] if row['status'] != 'verified')
    with (out / 'idempotency.log').open('a', encoding='utf-8') as file:
        for batch in (first, replay):
            if batch:
                for row in batch['rows']:
                    event = dict(row, batch=batch['batch'], time=batch['time'])
                    file.write(json.dumps(event, ensure_ascii=False) + '\n')
                print(json.dumps(batch['summary']))


def run_file(path, ledger):
    with path.open(encoding='utf-8-sig', newline='') as file:
        rows = list(csv.DictReader(file))
    scenarios = {}
    for row in rows:
        key = (row.get('number') or '').strip().upper()
        scenarios.setdefault(key, row.get('scenario', 'normal'))
    return run_batch(rows, ledger, MockKingdee(scenarios))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Local dry-run with a persistent SQLite ledger')
    parser.add_argument('csv', type=Path, nargs='?', default=SAMPLE)
    parser.add_argument('--out', type=Path, default=Path('out/manual'))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    audit_report(args.out, run_file(args.csv, args.out / 'ledger.sqlite3'))
