'use strict';
const campaign = document.getElementById('campaign');
const results = document.getElementById('results');
const shown = (value, unit = '') => value == null ? '—' : value + unit;
async function refresh() {
  try {
    const response = await fetch('/api/standardized-benchmarks', {cache: 'no-store'});
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const data = await response.json();
    campaign.textContent = data.updated
      ? data.model + ' · Updated ' + new Date(data.updated).toLocaleString()
      : 'Waiting for the first run.';
    const rows = [];
    for (const suite of data.suites) {
      for (const gpu of suite.gpus.length ? suite.gpus : [{}]) {
        const row = document.createElement('tr');
        const cells = [
          [suite.name, suite.version].filter(Boolean).join(' '),
          shown(gpu.gpu), suite.error ? suite.state + ' · ' + suite.error : suite.state,
          gpu.complete == null ? shown(suite.total) : gpu.complete + '/' + suite.total,
          shown(gpu.pass_at_1, '%'), shown(gpu.elapsed, ' s'), shown(gpu.decode_tps),
          shown(gpu.peak_package, ' °C'), shown(gpu.peak_vram, ' °C'),
          shown(gpu.peak_rpm), shown(gpu.correctable_pcie)
        ];
        for (const value of cells) {
          const td = document.createElement('td');
          td.textContent = value;
          row.append(td);
        }
        rows.push(row);
      }
    }
    results.replaceChildren(...rows);
  } catch (error) {
    campaign.textContent = 'Results could not be refreshed. ' + error.message;
  }
}
refresh();
setInterval(refresh, 10000);
