'use strict';
// Palco do vídeo demo (WBS 6.4). `stage.frame(v, i)` desenha o instante `v` (s de
// vídeo) com o painel na amostra `i`; tudo o que se move aqui é função pura de
// `v`, sem transição nem animação CSS, para que o mesmo quadro saia igual em
// toda captura. O roteiro (`/schedule.json`) e os números (`/recording.json`)
// vêm de `twin.demo_video`; este arquivo não carrega medida nenhuma.
(() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  // Mesma largura de conteúdo que a página do firmware ocupa: 960 px de card
  // (`max-width`) mais 16 px de padding de cada lado.
  const PAGE_W = 992;
  // Os mesmos rótulos de hipótese que a página do firmware mostra (HYP em
  // dashboard_view.cpp), para que painel e legenda digam a mesma coisa.
  const HYP = {
    cooling_loss: 'perda parcial de refrigeração', sensor_bias: 'deriva de sensor',
    aging: 'envelhecimento do óleo', overload: 'sobrecarga',
  };
  const SCENE_NAMES = {
    opening: 'Abertura', architecture: 'Arquitetura e Wokwi', backend: 'Backend e sessão',
    inject: 'Injeção da F-001', metrics: 'Resultados da suíte', closing: 'Encerramento',
  };
  let REC = null, SCH = null, EV = null, layout = null;

  // Número em pt-BR: vírgula decimal, espaço fino nos milhares, menos tipográfico.
  function num(x, d = 0) {
    const abs = Math.abs(x).toFixed(d);
    const zero = Number(abs) === 0;
    let [i, f] = abs.split('.');
    i = i.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
    return (x < 0 && !zero ? '−' : '') + i + (f ? ',' + f : '');
  }
  const signed = (x, d) => (x > 0 && Number(Math.abs(x).toFixed(d)) !== 0 ? '+' : '') + num(x, d);
  const minutes = x => num(x, Number.isInteger(x) ? 0 : 1);
  const mmss = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(Math.round(s % 60)).padStart(2, '0')}`;
  const ease = x => (x <= 0 ? 0 : x >= 1 ? 1 : x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
  const score = r => Math.max(r.cusum_pos, r.cusum_neg);

  function setAll(key, text) {
    for (const el of $$(`[data-v="${key}"]`)) el.textContent = text;
  }

  function fillSlides() {
    const p = REC.state.params;
    const fault = REC.fault;
    const s0 = REC.samples;
    const at = t => s0.find(s => s.t >= t);
    setAll('commit', REC.commit);
    const th = REC.thresholds;
    setAll('kVal', num(th.k, 1));
    setAll('hVal', num(th.h, 0));
    setAll('h2Val', num(th.critical, 0));
    setAll('hTick', `h = ${num(th.h, 0)}`);
    setAll('h2Tick', `2h = ${num(th.critical, 0)}`);
    // Só números formatados entram aqui; os índices são marcação fixa deste arquivo.
    for (const el of $$('[data-v="params"]')) {
      el.innerHTML = `τ<sub>o</sub> = ${num(p.tau_o_s)} s, τ<sub>w</sub> = ${num(p.tau_w_s)} s, ` +
        `Δθ<sub>or</sub> = ${num(p.dtheta_or_k)} K, Δθ<sub>hr</sub> = ${num(p.dtheta_hr_k)} K, ` +
        `R = ${num(p.r_ratio)}, x = ${num(p.x_exp, 1)}, y = ${num(p.y_exp, 1)}`;
    }
    setAll('backendUrl', REC.backend_url);
    setAll('apiVersion', REC.api_version);
    setAll('session', REC.session_id);
    setAll('healthCode', `→ ${REC.health.status_code}`);
    setAll('healthBody', JSON.stringify(REC.health.body));
    setAll('posts', num(EV.posts));
    setAll('rttMedian', `${num(EV.rtt_median_ms, 1)} ms`);
    setAll('firstScored', `${num(EV.first_scored_s / 3600, 2)} h`);
    const shown = {};
    for (const [k, v] of Object.entries(REC.state)) if (k !== 'confidence_95' && k !== 'candidate') shown[k] = v;
    setAll('stateJson', JSON.stringify(shown, null, 2));
    setAll('plantArgv', REC.plant_argv.join(' '));
    setAll('warnMin', minutes(EV.warning.after_fault_min));
    setAll('critMin', minutes(EV.critical.after_fault_min));
    setAll('hyp', EV.warning.hypothesis);
    setAll('hypLabel', HYP[EV.warning.hypothesis] || EV.warning.hypothesis);
    setAll('lifeEnd', `${num(EV.end.life_consumed_h, 2)} h`);
    setAll('tauO', `${num(p.tau_o_s)} s (${num(p.tau_o_s / 60)} min)`);
    const faulty = p.tau_o_s * fault.mul_tau_o;
    setAll('tauOFault', `${num(faulty)} s (${num(faulty / 60)} min)`);
    setAll('kAtFault', num(at(fault.since_s).k_load, 2));
    setAll('kAtEnd', num(s0[s0.length - 1].k_load, 2));
    for (const sc of SCH.scenes) {
      if (SCENE_NAMES[sc.id]) setAll(`span:${sc.id}`, `${mmss(sc.start)} – ${mmss(sc.end)} · ${SCENE_NAMES[sc.id]}`);
    }
  }

  // Espera o documento do iframe ser a página do firmware com o laço de polling
  // já parado no primeiro timer de 0,75 s (o shim do gravador expõe __demoReady).
  async function panelReady() {
    const frame = $('#panel');
    frame.style.width = `${PAGE_W}px`;
    frame.style.height = '1400px';
    for (let waited = 0; ; waited += 25) {
      const w = frame.contentWindow;
      if (w && w.__demoReady && w.document.readyState === 'complete') break;
      if (waited > 30000) throw new Error('a página do firmware não carregou no iframe');
      await new Promise(r => setTimeout(r, 25));
    }
    await frame.contentWindow.__demoReady();
    const doc = frame.contentDocument;
    await doc.fonts.ready;
    // Folga para a linha da hipótese, que só aparece com alarme: a escala é
    // medida uma vez e não pode cortar o gráfico de baixo depois.
    // O corpo, não o documento: o documento tem no mínimo a altura do iframe.
    const height = Math.ceil(doc.body.getBoundingClientRect().bottom) + 28;
    const s = Math.min(1, 900 / height);
    frame.style.height = `${900 / s}px`;
    const colW = Math.round(PAGE_W * s);
    $('#dashcol').style.width = `${colW}px`;
    $('#side').style.left = `${colW}px`;
    const box = el => {
      const b = el.getBoundingClientRect();
      return { x: b.left * s, y: b.top * s, w: b.width * s, h: b.height * s };
    };
    layout = { s, colW, alarm: box(doc.getElementById('alarm')), res: box(doc.getElementById('res').closest('.card')) };
  }

  function opacity(sc, v) {
    if (v < sc.start) return 0;
    if (sc.fade_in > 0 && v < sc.start + sc.fade_in) return ease((v - sc.start) / sc.fade_in);
    if (v < sc.end) return 1;
    if (sc.fade_out > 0) return v < sc.end + sc.fade_out ? 1 - ease((v - sc.end) / sc.fade_out) : 0;
    // Sem fade-out a camada fica sob a próxima até ela cobrir a tela inteira.
    return v < sc.end + SCH.fade ? 1 : 0;
  }

  // Fator de saída do texto do slide (`dip`): 1 até `end - dip`, 0 em `end`.
  function dipFactor(sc, v) {
    if (!sc.dip || v < sc.end - sc.dip) return 1;
    return v >= sc.end ? 0 : 1 - ease((v - (sc.end - sc.dip)) / sc.dip);
  }

  // Filhos diretos levam o fator de saída; um `.in` aninhado o herda do pai.
  function entrances(el, local, dip) {
    for (const child of el.children) if (!child.classList.contains('in')) child.style.opacity = dip;
    $$('.in', el).forEach((item, k) => {
      const delay = Math.min(0.25 + 0.12 * k, 1.2);
      const p = ease((local - delay) / 0.7);
      item.style.opacity = p * (item.parentElement === el ? dip : 1);
      item.style.transform = p >= 1 ? '' : `translateY(${(1 - p) * 18}px)`;
    });
  }

  function zoom(v) {
    const wrap = $('#dashwrap');
    let a = 0, z = null;
    for (const zm of SCH.zooms) {
      if (v >= zm.start && v < zm.end) {
        z = zm;
        const t = v - zm.start;
        a = t < zm.ramp ? ease(t / zm.ramp) : t < zm.ramp + zm.hold ? 1 : 1 - ease((t - zm.ramp - zm.hold) / zm.ramp);
        break;
      }
    }
    if (!z || a <= 0) {
      wrap.style.transform = `scale(${layout.s})`;
      return;
    }
    const box = layout[z.target];
    const k = 1 + (z.scale - 1) * a;
    // Ponto fixo do zoom: a borda esquerda do card (o texto é alinhado à
    // esquerda) ou a ponta direita do gráfico, onde entra a amostra nova.
    const fx = z.target === 'alarm' ? box.x : box.x + box.w;
    const fy = box.y + box.h / 2;
    wrap.style.transform = `translate(${fx * (1 - k)}px, ${fy * (1 - k)}px) scale(${layout.s * k})`;
  }

  function live(idx) {
    const s = REC.samples[idx], r = s.reply;
    const set = (key, text, cls) => {
      for (const el of $$(`[data-live="${key}"]`)) {
        el.textContent = text;
        if (cls !== undefined) el.className = cls;
      }
    };
    const faultAt = EV.fault_since_s;
    const faulted = s.t >= faultAt;
    const sinceMin = Math.round((s.t - faultAt) / 60);
    const hours = s.t / 3600;
    const clock = hours % 24;
    set('t', `${num(hours, 2)} h (${num(s.t)} s)`);
    set('clock', `${String(Math.floor(clock)).padStart(2, '0')}:${String(Math.round((clock % 1) * 60)).padStart(2, '0')}`);
    set('k', `${num(s.k_load, 3)} p.u.`);
    set('fault', faulted ? 'F-001 desde 18:00' : 'nenhuma', faulted ? 'fault' : 'ok');
    if (faulted) {
      const el = $('[data-live="fault"]');
      el.innerHTML = `F-001 · τ<sub>o</sub> × ${num(REC.fault.mul_tau_o, 1)} desde 18:00`;
    }
    set('meas', `${num(s.oil_meas_c, 2)} / ${num(s.hs_meas_c, 2)} °C`);
    set('res', `${signed(r.residual_oil, 2)} / ${signed(r.residual_hs, 2)} K`);
    const bo = r.sigma_residual_oil_k, bh = r.sigma_residual_hs_k;
    set('band', bo == null ? '—' : bo === bh ? `±${num(1.96 * bo, 2)} K` : `±${num(1.96 * bo, 2)} / ±${num(1.96 * bh, 2)} K`);
    const alarmCls = { none: 'ok', warning: 'warn', critical: 'crit' }[r.alarm] || '';
    set('alarm', r.alarm + (r.fault_hypothesis ? ` · ${r.fault_hypothesis}` : ''), alarmCls);
    set('life', `${num(r.life_consumed_h, 3)} h`);
    const sc = r.detection_eligible ? score(r) : null;
    set('score', sc == null ? 'não pontuado' : `${num(sc, 2)} σ`);
    const fill = $('[data-live="fill"]');
    // Escala até 3h: h e 2h ficam a 1/3 e 2/3 da barra.
    fill.style.width = `${sc == null ? 0 : Math.min(sc / (3 * REC.thresholds.h), 1) * 100}%`;
    fill.className = `mfill ${r.alarm === 'critical' ? 'crit' : r.alarm === 'warning' ? 'warn' : ''}`;

    const lines = [];
    for (let i = Math.max(SCH.panelFirst, idx - 7); i <= idx; i++) {
      const q = REC.samples[i], a = q.reply;
      const prev = REC.samples[i - 1].reply.alarm;
      lines.push(`POST /twin/step t=${(q.t / 3600).toFixed(2)}h → ${q.status} ${q.rtt_ms.toFixed(1)} ms` +
        ` ${a.alarm} cusum=${score(a).toFixed(1)}`);
      if (a.alarm !== prev) lines.push(`!!! ${prev} → ${a.alarm}  hipótese=${a.fault_hypothesis}`);
    }
    const log = $('[data-live="log"]');
    log.textContent = '';
    for (const line of lines.slice(-9)) {
      const span = document.createElement('span');
      span.textContent = line + '\n';
      if (line.startsWith('!!!')) span.className = line.endsWith('critical') || line.includes('→ critical') ? 'hc' : 'hl';
      log.appendChild(span);
    }

    const cap = $('.caption');
    let chap, text, badge, cls;
    if (!faulted) {
      chap = 'Capítulo 3 · Operação nominal';
      text = 'Planta e twin concordam: o resíduo fica dentro da banda ±1,96 σ e o CUSUM não acumula.';
      badge = 'NOMINAL';
      cls = 'ok';
    } else {
      chap = 'Capítulo 4 · F-001 e detecção';
      const label = HYP[r.fault_hypothesis] || r.fault_hypothesis;
      if (r.alarm === 'none') {
        text = `F-001 há ${sinceMin} min: a planta esquenta mais devagar do que o twin prevê, o resíduo sai da banda e o CUSUM acumula.`;
        badge = `+${sinceMin} MIN · SEM ALARME`;
        cls = 'fault';
      } else if (r.alarm === 'warning') {
        text = `Warning em +${minutes(EV.warning.after_fault_min)} min: CUSUM ${num(EV.warning.score, 2)} ≥ h = ${num(REC.thresholds.h, 0)} · hipótese: ${label}.`;
        badge = `+${sinceMin} MIN · WARNING`;
        cls = 'warn';
      } else {
        text = s.t - EV.critical.t < 600
          ? `Crítico em +${minutes(EV.critical.after_fault_min)} min: CUSUM ${num(EV.critical.score, 2)} ≥ 2h = ${num(REC.thresholds.critical, 0)} · hipótese: ${label}.`
          : `F-001 há ${sinceMin} min: crítico sustentado, CUSUM ${num(score(r), 1)} · hipótese: ${label}.`;
        badge = `+${sinceMin} MIN · CRITICAL`;
        cls = 'crit';
      }
    }
    set('chap', chap);
    set('caption', text);
    set('badge', badge);
    cap.className = `caption ${cls}`;
  }

  async function init() {
    [REC, SCH] = await Promise.all([
      fetch('/recording.json').then(r => r.json()),
      fetch('/schedule.json').then(r => r.json()),
    ]);
    EV = REC.events;
    fillSlides();
    await document.fonts.ready;
    await panelReady();
    return { scale: layout.s, columnWidth: layout.colW };
  }

  function frame(v, idx) {
    for (const sc of SCH.scenes) {
      const el = document.getElementById(sc.id);
      const o = opacity(sc, v);
      el.style.opacity = o;
      el.style.visibility = o > 0 ? 'visible' : 'hidden';
      if (sc.entrance && o > 0) entrances(el, v - sc.start, dipFactor(sc, v));
    }
    zoom(v);
    live(idx == null ? SCH.panelFirst : idx);
  }

  window.stage = { init, frame };
})();
