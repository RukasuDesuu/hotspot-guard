// Executa o JavaScript embarcado sem dependências: DOM e Chart só registram saídas.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../src/dashboard_view.cpp'), 'utf8');
const script = source.match(/<script>\n([\s\S]*?)<\/script>/)[1];
const sample = t => ({ t, oil_meas: 68.4, oil_pred: 67.9, hs_meas: 83.45,
  hs_pred: 83.7, res_oil: 0.5, res_hs: -0.25 });
const response = (t = 60, age = 0) => ({ twin: sample(t), reply_age_ms: age,
  link: { sent_ok: 1, backlog: 0, rtt_p50_ms: 45, rtt_count: 1 } });

async function page(data = response()) {
  const charts = [], elements = {};
  let themeChanged;
  const state = { data, requests: 0, colors: { '--muted': '#666', '--line': '#ddd' } };
  const context = {
    document: { documentElement: {}, getElementById(id) { return elements[id] ??= {}; } },
    getComputedStyle: () => ({ getPropertyValue: key => state.colors[key] }),
    matchMedia: () => ({ addEventListener(event, fn) { themeChanged = fn; } }),
    Chart: class {
      static defaults = {};
      constructor(el, config) {
        this.data = config.data;
        const color = this.constructor.defaults.color;
        const scale = () => ({ticks: {color}, title: {color}, grid: {}, border: {}});
        this.options = {plugins: {legend: {labels: {color}}}, scales: {x: scale(), y: scale()}};
        charts.push(this);
      }
      update() {}
    },
    fetch: async () => { state.requests++; return { ok: true, json: async () => state.data }; },
    setInterval(fn, ms) { assert.equal(ms, 2000); },
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  await new Promise(resolve => setImmediate(resolve));
  return { context, charts, elements, state, changeTheme: () => themeChanged(),
    poll: () => vm.runInContext('poll()', context) };
}

test('a resposta antiga é sinalizada mesmo com ESP32 acessível e t repetido', async () => {
  const p = await page();
  assert.doesNotMatch(p.elements.status.textContent, /desatualiz/i);
  p.state.data = response(60, 7000);
  await p.poll();
  assert.match(p.elements.status.textContent, /desatualiz/i);
  assert.equal(p.charts[0].data.datasets[0].data.length, 1);
  p.state.data = response(120);
  await p.poll();
  assert.doesNotMatch(p.elements.status.textContent, /desatualiz/i);
});

test('RTT não medido aparece como travessão e uma medição real é exibida', async () => {
  const data = response();
  data.twin = null;
  data.reply_age_ms = null;
  data.link.rtt_count = data.link.rtt_p50_ms = 0;
  const p = await page(data);
  assert.match(p.elements.status.textContent, /Aguardando/);
  assert.match(p.elements.status.textContent, /RTT p50 —/);
  assert.doesNotMatch(p.elements.status.textContent, /0 ms/);
  p.state.data = response();
  await p.poll();
  assert.match(p.elements.status.textContent, /RTT p50 45 ms/);
});

test('gráficos seguem as cores CSS e uma troca de tema do sistema', async () => {
  const p = await page();
  assert.equal(p.context.Chart.defaults.color, '#666');
  assert.equal(p.context.Chart.defaults.borderColor, '#ddd');
  p.state.colors = { '--muted': '#9a9a9a', '--line': '#555' };
  p.changeTheme();
  assert.equal(p.context.Chart.defaults.color, '#9a9a9a');
  assert.equal(p.context.Chart.defaults.borderColor, '#555');
  for (const c of p.charts) {
    assert.equal(c.options.plugins.legend.labels.color, '#9a9a9a');
    assert.equal(c.options.scales.x.ticks.color, '#9a9a9a');
    assert.equal(c.options.scales.x.title.color, '#9a9a9a');
    assert.equal(c.options.scales.y.grid.color, '#555');
    assert.equal(c.options.scales.y.border.color, '#555');
  }
});

test('página explica as amostras intermediárias omitidas, inclusive no backlog', () => {
  assert.match(source, /[Vv]isão parcial/);
  assert.match(source, /[Aa]mostras intermediárias[^<]*backlog/);
});

test('curvas usam a mesma resposta, deduplicam e limitam o histórico a 300 pontos', async () => {
  const p = await page();
  assert.equal(p.charts[0].data.datasets[0].data[0].y, 68.4);
  assert.equal(p.charts[1].data.datasets[1].data[0].y, -0.25);
  await p.poll();
  assert.equal(p.charts[0].data.datasets[0].data.length, 1);
  for (let t = 120; t <= 18300; t += 60) {
    p.state.data = response(t);
    await p.poll();
  }
  assert.equal(p.charts[0].data.datasets[0].data.length, 300);
  p.state.data = response(0);
  await p.poll();
  assert.equal(p.charts[0].data.datasets[0].data.length, 1);
});

test('erro HTTP e falha de rede preservam o histórico e mostram a falha', async () => {
  const p = await page();
  p.context.fetch = async () => ({ ok: false, status: 500 });
  await p.poll();
  assert.match(p.elements.status.textContent, /HTTP 500/);
  p.context.fetch = async () => { throw new Error('offline'); };
  await p.poll();
  assert.match(p.elements.status.textContent, /offline/);
  assert.equal(p.charts[0].data.datasets[0].data.length, 1);
});
