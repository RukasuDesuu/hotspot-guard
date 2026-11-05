#include <ArduinoJson.h>
#include <math.h>

#include "dashboard.h"

// Chart.js com versão exata mantém a página no contrato já testado. O navegador baixa
// do CDN, não o ESP32, então o painel precisa de internet só do lado de quem
// abre a página.
const char kDashboardPage[] = R"html(<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Twin do transformador</title>
<style>
:root{--bg:#fafafa;--fg:#222;--muted:#666;--card:#fff;--line:#ddd}
@media (prefers-color-scheme:dark){:root{--bg:#16181c;--fg:#e6e6e6;--muted:#9a9a9a;--card:#1f2228;--line:#555}}
body{margin:0;padding:16px;font:14px system-ui,sans-serif;background:var(--bg);color:var(--fg)}
h1{font-size:18px;margin:0 0 4px}
#status{color:var(--muted);margin:0 0 16px}
.notice{color:var(--muted);max-width:960px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px;margin:0 0 16px;max-width:960px}
h2{font-size:14px;margin:0 0 8px}
.plot{position:relative;height:260px}
</style>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
</head>
<body>
<h1>Twin do transformador ONAN</h1>
<p id="status">Carregando…</p>
<p class="notice">Visão parcial: uma resposta a cada 2 s. Amostras intermediárias, inclusive durante a drenagem do backlog, podem não aparecer. As linhas ligam apenas os pontos recebidos; não representam todas as amostras.</p>
<div class="card"><h2>Temperaturas (°C): medido vs. previsto</h2><div class="plot"><canvas id="temp"></canvas></div></div>
<div class="card"><h2>Resíduo: medido − previsto (K)</h2><div class="plot"><canvas id="res"></canvas></div></div>
<script>
const MAX=300,PERIOD=2000,OIL='#1f77b4',HS='#d62728';
const status=document.getElementById('status');
if(typeof Chart==='undefined'){status.textContent='Chart.js não carregou: o navegador precisa de acesso ao CDN.';throw new Error('no Chart.js')}
function theme(){const css=getComputedStyle(document.documentElement);Chart.defaults.color=css.getPropertyValue('--muted').trim();Chart.defaults.borderColor=css.getPropertyValue('--line').trim()}
theme();
const line=(label,color,dash)=>({label,borderColor:color,backgroundColor:color,borderDash:dash,data:[],pointRadius:0,borderWidth:2});
const chart=(id,sets)=>new Chart(document.getElementById(id),{type:'line',data:{datasets:sets},
 options:{animation:false,maintainAspectRatio:false,interaction:{mode:'nearest',intersect:false},
 scales:{x:{type:'linear',title:{display:true,text:'t simulado (h)'}}}}});
const temp=chart('temp',[line('Óleo medido',OIL,[]),line('Óleo previsto',OIL,[6,4]),line('Hotspot medido',HS,[]),line('Hotspot previsto',HS,[6,4])]);
const res=chart('res',[line('Óleo',OIL,[]),line('Hotspot',HS,[])]);
matchMedia('(prefers-color-scheme:dark)').addEventListener('change',()=>{
 theme();
 // Chart.js guarda opções resolvidas: mudar só defaults não recolore os eixos existentes.
 [temp,res].forEach(c=>{c.options.plugins.legend.labels.color=Chart.defaults.color;
  Object.values(c.options.scales).forEach(s=>{s.ticks.color=s.title.color=Chart.defaults.color;s.grid.color=s.border.color=Chart.defaults.borderColor});c.update()});
});
let lastT=null,busy=false;
function push(c,ys,x){c.data.datasets.forEach((d,i)=>{d.data.push({x,y:ys[i]});if(d.data.length>MAX)d.data.shift()});c.update()}
async function poll(){
 // Um fetch por vez: com o ESP32 lento, requisições empilhadas só atrasariam todas.
 if(busy)return;busy=true;
 try{
  const r=await fetch('/data',{cache:'no-store'});
  if(!r.ok)throw new Error('HTTP '+r.status);
  const d=await r.json(),w=d.twin,l=d.link;
  const rtt=l.rtt_count?`${l.rtt_p50_ms} ms`:'—';
  const link=`enviadas ${l.sent_ok} · backlog ${l.backlog} · RTT p50 ${rtt}`;
  if(!w){status.textContent=(l.rtt_count?'Resposta do twin indisponível':'Aguardando a primeira resposta do twin')+' · '+link;return}
  const age=d.reply_age_ms,stale=age>=3*PERIOD;
  status.textContent=(stale?`Dados desatualizados (${(age/1000).toFixed(0)} s sem resposta) · `:'')+`t = ${(w.t/3600).toFixed(2)} h · ${link}`;
  if(w.t===lastT)return;
  // t voltou: a planta reiniciou, e duas runs no mesmo eixo embaralhariam as curvas.
  if(lastT!==null&&w.t<lastT)[temp,res].forEach(c=>c.data.datasets.forEach(s=>{s.data=[]}));
  lastT=w.t;const x=w.t/3600;
  push(temp,[w.oil_meas,w.oil_pred,w.hs_meas,w.hs_pred],x);
  push(res,[w.res_oil,w.res_hs],x);
 }catch(e){status.textContent='Sem conexão com o ESP32 ('+e.message+')'}
 finally{busy=false}
}
poll();setInterval(poll,PERIOD);
</script>
</body>
</html>
)html";

const size_t kDashboardPageLen = sizeof(kDashboardPage) - 1;

size_t dashboard_format_data(const TwinReply* reply, double t_sim_s, const TwinClientStats& link,
                             char* out, size_t out_len, uint32_t reply_age_ms) {
  // Um valor não-finito viraria um literal que JSON.parse recusa, e a página
  // perderia também o status do link. Trata como "sem resposta utilizável".
  const bool usable = reply != nullptr && isfinite(t_sim_s) && isfinite(reply->theta_oil_pred_c) &&
                      isfinite(reply->theta_hs_pred_c) && isfinite(reply->residual_oil_k) &&
                      isfinite(reply->residual_hs_k) &&
                      isfinite(reply->theta_oil_pred_c + reply->residual_oil_k) &&
                      isfinite(reply->theta_hs_pred_c + reply->residual_hs_k);
  // Chaves literais não são copiadas para o pool. Sem heap, como twin_wire.
  StaticJsonDocument<JSON_OBJECT_SIZE(3) + JSON_OBJECT_SIZE(4) + JSON_OBJECT_SIZE(7)> doc;
  JsonObject stats = doc.createNestedObject("link");
  stats["sent_ok"] = link.sent_ok;
  stats["backlog"] = link.backlog;
  stats["rtt_p50_ms"] = link.rtt_p50_ms;
  stats["rtt_count"] = link.rtt_count;
  if (usable) {
    // Resíduo em K e temperaturas em °C somam direto: resíduo é uma diferença.
    JsonObject twin = doc.createNestedObject("twin");
    twin["t"] = t_sim_s;
    twin["oil_meas"] = reply->theta_oil_pred_c + reply->residual_oil_k;
    twin["oil_pred"] = reply->theta_oil_pred_c;
    twin["hs_meas"] = reply->theta_hs_pred_c + reply->residual_hs_k;
    twin["hs_pred"] = reply->theta_hs_pred_c;
    twin["res_oil"] = reply->residual_oil_k;
    twin["res_hs"] = reply->residual_hs_k;
    doc["reply_age_ms"] = reply_age_ms;
  } else {
    doc["twin"] = nullptr;
    doc["reply_age_ms"] = nullptr;
  }
  // serializeJson sozinho pode truncar: measureJson reserva também o NUL.
  if (doc.overflowed() || measureJson(doc) >= out_len) {
    return 0;
  }
  return serializeJson(doc, out, out_len);
}
