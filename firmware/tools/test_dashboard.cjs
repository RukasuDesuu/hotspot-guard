// Executa o JavaScript embarcado sem dependências: DOM e Chart só registram saídas.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../src/dashboard_view.cpp'), 'utf8');
const script = source.match(/<script>\n([\s\S]*?)<\/script>/)[1];
const sample = (t, over = {}) => ({ t, oil_meas: 68.4, oil_pred: 67.9, hs_meas: 83.45,
  hs_pred: 83.7, res_oil: 0.5, res_hs: -0.25, alarm: 'none', hypothesis: null,
  eligible: true, cusum_pos: 2.1, cusum_neg: 0, sigma_oil: 0.32, sigma_hs: 0.36, ...over });
const response = (t = 60, age = 0, over = {}) => ({ twin: sample(t, over), reply_age_ms: age,
  link: { sent_ok: 1, backlog: 0, rtt_p50_ms: 45, rtt_count: 1 } });

async function page(data = response()) {
  const charts = [], elements = {};
  let themeChanged;
  const state = { data, requests: 0, timers: [], colors: { '--muted': '#666', '--line': '#ddd' } };
  const context = {
    document: { documentElement: {}, getElementById(id) { return elements[id] ??= {}; } },
    getComputedStyle: () => ({ getPropertyValue: key => state.colors[key] }),
    matchMedia: () => ({ addEventListener(event, fn) { themeChanged = fn; } }),
    Chart: class {
      static defaults = {};
      constructor(el, config) {
        this.data = config.data;
        this.config = config;
        const color = this.constructor.defaults.color;
        const scale = () => ({ticks: {color}, title: {color}, grid: {}, border: {}});
        // Chart.js resolve um eixo por id declarado em `scales` e um por
        // `yAxisID` de dataset, mais o `y` implícito do gráfico de linha; o
        // stub precisa dos mesmos, senão a troca de tema não cobriria o y2.
        const ids = new Set(['y', ...Object.keys(config.options.scales || {})]);
        for (const d of config.data.datasets) if (d.yAxisID) ids.add(d.yAxisID);
        this.options = {plugins: {legend: {labels: {color}}}, scales: {}};
        for (const id of ids) this.options.scales[id] = scale();
        charts.push(this);
      }
      update() {}
      isDatasetVisible(i) { return this.hidden?.[i] !== true; }
      setDatasetVisibility(i, v) { (this.hidden ??= {})[i] = !v; }
    },
    fetch: async () => { state.requests++; return { ok: true, json: async () => state.data }; },
    // A página reagenda cada busca ao fim da anterior (setTimeout em cadeia),
    // e não com setInterval: o stub registra o período e não roda o callback,
    // então o laço fica suspenso e cada teste chama poll() quando quer.
    setTimeout(fn, ms) { assert.equal(ms, 750); state.timers.push(fn); },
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
  // O eixo adimensional do CUSUM é um dos que a troca de tema tem de alcançar.
  assert.ok(p.charts[1].options.scales.y2);
  for (const c of p.charts) {
    assert.equal(c.options.plugins.legend.labels.color, '#9a9a9a');
    for (const s of Object.values(c.options.scales)) {
      assert.equal(s.ticks.color, '#9a9a9a');
      assert.equal(s.title.color, '#9a9a9a');
      assert.equal(s.grid.color, '#555');
      assert.equal(s.border.color, '#555');
    }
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

// Índices dos datasets do gráfico de resíduo, na ordem em que a página os cria.
const RES = { oil: 0, hs: 1, bandOilHi: 2, bandOilLo: 3, bandHsHi: 4, bandHsLo: 5,
  cusumPos: 6, cusumNeg: 7 };
const last = d => d.data[d.data.length - 1].y;

test('banda é ±1,96 σ centrada em zero, por canal, no gráfico do resíduo', async () => {
  const p = await page();
  const sets = p.charts[1].data.datasets;
  assert.equal(last(sets[RES.bandOilHi]), 1.96 * 0.32);
  assert.equal(last(sets[RES.bandOilLo]), -1.96 * 0.32);
  assert.equal(last(sets[RES.bandHsHi]), 1.96 * 0.36);
  assert.equal(last(sets[RES.bandHsLo]), -1.96 * 0.36);
  // Banda e resíduo no mesmo eixo em K; CUSUM num eixo adimensional próprio.
  assert.equal(sets[RES.bandOilHi].yAxisID, undefined);
  assert.equal(sets[RES.cusumPos].yAxisID, 'y2');
  assert.equal(sets[RES.cusumNeg].yAxisID, 'y2');
});

test('canal sem σ perde só a sua banda, e o passo inelegível perde só o CUSUM', async () => {
  const p = await page();
  p.state.data = response(120, 0, { sigma_oil: null });
  await p.poll();
  const sets = p.charts[1].data.datasets;
  assert.equal(last(sets[RES.bandOilHi]), null);
  assert.equal(last(sets[RES.bandOilLo]), null);
  assert.equal(last(sets[RES.bandHsHi]), 1.96 * 0.36);
  assert.equal(last(sets[RES.oil]), 0.5);
  p.state.data = response(180, 0, { eligible: false, cusum_pos: null, cusum_neg: null });
  await p.poll();
  assert.equal(last(sets[RES.cusumPos]), null);
  assert.equal(last(sets[RES.cusumNeg]), null);
  assert.equal(last(sets[RES.hs]), -0.25);
});

test('os dois acumuladores são desenhados acima de zero', async () => {
  const p = await page(response(60, 0, { cusum_pos: 3.5, cusum_neg: 7.25 }));
  const sets = p.charts[1].data.datasets;
  assert.equal(last(sets[RES.cusumPos]), 3.5);
  assert.equal(last(sets[RES.cusumNeg]), 7.25);
});

test('card muda de rótulo e de classe de cor nos três estados de alarme', async () => {
  const p = await page();
  assert.equal(p.elements.alarm.className, 'card a-none');
  assert.match(p.elements.state.textContent, /Sem alarme/);
  assert.equal(p.elements.hyp.textContent, '');
  p.state.data = response(120, 0, { alarm: 'warning', hypothesis: 'cooling_loss' });
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card a-warn');
  assert.match(p.elements.state.textContent, /Atenção/);
  assert.match(p.elements.hyp.textContent, /perda parcial de refrigeração/);
  p.state.data = response(180, 0, { alarm: 'critical', hypothesis: 'sensor_bias' });
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card a-crit');
  assert.match(p.elements.state.textContent, /Crítico/);
  assert.match(p.elements.hyp.textContent, /deriva de sensor/);
});

test('uma amostra repetida ainda atualiza o card, que não espera t novo', async () => {
  const p = await page();
  p.state.data = response(60, 0, { alarm: 'critical', hypothesis: 'aging' });
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card a-crit');
  assert.match(p.elements.hyp.textContent, /envelhecimento do óleo/);
  // E a curva segue deduplicada: o card é que não pode esperar pela amostra.
  assert.equal(p.charts[1].data.datasets[RES.oil].data.length, 1);
});

test('passo inelegível não mostra cor de alarme e diz por quê', async () => {
  const p = await page(response(60, 0, { eligible: false, alarm: 'none', cusum_pos: null,
    cusum_neg: null }));
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.state.textContent, /indispon/i);
  assert.match(p.elements.why.textContent, /carência|ensaio/i);
});

test('resposta velha e perda de link não congelam o card no último alarme', async () => {
  const p = await page(response(60, 0, { alarm: 'critical', hypothesis: 'cooling_loss' }));
  assert.equal(p.elements.alarm.className, 'card a-crit');
  p.state.data = response(60, 9000, { alarm: 'critical', hypothesis: 'cooling_loss' });
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.state.textContent, /Último estado/);
  assert.match(p.elements.why.textContent, /9 s/);
  p.context.fetch = async () => { throw new Error('offline'); };
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.state.textContent, /Último estado/);
  // E volta à cor quando a resposta é de agora outra vez.
  p.context.fetch = async () => ({ ok: true, json: async () => p.state.data });
  p.state.data = response(120, 0, { alarm: 'critical', hypothesis: 'cooling_loss' });
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card a-crit');
});

test('sem nenhuma resposta o card não afirma estado de detecção', async () => {
  const data = response();
  data.twin = null;
  data.reply_age_ms = null;
  const p = await page(data);
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.state.textContent, /Aguardando/);
  assert.equal(p.elements.hyp.textContent, '');
});

test('um nome de hipótese fora da tabela aparece cru em vez de desaparecer', async () => {
  const p = await page(response(60, 0, { alarm: 'warning', hypothesis: 'pump_cavitation' }));
  assert.match(p.elements.hyp.textContent, /pump_cavitation/);
});

test('reinício da planta limpa também a banda e o CUSUM', async () => {
  const p = await page();
  p.state.data = response(120);
  await p.poll();
  assert.equal(p.charts[1].data.datasets[RES.bandOilHi].data.length, 2);
  p.state.data = response(0);
  await p.poll();
  for (const d of p.charts[1].data.datasets) assert.equal(d.data.length, 1);
});

test('o período de polling e a marca de desatualizado são independentes', () => {
  // Na linha de constantes, não no comentário que a explica.
  assert.match(source, /PERIOD=750,STALE=6000,/);
});

test('um clique na legenda liga e desliga a banda inteira, não meia', async () => {
  const p = await page();
  const c = p.charts[1];
  const click = c.config.options.plugins.legend.onClick;
  // "±1,96 σ óleo" é o dataset 2; o 3 é o limite de baixo, sem rótulo.
  click(null, { datasetIndex: RES.bandOilHi }, { chart: c });
  assert.equal(c.isDatasetVisible(RES.bandOilHi), false);
  assert.equal(c.isDatasetVisible(RES.bandOilLo), false);
  assert.equal(c.isDatasetVisible(RES.bandHsHi), true);
  click(null, { datasetIndex: RES.bandOilHi }, { chart: c });
  assert.equal(c.isDatasetVisible(RES.bandOilHi), true);
  assert.equal(c.isDatasetVisible(RES.bandOilLo), true);
  // Um dataset com rótulo logo depois não é par de ninguém: o CUSUM − fica.
  click(null, { datasetIndex: RES.cusumPos }, { chart: c });
  assert.equal(c.isDatasetVisible(RES.cusumPos), false);
  assert.equal(c.isDatasetVisible(RES.cusumNeg), true);
  // E o limite de baixo, sem rótulo, também não aparece no tooltip.
  const tip = c.config.options.plugins.tooltip.filter;
  assert.equal(tip({ dataset: c.data.datasets[RES.bandOilLo] }), false);
  assert.equal(tip({ dataset: c.data.datasets[RES.bandOilHi] }), true);
});

test('dreno do backlog não mostra o estado da amostra atrasada como atual', async () => {
  const data = response(60, 0, { alarm: 'critical', hypothesis: 'cooling_loss' });
  data.link.backlog = 7;
  const p = await page(data);
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.state.textContent, /Último estado/);
  assert.match(p.elements.why.textContent, /7 amostras atrás/);
  // Até duas amostras de atraso (a em voo mais um retry) não tiram a cor;
  // a terceira já passa de duas cadências.
  for (const [backlog, cls] of [[1, 'card a-crit'], [2, 'card a-crit'], [3, 'card']]) {
    p.state.data = response(120 + backlog, 0, { alarm: 'critical', hypothesis: 'cooling_loss' });
    p.state.data.link.backlog = backlog;
    await p.poll();
    assert.equal(p.elements.alarm.className, cls, `backlog ${backlog}`);
  }
});

test('backend fora com backlog crescendo é resposta velha, não dreno', async () => {
  const data = response(60, 60000, { alarm: 'critical', hypothesis: 'cooling_loss' });
  data.link.backlog = 60;
  const p = await page(data);
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.why.textContent, /Sem resposta recente do twin \(há 60 s\)/);
  assert.doesNotMatch(p.elements.why.textContent, /amostras atrás/);
});

test('o card distingue ESP32 inacessível de resposta inutilizável do twin', async () => {
  const p = await page(response(60, 0, { alarm: 'warning', hypothesis: 'cooling_loss' }));
  p.context.fetch = async () => { throw new Error('offline'); };
  await p.poll();
  assert.match(p.elements.why.textContent, /Sem conexão com o ESP32/);
  p.context.fetch = async () => ({ ok: true, json: async () => p.state.data });
  const unusable = response(60);
  unusable.twin = null;
  unusable.reply_age_ms = null;
  p.state.data = unusable;
  await p.poll();
  assert.match(p.elements.why.textContent, /sem resposta utilizável do twin/);
  assert.doesNotMatch(p.elements.why.textContent, /Sem conexão/);
});

test('erro HTTP ou corpo inválido do ESP32 não é rotulado como falta de conexão', async () => {
  const p = await page(response(60, 0, { alarm: 'critical', hypothesis: 'cooling_loss' }));
  p.context.fetch = async () => ({ ok: false, status: 500 });
  await p.poll();
  assert.equal(p.elements.alarm.className, 'card');
  assert.match(p.elements.why.textContent, /ESP32 respondeu com erro/);
  assert.doesNotMatch(p.elements.why.textContent + p.elements.status.textContent, /Sem conexão/);
  p.context.fetch = async () => ({ ok: true, json: async () => ({ twin: null }) });
  await p.poll();
  assert.match(p.elements.why.textContent, /ESP32 respondeu com erro/);
});

test('o card perde a cor e o rótulo quando o painel para de renderizar', async () => {
  const p = await page(response(60, 0, { alarm: 'critical', hypothesis: 'cooling_loss' }));
  assert.equal(p.elements.alarm.className, 'card a-crit');
  // Falha no desenho, não no link: o Chart.js morre depois de a resposta chegar.
  p.charts[0].update = () => { throw new Error('chart.js morreu'); };
  p.state.data = response(180, 0, { alarm: 'critical', hypothesis: 'cooling_loss' });
  p.state.timers[0]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(p.elements.alarm.className, 'card', 'a tarja não pode sobreviver ao painel');
  // A cor é um dos dois sinais; quem não distingue cor lê o rótulo, e ele
  // também não pode afirmar que o crítico é de agora.
  assert.match(p.elements.state.textContent, /Último estado: Crítico/);
  assert.match(p.elements.why.textContent, /painel falhou ao desenhar \(chart\.js morreu\)/);
  assert.match(p.elements.status.textContent, /Erro no painel \(chart\.js morreu\)/);
  // E o ESP32 não leva a culpa de uma falha do navegador.
  assert.doesNotMatch(p.elements.status.textContent + p.elements.why.textContent,
    /ESP32/);
  assert.equal(p.state.timers.length, 2, 'o laço reagendou a próxima busca');

  // O poll seguinte repete `t` (a página pergunta a 750 ms, a planta posta a
  // 1 s): ele chama renderAlarm e volta antes do render, e não pode devolver a
  // cor de um painel que continua quebrado.
  p.state.timers[p.state.timers.length - 1]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(p.elements.alarm.className, 'card', 'a cor não volta sem render');
  assert.match(p.elements.state.textContent, /Último estado/);

  // E volta quando o render volta a funcionar.
  p.charts[0].update = () => {};
  p.state.data = response(240, 0, { alarm: 'critical', hypothesis: 'cooling_loss' });
  p.state.timers[p.state.timers.length - 1]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(p.elements.alarm.className, 'card a-crit');
  assert.equal(p.elements.why.textContent, '');
});

test('falha do painel com resposta boa não é rotulada como erro do ESP32', async () => {
  const p = await page(response(60, 0, { alarm: 'warning', hypothesis: 'cooling_loss' }));
  // Resposta válida; o que quebra é o render do card, antes de qualquer gráfico.
  // Só a primeira chamada lança, para que o rótulo que o tratamento de erro
  // escolher apareça de verdade no card.
  vm.runInContext(
    'const _ra=renderAlarm;let n=0;'
      + 'renderAlarm=(...a)=>{if(n++===0)throw new Error("boom");return _ra(...a)}',
    p.context);
  p.state.data = response(180, 0, { alarm: 'warning', hypothesis: 'cooling_loss' });
  p.state.timers[0]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  assert.match(p.elements.status.textContent, /Erro no painel \(boom\)/);
  assert.doesNotMatch(p.elements.status.textContent, /Resposta inválida do ESP32/);
  assert.match(p.elements.why.textContent, /painel falhou ao desenhar/);
  assert.doesNotMatch(p.elements.why.textContent, /ESP32 respondeu com erro/);
});

test('o erro do painel não apaga a causa primária na linha de status', async () => {
  const p = await page();
  p.context.fetch = async () => { throw new Error('offline'); };
  vm.runInContext('renderAlarm=()=>{throw new Error("boom")}', p.context);
  p.state.timers[0]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  // O poll já havia diagnosticado a falha de rede; o erro do painel é sintoma.
  assert.match(p.elements.status.textContent, /Sem conexão com o ESP32 \(offline\)/);
  assert.match(p.elements.status.textContent, /Erro no painel \(boom\)/);
  // E não acumula a cada ciclo.
  p.state.timers[p.state.timers.length - 1]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(p.elements.status.textContent.match(/Erro no painel/g).length, 1);
});

test('uma exceção no tratamento de erro do poll não encerra o laço', async () => {
  const p = await page();
  assert.equal(p.state.timers.length, 1);
  p.context.fetch = async () => { throw new Error('offline'); };
  vm.runInContext('renderAlarm=()=>{throw new Error("boom")}', p.context);
  p.state.timers[0]();
  for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(p.state.timers.length, 2, 'o laço reagendou a próxima busca');
  assert.match(p.elements.status.textContent, /boom/);
  assert.equal(p.elements.alarm.className, 'card', 'sem render não há cor que valha');
  assert.match(p.elements.state.textContent, /Último estado/, 'nem rótulo de agora');
});

test('a legenda esconde o limite de baixo da banda, que repetiria o rótulo', async () => {
  const p = await page();
  const filter = p.charts[1].config.options.plugins.legend.labels.filter;
  // Array.from no realm do teste: o array do vm tem outro Array.prototype, e
  // deepEqual estrito compara protótipo.
  const labels = Array.from(p.charts[1].data.datasets, d => d.label);
  assert.deepEqual(labels.filter(text => filter({ text })),
    ['Resíduo óleo', 'Resíduo hotspot', '±1,96 σ óleo', '±1,96 σ hotspot', 'CUSUM +', 'CUSUM −']);
});

test('medido e previsto usam cores distintas, e o gráfico de resíduo declara o eixo y próprio', async () => {
  const p = await page();
  const tSets = p.charts[0].data.datasets;
  assert.notEqual(tSets[0].borderColor, tSets[1].borderColor, 'óleo medido vs. previsto');
  assert.notEqual(tSets[2].borderColor, tSets[3].borderColor, 'hotspot medido vs. previsto');
  const rScales = p.charts[1].config.options.scales;
  assert.equal(rScales.y.position, 'left');
  assert.equal(rScales.y2.position, 'right');
});
