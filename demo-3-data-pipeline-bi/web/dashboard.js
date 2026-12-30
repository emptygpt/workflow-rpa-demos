'use strict';
const $ = selector => document.querySelector(selector);
const labels = {normal: '正常', alert: '告警', offline: '离线'};
const format = value => value.toLocaleString('en-US');
let statusFilter = '';
let page = 1;
let requestId = 0;
let trend = [];

async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function showError(error) {
  $('#error').textContent = error.message || '读取失败，请刷新页面';
  $('#error').hidden = false;
}

function sparkline(key, values) {
  const max = Math.max(1, ...values);
  const points = values.map((v, i) => `${i * 100 / Math.max(1, values.length - 1)},${34 - 30 * v / max}`).join(' ');
  return `<svg class="spark" viewBox="-2 0 104 42" aria-hidden="true">
    <defs><linearGradient id="${key}" x2="0" y2="1">
      <stop stop-color="currentColor" stop-opacity=".2"/>
      <stop offset="1" stop-color="currentColor" stop-opacity="0"/>
    </linearGradient></defs>
    <polygon points="0,42 ${points} 100,42" fill="url(#${key})"/>
    <polyline points="${points}" stroke="currentColor" fill="none" stroke-linejoin="round" stroke-width="2.4"/>
  </svg>`;
}

function metrics(kpi, daily) {
  const cards = [
    ['kwh', '累计用电量', 'kWh', '全站点合计', 'M14 2 4 14h7l-1 8 10-13h-7z'],
    ['total', '采集记录', '条', `覆盖 ${kpi.devices} 台设备`, 'M4 5a8 3 0 1 0 16 0a8 3 0 1 0-16 0v14a8 3 0 0 0 16 0V5M4 12a8 3 0 0 0 16 0'],
    ['alerts', '高温告警', '条', `告警率 ${kpi.alert_rate}%`, 'M12 3 2 21h20zM12 10v4m0 3v.3'],
    ['offline', '离线记录', '条', `占比 ${(100 * kpi.offline / (kpi.total || 1)).toFixed(1)}%`, 'M3 3l18 18M2 8q2-2 4-2m4-1q7-1 12 3M5 12q3-2 5-2m5 0 4 2M9 16q3-2 6 0m-3 4v.1']
  ];
  const colors = ['energy-card', 'normal', 'alert', 'offline'];
  let count = 0;
  const running = daily.map(day => count += day.total);
  $('#metrics').innerHTML = cards.map(([key, label, unit, caption, icon], i) => {
    const values = key === 'total' ? running : daily.map(day => day[key]);
    return `<article class="metric ${colors[i]}">
      <p><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icon}"/></svg>${label}</p>
      <strong>${format(kpi[key])}<small>${unit}</small></strong><small>${caption}</small>
      ${sparkline('curve-' + key, values.slice(-14))}</article>`;
  }).join('');
}

function energyChart() {
  const width = $('#energy').clientWidth;
  if (!width || !trend.length) return;
  const days = trend.slice(-Math.min(10, Math.floor((width - 32) / 38)));
  const peak = Math.max(1, ...days.map(d => d.kwh));
  const step = 10 ** Math.max(0, Math.floor(Math.log10(peak)) - 1);
  const top = Math.ceil(peak / (step * 4)) * step * 4;
  const left = Math.max(35, String(top).length * 8 + 6);
  const slot = (width - left) / days.length;
  let svg = '';
  for (let tick = 0; tick <= 4; tick++) {
    const y = 16 + tick * 29;
    svg += `<line x1="${left}" x2="${width}" y1="${y}" y2="${y}" stroke="#dce4ee" stroke-dasharray="3 3"/>
      <text x="${left - 7}" y="${y + 4}" text-anchor="end">${top * (4 - tick) / 4}</text>`;
  }
  days.forEach(({date, kwh}, index) => {
    const x = left + slot * (index + 0.5);
    const bar = Math.min(32, slot * 0.56);
    const height = 116 * kwh / top;
    const label = String(kwh).length * 8 < slot ? kwh : '';
    svg += `<g><title>${date}　${kwh} kWh</title>
      <rect x="${x - bar / 2}" y="${132 - height}" width="${bar}" height="${height}" rx="4"/>
      <text class="reading" x="${x}" y="${125 - height}">${label}</text>
      <text x="${x}" y="153">${date.slice(5).replace('-', '/')}</text></g>`;
  });
  $('#energy').innerHTML = `<svg role="img" aria-label="最近 ${days.length} 个采集日用电量" text-anchor="middle">${svg}</svg>`;
}

function distribution(status, total) {
  let offset = 0;
  let arcs = '';
  let legend = '';
  for (const [key, label] of Object.entries(labels)) {
    const percent = 100 * status[key] / (total || 1);
    const span = Math.max(0, percent - (percent === 100 ? 0 : 0.8));
    arcs += `<circle cx="72" cy="72" r="60" fill="none" stroke="var(--${key})" stroke-width="17"
        pathLength="100" stroke-dasharray="${span} 100" stroke-dashoffset="${-offset}"/>`;
    offset += percent;
    legend += `<div class="legend ${key}">${label}<b>${status[key]}</b><small>${percent.toFixed(1)}%</small></div>`;
  }
  $('#distribution').innerHTML = `<svg viewBox="0 0 144 144" text-anchor="middle" aria-hidden="true">
    <g transform="rotate(-90 72 72)">${arcs}</g>
    <text x="72" y="72" font-weight="bold" font-size="30" fill="#152943">${total}</text>
    <text x="72" y="94" font-size="13" fill="#5d7088">总记录</text></svg><div class="legend-list">${legend}</div>`;
}

async function refreshSummary() {
  const {kpi, daily, sites, status} = await request('/api/summary');
  $('#period').textContent = `${kpi.first_day} 至 ${kpi.last_day}　·　${kpi.stations} 个站点`;
  metrics(kpi, daily);
  trend = daily;
  energyChart();
  distribution(status, kpi.total);
  $('#ranking').replaceChildren(...sites.map(({site, kwh}) => {
    const row = document.createElement('div');
    row.className = 'rank';
    const ratio = 100 * kwh / (sites[0].kwh || 1);
    row.innerHTML = `<span></span><svg aria-hidden="true"><rect width="${ratio}%" height="8" rx="3" fill="#527ff4"/></svg><b>${format(kwh)}</b>`;
    row.firstChild.textContent = site;
    return row;
  }));
}

async function records(target = 1) {
  const id = ++requestId;
  const params = new URLSearchParams({status: statusFilter, q: $('#search').value.trim()});
  $('#export').href = '/api/export.csv?' + params;
  try {
    const data = await request(`/api/records?${params}&page=${target}`);
    if (id !== requestId) return;
    page = data.page;
    $('#rows').replaceChildren(...data.items.map(item => {
      const row = document.createElement('tr');
      const temp = item.online ? item.temp_c : '—';
      for (const value of [item.device, item.site, item.date, temp, format(item.kwh)]) {
        row.insertCell().textContent = value;
      }
      if (item.status === 'alert') row.cells[3].className = 'hot';
      const badge = document.createElement('span');
      badge.className = 'state ' + item.status;
      badge.textContent = labels[item.status];
      row.insertCell().append(badge);
      return row;
    }));
    $('#empty').hidden = Boolean(data.total);
    $('#total').textContent = `共 ${data.total} 条`;
    $('#page').textContent = `${page} / ${data.pages}`;
    $('#prev').disabled = page === 1;
    $('#next').disabled = page === data.pages;
  } catch (error) {
    if (id === requestId) showError(error);
  }
}

async function importFile(file) {
  $('#error').hidden = $('#report').hidden = true;
  $('#sample').disabled = $('#upload').disabled = true;
  try {
    const body = file || await fetch('/sample.csv').then(response => response.blob());
    const data = await request('/api/import', {method: 'POST', headers: {'Content-Type': 'text/csv'}, body});
    $('#result').textContent = `导入完成　新增 ${data.inserted} 条　重复 ${data.duplicates} 条　拒收 ${data.rejected.length} 条`;
    $('#issues').replaceChildren(...data.rejected.map(({line, device, reason}) => {
      const issue = document.createElement('p');
      issue.textContent = `第 ${line} 行　${device}　${reason}`;
      return issue;
    }));
    await Promise.all([refreshSummary(), records()]);
    $('#report').hidden = false;
    if (matchMedia('(max-width: 680px)').matches) $('#report').scrollIntoView();
  } catch (error) {
    showError(error);
  } finally {
    $('#sample').disabled = $('#upload').disabled = false;
    $('#file').value = '';
  }
}

$('#sample').onclick = () => importFile();
$('#upload').onclick = () => $('#file').click();
$('#file').onchange = event => {
  if (event.target.files.length) importFile(event.target.files[0]);
};
$('#dismiss').onclick = () => { $('#report').hidden = true; };
$('#prev').onclick = () => records(page - 1);
$('#next').onclick = () => records(page + 1);
$('#search').oninput = () => records();
for (const button of document.querySelectorAll('#filters button')) {
  button.onclick = () => {
    statusFilter = button.dataset.status;
    for (const option of button.parentElement.children) {
      option.setAttribute('aria-pressed', option === button);
    }
    records();
  };
}
new ResizeObserver(energyChart).observe($('#energy'));
Promise.all([refreshSummary(), records()]).catch(showError);
