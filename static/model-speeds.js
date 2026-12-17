'use strict';
const rows = document.getElementById('speed-rows');
const notice = document.getElementById('report-status');
function render(models) {
  rows.replaceChildren(...models.map(model => {
    const tr = document.createElement('tr');
    const name = document.createElement('th');
    name.scope = 'row';
    name.append(document.createTextNode(`Model ${model.id}`));
    const detail = document.createElement('small');
    detail.textContent = model.name;
    name.append(detail);
    tr.append(name);
    const values = [model.capability];
    if (model.speed) values.push(
      `${model.speed.avg_seconds.toFixed(2)} s`,
      `${model.speed.min_seconds.toFixed(2)} s`,
      `${model.speed.max_seconds.toFixed(2)} s`,
      model.speed.count, model.speed.live_count);
    else values.push('Not measured', '—', '—', '0', '0');
    for (const value of values) {
      const td = document.createElement('td');
      td.textContent = String(value);
      tr.append(td);
    }
    return tr;
  }));
}
async function refresh() {
  try {
    const response = await fetch('/api/model/catalog', {credentials:'same-origin'});
    if (response.status === 401) {
      rows.replaceChildren();
      notice.textContent = 'Sign in through the chatbot to view this report.';
      return;
    }
    if (!response.ok) throw new Error('Unavailable');
    render((await response.json()).models);
    notice.textContent = 'Updates every 10 seconds while this page is visible.';
  } catch {
    notice.textContent = 'Could not refresh. Showing the last recorded values.';
  }
}
setInterval(() => {if (!document.hidden) refresh();}, 10000);
document.addEventListener('visibilitychange', () => {if (!document.hidden) refresh();});
