from html import escape
from pathlib import Path
from shutil import which
from subprocess import run
from tempfile import TemporaryDirectory

from src.engine import SAMPLE, audit_report, run_file

OUT = Path('out')
LABELS = {'verified': '核对通过', 'blocked': '重复拦截', 'rejected': '拒单', 'review': '待复核'}
REASONS = {
    'matched': '凭证号与金额一致', 'duplicate': '账本已有凭证号', 'missing_amount': '缺少金额',
    'missing_customer': '缺少客户编号', 'invalid_tax_id': '税号格式错误', 'business_rejected': '业务拒单，期间已关闭',
    'amount_mismatch': '回读金额有差异', 'number_mismatch': '回读凭证号有差异',
    'popup_timeout': '弹窗超时', 'network_timeout': '网络超时',
}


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


def table_row(row):
    status = row['status']
    reason = REASONS.get(row['reason'], row['reason'])
    if row['retries']:
        delays = ' / '.join(f"{step['delay_s']}s" for step in row['retries'])
        reason = REASONS[row['retries'][0]['error']] + '，退避 ' + delays
    values = [row['line'], row['number'], row['amount'], row['submit_calls'], row['read_number'],
              row['read_amount'], LABELS[status], reason]
    cells = ''.join('<td>' + escape(str(value)) + '</td>' if value != '' else '<td>—</td>' for value in values)
    return f'<tr class="{status}">{cells}</tr>'


def section(batch, index):
    summary = batch['summary']
    numbers = ''.join(f'<span class="{key}">{label} <b>{summary[key]}</b></span>' for key, label in LABELS.items())
    rows = ''.join(table_row(row) for row in batch['rows'])
    return f'''<section id="batch{index}">
    <div class="summary">{numbers}<span>模拟提交 <b>{summary['submit_calls']}</b></span>
    <span>重试 <b>{summary['retries']}</b></span></div>
    <div class="scroll"><table><thead><tr><th>行</th><th>凭证号</th><th>金额 / 元</th><th>提交次数</th>
    <th>回读凭证号</th><th>回读金额</th><th>处理结果</th><th>核对记录</th></tr></thead>
    <tbody>{rows}</tbody></table></div></section>'''


if __name__ == '__main__':
    with TemporaryDirectory() as work:
        ledger = Path(work) / 'ledger.sqlite3'
        first = run_file(SAMPLE, ledger)
        replay = run_file(SAMPLE, ledger)
        if replay['summary']['submit_calls']:
            raise RuntimeError('Replay attempted a second save')
        audit_report(Path(work), first, replay)
        OUT.mkdir(exist_ok=True)
        for name in ('idempotency.log', 'run_report.json', 'rejected.csv'):
            (OUT / name).write_bytes((Path(work) / name).read_bytes())
    template = Path('report.html').read_text(encoding='utf-8')
    page = template.replace('<!-- batches -->', section(first, 1) + section(replay, 2))
    page = page.replace('{total}', str(first['summary']['total']))
    page = page.replace('{calls}', str(replay['summary']['submit_calls']))
    report = OUT / 'report.html'
    report.write_text(page, encoding='utf-8')
    screenshot(report.resolve().as_uri(), 'demo-report.png', '1250,875')
