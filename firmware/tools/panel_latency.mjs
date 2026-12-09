// Mede, num navegador de verdade, o atraso entre a resposta de /data que muda
// o estado de detecção e a mudança efetiva do card de alarme na página — o
// "< 2 s da detecção" do DoD da tarefa 4.6 (WBS 4.6, issue #28).
//
// O que esta medição cobre, e o que não cobre: o servidor aqui faz o papel do
// ESP32, então o número é o termo do painel (espera por um poll + round-trip
// de /data + render). O termo que falta até a transição registrada pelo
// backend é o round-trip planta → backend, que o relatório do Gate 1 → 2 já
// mede (mediana < 200 ms) e que o ensaio do Gate 4 → 5 registra junto dos
// alarmes. Somados, os dois cabem no orçamento; a soma real, com o ESP32 e o
// Wokwi, é do ensaio do gate, não deste harness.
//
// A página é lida de dashboard_view.cpp, sem cópia, pelo mesmo motivo de
// tools/test_dashboard.cjs: é a página servida que tem de ser medida.
//
// Uso:
//   node tools/panel_latency.mjs --chart <caminho do chart.umd.js> [--trials 20]
//
// O Chart.js vem de um arquivo local porque o CDN não é alcançável do CI; é a
// biblioteca de verdade na versão que a página fixa (4.4.1), e não um stub,
// para que o custo de render dos dois gráficos esteja dentro da medição.
// Obtê-la:
//   curl -sL https://registry.npmjs.org/chart.js/-/chart.js-4.4.1.tgz | tar xz package/dist/chart.umd.js
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { argv, env } from 'node:process';

const arg = (name, fallback) => {
  const i = argv.indexOf('--' + name);
  return i < 0 ? fallback : argv[i + 1];
};
// O playwright não é dependência do repositório: só deste harness manual, e
// vem do ambiente (`--playwright`, `PLAYWRIGHT_MODULE` ou a resolução normal).
const pw = await import(arg('playwright', env.PLAYWRIGHT_MODULE || 'playwright'));
const { chromium } = pw.chromium ? pw : pw.default;
const chartPath = arg('chart');
if (!chartPath) {
  console.error('faltou --chart <caminho do chart.umd.js>; ver o cabeçalho deste arquivo');
  process.exit(2);
}
const trials = Number(arg('trials', '20'));
const source = readFileSync(new URL('../src/dashboard_view.cpp', import.meta.url), 'utf8');
let html = source.match(/R"html\(([\s\S]*?)\)html"/)[1];
// `--period` troca só a constante da página, para medir o que o período de
// polling dos 2 s da tarefa 2.7 custava contra o "< 2 s" do DoD da 4.6. Sem a
// opção, mede-se a página como ela é servida.
const period = Number(arg('period', '750'));
if (period !== 750) {
  // Com a vírgula: `PERIOD=750` também aparece no comentário acima da linha,
  // e trocar o comentário deixaria a medição com o período de sempre.
  const patched = html.replace('PERIOD=750,', `PERIOD=${period},`);
  if (patched === html) throw new Error('não achei PERIOD=750, na página');
  html = patched;
}
const chart = readFileSync(chartPath);

// Estado que /data responde. `served_at` é o instante em que esta resposta
// passou a ser a servida: a origem do atraso que se quer medir.
let t = 0;
let alarm = 'none';
let hypothesis = null;
let servedAt = Date.now();
const body = () => JSON.stringify({
  twin: {
    t, oil_meas: 68.4, oil_pred: 67.9, hs_meas: 83.45, hs_pred: 83.7,
    res_oil: 0.5, res_hs: -0.25, alarm, hypothesis, eligible: true,
    cusum_pos: alarm === 'none' ? 2.1 : 13.4, cusum_neg: 0,
    sigma_oil: 0.32, sigma_hs: 0.36,
  },
  reply_age_ms: 10,
  link: { sent_ok: 1000, backlog: 0, rtt_p50_ms: 45, rtt_count: 1000 },
});

// `--delay` atrasa a resposta de /data para medir o painel contra um servidor
// lento: o WebServer do ESP32 atrás do gateway do Wokwi não responde em 1 ms
// como este localhost, e com o laço em cadeia o pior caso tem de ficar em
// PERIOD + atraso, não em 2×PERIOD + atraso.
const delay = Number(arg('delay', '0'));
const server = createServer((req, res) => {
  if (req.url === '/data') {
    const answer = () => {
      res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
      res.end(body());
    };
    if (delay > 0) setTimeout(answer, delay); else answer();
    return;
  }
  res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
  res.end(html);
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const base = `http://127.0.0.1:${server.address().port}/`;

const browser = await chromium.launch({ args: ['--no-sandbox'] });
const page = await browser.newPage();
await page.route('**/chart.umd.min.js', route =>
  route.fulfill({ body: chart, contentType: 'application/javascript' }));
// Observa a classe do card: é ela que carrega a cor, e o observer dispara no
// mesmo microtask da mutação, antes do próximo quadro.
await page.addInitScript(() => {
  window.__changes = [];
  addEventListener('DOMContentLoaded', () => {
    const card = document.getElementById('alarm');
    new MutationObserver(() => window.__changes.push(
      { at: Date.now(), cls: card.className, text: document.getElementById('state').textContent }))
      .observe(card, { attributes: true, attributeFilter: ['class'] });
  });
});
await page.goto(base);
await page.waitForFunction(() => document.getElementById('alarm').className.includes('a-none'));

// Histórico cheio (300 pontos, o teto da página) antes de medir: é o estado
// estacionário real, e o render dos dois gráficos é o que mais pesa no quadro
// em que o card muda. Injetado direto nos datasets porque esperar 300 polls
// levaria 225 s; o que se quer do prefill é o custo de desenhar, não o
// caminho pelo qual os pontos chegaram.
if (argv.includes('--prefill')) {
  await page.evaluate(() => {
    for (const c of [temp, res]) {
      for (const d of c.data.datasets) {
        d.data = Array.from({ length: 300 }, (_, i) => ({ x: i / 60, y: Math.sin(i) }));
      }
      c.update();
    }
  });
}

const sleep = ms => new Promise(r => setTimeout(r, ms));
const deltas = [];
for (let i = 0; i < trials; ++i) {
  // Fase aleatória dentro do período de polling, **escalada pelo período**: uma
  // janela fixa de 150–900 ms não alcança a fase inteira de um período de 2 s,
  // e a comparação saía subamostrada — o máximo medido vinha do harness, não da
  // página (achado do Polol8).
  await sleep(Math.random() * period);
  t += 60;
  alarm = i % 2 === 0 ? 'critical' : 'none';
  hypothesis = alarm === 'none' ? null : 'cooling_loss';
  servedAt = Date.now();
  const want = alarm === 'none' ? 'a-none' : 'a-crit';
  const start = servedAt;
  await page.waitForFunction(
    cls => window.__changes.some(c => c.cls.includes(cls)),
    want, { timeout: 5000 });
  const at = await page.evaluate(
    cls => window.__changes.find(c => c.cls.includes(cls)).at, want);
  await page.evaluate(() => { window.__changes = []; });
  deltas.push(at - start);
}
await browser.close();
server.close();

deltas.sort((a, b) => a - b);
const q = p => deltas[Math.min(deltas.length - 1, Math.floor(p * deltas.length))];
console.log(JSON.stringify({
  trials: deltas.length, min_ms: deltas[0], p50_ms: q(0.5), p95_ms: q(0.95),
  max_ms: deltas[deltas.length - 1], deltas_ms: deltas,
}, null, 1));
