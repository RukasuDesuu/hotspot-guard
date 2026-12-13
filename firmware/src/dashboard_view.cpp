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
/* Card de alarme: a cor é o sinal, e o texto diz o mesmo — quem não distingue
   as cores lê o rótulo, e o rótulo é o que o teste verifica. */
#alarm{border-left:6px solid var(--muted)}
#alarm.a-none{border-left-color:#2e7d32}
#alarm.a-warn{border-left-color:#ef6c00}
#alarm.a-crit{border-left-color:#c62828}
#state{font-size:20px;margin:0}
#alarm.a-warn #state{color:#ef6c00}
#alarm.a-crit #state{color:#c62828}
#hyp{margin:6px 0 0}
#why{color:var(--muted);margin:6px 0 0}
</style>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
</head>
<body>
<h1>Twin do transformador ONAN/ONAF</h1>
<p id="status">Carregando…</p>
<p class="notice">Visão parcial: a página busca o último estado a cada 0,75 s, e o ESP32 guarda uma amostra só. Amostras intermediárias, inclusive durante a drenagem do backlog, podem não aparecer. As linhas ligam apenas os pontos recebidos; não representam todas as amostras. Buracos na banda e no CUSUM são passos que o detector não pontuou.</p>
<div class="card" id="alarm"><h2>Detecção</h2><p id="state">—</p><p id="hyp"></p><p id="why"></p></div>
<div class="card"><h2>Temperaturas (°C): medido vs. previsto</h2><div class="plot"><canvas id="temp"></canvas></div></div>
<div class="card"><h2>Resíduo (K), banda ±1,96 σ e CUSUM (σ acumulados)</h2><div class="plot"><canvas id="res"></canvas></div></div>
<script>
// PERIOD=750 ms dá margem ao "< 2 s da detecção" do DoD da 4.6: o pior caso de
// espera é um período inteiro, mais o round-trip do /data e um quadro de
// render. STALE é fixo em 6 s e não 3×PERIOD: o que marca a resposta como
// velha é a idade do dado do twin, não a cadência com que a página pergunta.
// Cores distintas para medido vs. previsto (azul/turquesa no óleo; vermelho/âmbar
// no hotspot): sob desvio incipiente (~1 K) as curvas quase se sobrepõem, e a
// mesma cor tracejada sumia sobre a sólida.
const MAX=300,PERIOD=750,STALE=6000,BACKLOG_STALE=2,OIL='#1f77b4',OIL_P='#14b8a6',HS='#d62728',HS_P='#f59e0b',Z=1.96;
const ALARM={none:['Sem alarme','a-none'],warning:['Atenção: desvio sustentado','a-warn'],
 critical:['Crítico: desvio sustentado','a-crit']};
const HYP={cooling_loss:'perda parcial de refrigeração',sensor_bias:'deriva de sensor',
 aging:'envelhecimento do óleo',overload:'sobrecarga'};
const status=document.getElementById('status'),card=document.getElementById('alarm');
const state=document.getElementById('state'),hyp=document.getElementById('hyp'),why=document.getElementById('why');
if(typeof Chart==='undefined'){status.textContent='Chart.js não carregou: o navegador precisa de acesso ao CDN.';throw new Error('no Chart.js')}
function theme(){const css=getComputedStyle(document.documentElement);Chart.defaults.color=css.getPropertyValue('--muted').trim();Chart.defaults.borderColor=css.getPropertyValue('--line').trim()}
theme();
const line=(label,color,dash,o)=>Object.assign({label,borderColor:color,backgroundColor:color,
 borderDash:dash,data:[],pointRadius:0,borderWidth:2},o);
// Banda e CUSUM entram finas e tracejadas para não competir com o resíduo, que
// é a curva que o olho tem de seguir. `spanGaps:false` é o padrão e importa
// aqui: um passo sem banda ou sem escore vira buraco, não interpolação.
// O limite de baixo repete o rótulo do de cima, então entra sem rótulo: fica
// fora da legenda e do tooltip, e os dois são ligados e desligados juntos pelo
// onClick abaixo. Sem isso, clicar em "±1,96 σ óleo" escondia metade da banda
// e deixava a linha de baixo no gráfico com cara de limiar (achado do Polol8).
const band=(label,color)=>line(label,color,[3,3],{borderWidth:1,fill:false});
// Um clique na legenda alterna o dataset e, junto, o rótulo vazio que o segue:
// é o par da mesma banda, e meia banda não quer dizer nada.
const toggleBand=(e,item,legend)=>{
 const c=legend.chart,flip=i=>c.setDatasetVisibility(i,!c.isDatasetVisible(i));
 flip(item.datasetIndex);
 const pair=item.datasetIndex+1,sets=c.data.datasets;
 if(pair<sets.length&&!sets[pair].label)flip(pair);
 c.update();
};
const chart=(id,sets,extra)=>new Chart(document.getElementById(id),{type:'line',data:{datasets:sets},
 options:{animation:false,maintainAspectRatio:false,interaction:{mode:'nearest',intersect:false},
 plugins:{legend:{labels:{filter:i=>!!i.text},onClick:toggleBand},
  tooltip:{filter:i=>!!i.dataset.label}},
 scales:Object.assign({x:{type:'linear',title:{display:true,text:'t simulado (h)'}}},extra)}});
const temp=chart('temp',[line('Óleo medido',OIL,[]),line('Óleo previsto',OIL_P,[6,4]),line('Hotspot medido',HS,[]),line('Hotspot previsto',HS_P,[6,4])]);
// CUSUM num eixo próprio (adimensional) sobre o mesmo eixo temporal: K e σ
// acumulados não compartilham escala, e sem declarar `y` à esquerda o Chart.js 4
// associa os resíduos ao primeiro eixo vertical (`y2`) e achata a banda no zero.
const res=chart('res',[line('Resíduo óleo',OIL,[]),line('Resíduo hotspot',HS,[]),
 band('±1,96 σ óleo',OIL_P),band('',OIL_P),band('±1,96 σ hotspot',HS_P),band('',HS_P),
 line('CUSUM +','#8b5cf6',[],{yAxisID:'y2',borderWidth:1.5}),
 line('CUSUM −','#94a3b8',[3,3],{yAxisID:'y2',borderWidth:1.5})],
 {y:{position:'left',title:{display:true,text:'Resíduo (K)'}},
  y2:{position:'right',beginAtZero:true,title:{display:true,text:'CUSUM (σ)'},grid:{drawOnChartArea:false}}});
matchMedia('(prefers-color-scheme:dark)').addEventListener('change',()=>{
 theme();
 // Chart.js guarda opções resolvidas: mudar só defaults não recolore os eixos existentes.
 [temp,res].forEach(c=>{c.options.plugins.legend.labels.color=Chart.defaults.color;
  Object.values(c.options.scales).forEach(s=>{s.ticks.color=s.title.color=Chart.defaults.color;s.grid.color=s.border.color=Chart.defaults.borderColor});c.update()});
});
// Último estado de detecção recebido, para o card poder dizer "último" quando a
// resposta envelhece em vez de seguir mostrando a cor de um alarme que não é de
// agora — um card congelado no crítico é indistinguível de um crítico vivo.
let lastT=null,busy=false,seen=null,broken=null;
function show(cls,label,hypothesis,note){
 card.className=cls?'card '+cls:'card';state.textContent=label;
 hyp.textContent=hypothesis?'Hipótese: '+hypothesis:'';why.textContent=note||'';
}
// Por que o estado mostrado pode não ser o de agora. Os casos mandam o
// operador para componentes diferentes, e um texto só para todos mandava
// para o errado (achado do Polol8): `link` é o navegador sem o ESP32, `esp` é
// o ESP32 respondendo com erro HTTP ou corpo inválido, `panel` é esta página
// falhando ao desenhar, `reply` é o ESP32 respondendo sem resposta utilizável
// do twin, `stale` é a resposta que envelheceu, e `backlog` é o dreno — a
// resposta chega nova, mas pontua uma amostra de mais de BACKLOG_STALE
// cadências atrás (uma cadência = 1 s de relógio = 60 s simulados).
function reasonText(why,age,backlog){
 if(why==='panel')return 'O painel falhou ao desenhar ('+broken+'); o estado abaixo é o último que chegou, e a cor não vale para agora.';
 if(why==='esp')return 'O ESP32 respondeu com erro ou corpo inválido; a cor do alarme não vale para agora.';
 if(why==='link')return 'Sem conexão com o ESP32; a cor do alarme não vale para agora.';
 if(why==='reply')return 'O ESP32 respondeu, mas sem resposta utilizável do twin; o estado abaixo é o último que chegou.';
 if(why==='backlog')return `O envio está ${backlog} amostras atrás: o estado é dessa amostra, não do instante atual.`;
 return 'Sem resposta recente do twin'+(age!=null?` (há ${(age/1000).toFixed(0)} s)`:'')+'; a cor do alarme não vale para agora.';
}
function renderAlarm(w,age,backlog,why){
 if(w)seen={alarm:w.alarm,hypothesis:w.hypothesis,eligible:w.eligible};
 // O ring guarda a amostra em voo até a resposta chegar, então `backlog` é
 // quantas amostras são mais novas que a respondida. Atraso *acima* de duas
 // cadências é o critério da spec §8; com `>=` um único retry (> 1 s) já
 // dava backlog 2 e o card piscava sem cor (#103).
 const draining=backlog>BACKLOG_STALE;
 // `broken` é pegajoso: enquanto o painel não conseguir desenhar, nenhuma
 // resposta nova devolve a cor, nem a que chega no poll em que `t` repete
 // e o render nem é tentado (achado do Polol8).
 const fresh=!broken&&w&&age!=null&&age<STALE&&!draining;
 if(!seen){show('','Aguardando a primeira resposta do twin','','');return}
 const name=HYP[seen.hypothesis]||seen.hypothesis||'';
 if(!fresh){
  const label=seen.eligible&&ALARM[seen.alarm]?ALARM[seen.alarm][0]:'detecção indisponível';
  show('','Último estado: '+label,'',
   // Resposta velha vence o dreno: com o backend fora o backlog também cresce,
   // e culpar o dreno mandaria o operador para o lugar errado (#101).
   reasonText(broken?'panel':(why||(age==null||age>=STALE||!draining?'stale':'backlog')),age,backlog));
  return;
 }
 if(!seen.eligible){
  show('','Detecção indisponível','',
   'O passo não foi pontuado: ensaio de identificação, carência do detector após ativação ou lacuna, ou banda de incerteza ausente.');
  return;
 }
 const a=ALARM[seen.alarm];
 if(!a){show('','Estado desconhecido: '+seen.alarm,name,'');return}
 show(a[1],a[0],name,'');
}
function push(c,ys,x){c.data.datasets.forEach((d,i)=>{d.data.push({x,y:ys[i]});if(d.data.length>MAX)d.data.shift()});c.update()}
async function poll(){
 let answered=false,rendering=false;
 // Um fetch por vez: com o ESP32 lento, requisições empilhadas só atrasariam todas.
 if(busy)return;busy=true;
 try{
  const r=await fetch('/data',{cache:'no-store'});
  // Daqui em diante o ESP32 respondeu: um erro é dele ou do gateway, não do
  // link, e o card precisa dizer isso para não mandar checar a rede (#102).
  answered=true;
  if(!r.ok)throw new Error('HTTP '+r.status);
  const d=await r.json(),w=d.twin,l=d.link;
  const rtt=l.rtt_count?`${l.rtt_p50_ms} ms`:'—';
  const link=`enviadas ${l.sent_ok} · backlog ${l.backlog} · RTT p50 ${rtt}`;
  const age=d.reply_age_ms;
  // Corpo lido e com os campos do contrato à mão: daqui para baixo o que
  // falhar é desta página, não do ESP32 — inclusive o render do card e a
  // montagem do status (achado do Polol8).
  rendering=true;
  // O card vem antes de qualquer saída: ele é o que o DoD cronometra, e uma
  // amostra repetida (mesmo `t`) ainda confirma que o estado é de agora.
  renderAlarm(w,age,l.backlog,w?null:'reply');
  if(!w){status.textContent=(l.rtt_count?'Resposta do twin indisponível':'Aguardando a primeira resposta do twin')+' · '+link;return}
  const stale=age>=STALE;
  status.textContent=(stale?`Dados desatualizados (${(age/1000).toFixed(0)} s sem resposta) · `:'')+`t = ${(w.t/3600).toFixed(2)} h · ${link}`;
  if(w.t===lastT)return;
  // t voltou: a planta reiniciou, e duas runs no mesmo eixo embaralhariam as curvas.
  if(lastT!==null&&w.t<lastT)[temp,res].forEach(c=>c.data.datasets.forEach(s=>{s.data=[]}));
  lastT=w.t;const x=w.t/3600;
  push(temp,[w.oil_meas,w.oil_pred,w.hs_meas,w.hs_pred],x);
  // Banda centrada em zero (spec §8), e nula no canal sem σ: a banda é do
  // resíduo esperado, não um intervalo em volta do resíduo medido. Os dois
  // acumuladores são não-negativos e vão os dois acima de zero (o negativo
  // tracejado): o alarme compara max(P, N) com h, e desenhar N abaixo do eixo
  // sugeriria uma comparação com −h. Null quando o passo não foi pontuado.
  const bo=w.sigma_oil==null?null:Z*w.sigma_oil,bh=w.sigma_hs==null?null:Z*w.sigma_hs;
  push(res,[w.res_oil,w.res_hs,bo,bo==null?null:-bo,bh,bh==null?null:-bh,
   w.cusum_pos,w.cusum_neg],x);
  // Desenhou até o fim: o painel voltou, e a cor pode voltar com ele.
  if(broken){broken=null;renderAlarm(w,age,l.backlog,null)}
 }catch(e){
  if(rendering)throw e;  // o finally abaixo ainda solta o guarda `busy`
  status.textContent=(answered?'Resposta inválida do ESP32 (':'Sem conexão com o ESP32 (')+e.message+')';
  renderAlarm(null,null,0,answered?'esp':'link');
 }
 finally{busy=false}
}
// setTimeout depois de cada resposta, e não setInterval: com intervalo fixo um
// fetch mais longo que o resto do período cai no guarda `busy` e perde um tick
// inteiro, e o pior caso do card viraria 2×PERIOD (achado do Polol8). Em
// cadeia, o pior caso é PERIOD mais um round-trip.
// O try fica no laço e não só no poll(): uma exceção no próprio tratamento de
// erro rejeitaria o poll e encerraria a cadeia, congelando o card no último
// estado sem nenhum aviso de que envelheceu (#104).
// A cor cai junto com o aviso, e o rótulo também: um painel que não consegue
// renderizar não pode afirmar que a tarja vermelha é de agora — um card
// congelado no crítico é indistinguível de um crítico vivo (revisão do #109).
(async function loop(){for(;;){
 try{await poll()}catch(e){
  broken=e.message;console.error(e);
  // Preserva a causa primária que o poll já escreveu (uma falha de rede, por
  // exemplo): o erro do painel é sintoma, e trocar um pelo outro escondia a
  // causa (achado do Polol8).
  const prev=status.textContent.replace(/ · Erro no painel \(.*\)$/,'');
  status.textContent=(prev?prev+' · ':'')+'Erro no painel ('+e.message+')';
  // renderAlarm pode ser justamente o que quebrou; se ele também falhar, o
  // card é escrito na mão, porque a cor sozinha não basta: quem não distingue
  // cores lê o rótulo (achado do Polol8).
  try{renderAlarm(null,null,0,'panel')}
  catch(e2){card.className='card';state.textContent='Último estado (painel com erro)';
   hyp.textContent='';why.textContent='O painel falhou ao desenhar ('+e.message+'); a cor e o rótulo não valem para agora.'}
 }
 await new Promise(r=>setTimeout(r,PERIOD))}})();
</script>
</body>
</html>
)html";

const size_t kDashboardPageLen = sizeof(kDashboardPage) - 1;

namespace {

// Campo do overlay: o valor, ou `null` quando não há medida. Um helper e não
// três if/else, para que o próximo campo não esqueça o `isfinite` — um valor
// não-finito viraria literal que JSON.parse recusa, e a página perderia tudo
// por causa de um overlay.
void SetFiniteOrNull(JsonObject obj, const char* key, bool present, double value) {
  if (present && isfinite(value)) {
    obj[key] = value;
  } else {
    obj[key] = nullptr;
  }
}

}  // namespace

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
  // `alarm` e `hypothesis` saem de buffers do próprio TwinReply, que vive
  // enquanto esta função roda: as duas entram como ponteiro, sem cópia.
  StaticJsonDocument<JSON_OBJECT_SIZE(3) + JSON_OBJECT_SIZE(4) + JSON_OBJECT_SIZE(14)> doc;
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
    // Estado de detecção da **mesma** amostra das curvas acima, pelo mesmo
    // motivo: o card e a banda têm de descrever o resíduo que está plotado.
    twin["alarm"] = reply->alarm;
    twin["hypothesis"] = reply->fault_hypothesis[0] == '\0' ? static_cast<const char*>(nullptr)
                                                            : reply->fault_hypothesis;
    twin["eligible"] = reply->detection_eligible;
    // Acumuladores só quando o passo foi pontuado: fora disso o contrato manda
    // zero, e um zero plotado afirmaria ausência de desvio onde não houve medida.
    const bool scored = reply->detection_eligible;
    SetFiniteOrNull(twin, "cusum_pos", scored, reply->cusum_pos);
    SetFiniteOrNull(twin, "cusum_neg", scored, reply->cusum_neg);
    // Um σ por canal, independentes: a banda de um canal não depende do outro.
    SetFiniteOrNull(twin, "sigma_oil", reply->has_sigma_oil, reply->sigma_residual_oil_k);
    SetFiniteOrNull(twin, "sigma_hs", reply->has_sigma_hs, reply->sigma_residual_hs_k);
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
