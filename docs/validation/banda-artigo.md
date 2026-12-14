# Banda de incerteza com ajuste real — medição da Seção 5.4 do artigo

Toda medição publicada da Fase 4 e da Fase 5 ativa o twin com os parâmetros de placa e
**covariância zero** (`twin.suite_run.activate_nominal_fit`; [`suite-5-2.md`](suite-5-2.md) §1b),
então a banda delas é o σ do sensor sozinho. Nenhuma registrava a banda que o Monte Carlo da 4.1
produz a partir de um ajuste **real**, que é o que o objetivo específico 4 do artigo pede. Esta
medição preenche isso. Não é gate nem critério de tarefa: é a evidência por trás de um parágrafo
do artigo.

## Protocolo

- **Ajuste:** o ensaio de identificação completo (degrau + PRBS, 147 600 s, 2 461 amostras) sobre a
  planta C++ do firmware **com os parâmetros de placa**, sementes de sensor 0–19, pelo mesmo
  `measured_trial` e o mesmo `fit` da bateria do Gate 3 → 4.
- **Ativação:** a linha de ensaio `succeeded` com os parâmetros, o RMS, o cond(JᵀJ) e a
  **covariância do próprio ajuste**, pelo mesmo caminho do `activate_nominal_fit`, só que com a
  covariância real. O ensemble de 500 membros sai dela.
- **Planta:** dois dias simulados do perfil nominal (`host_plant.plant_run`), sensores com
  sementes 9 000–9 019, disjuntas das do ensaio. Tudo passa por `POST /twin/step`
  (`suite_run.step_responses`).
- **Medição:** só o segundo dia (fora da carência de 5·τ_o), só os passos pontuados: σ_r por canal
  e a fração de amostras com |resíduo| ≤ 1,96 σ_r.

Executado em `3c217ec`, Python 3.11.15, SciPy 1.16.3; 16 s por semente.

## Resultado

| | |
|---|---|
| Amostras | 57 640 (20 sementes × 2 canais × 1 441) |
| σ_r | 0,3000 a 0,3002 K nos dois canais |
| Parcela da identificação em σ_r | ≤ √(0,3002² − 0,3²) ≈ **0,012 K** |
| Dentro de ±1,96 σ_r | **94,8 %** agregado (93,2 % a 95,9 % por semente e canal), contra 95 % |
| Média do resíduo por semente | −0,018 K a +0,027 K |

A identificação quase não se propaga para a temperatura prevista: com os intervalos da bateria do
Gate 3 → 4, a dispersão do ensemble é uma ordem de grandeza menor que o sensor. Isso dá base medida
à convenção de covariância zero das Fases 4 e 5: o viés que ela introduz tem a direção que
[`suite-5-2.md`](suite-5-2.md) §1b já registrava (um ajuste real alarga a banda e só atrasa o
alarme), e o tamanho é este — σ_r 0,07 % maior.

O agregado de 94,8 % fica 1,9 erro padrão binomial abaixo de 95 % se as amostras fossem
independentes. Não são inteiramente: dentro de uma semente o erro de parâmetro é o mesmo em todo o
dia. Não há aqui evidência de banda estreita demais.

| Semente | RMS do ajuste (K) | σ_r óleo máx. (K) | σ_r hotspot máx. (K) | Dentro, óleo | Dentro, hotspot | Média óleo (K) | Média hotspot (K) |
|---|---|---|---|---|---|---|---|
| 0 | 0,2956 | 0,3002 | 0,3002 | 95,1 % | 94,4 % | +0,0009 | +0,0163 |
| 1 | 0,3048 | 0,3002 | 0,3002 | 94,1 % | 94,5 % | +0,0275 | -0,0092 |
| 2 | 0,3015 | 0,3002 | 0,3002 | 94,6 % | 94,2 % | +0,0029 | -0,0058 |
| 3 | 0,2986 | 0,3002 | 0,3002 | 95,9 % | 94,9 % | -0,0106 | +0,0089 |
| 4 | 0,3026 | 0,3002 | 0,3002 | 95,8 % | 94,8 % | -0,0010 | -0,0165 |
| 5 | 0,3004 | 0,3002 | 0,3002 | 93,5 % | 95,6 % | -0,0027 | -0,0100 |
| 6 | 0,2980 | 0,3002 | 0,3002 | 94,9 % | 95,0 % | -0,0117 | -0,0010 |
| 7 | 0,2986 | 0,3002 | 0,3002 | 94,3 % | 94,7 % | +0,0081 | -0,0020 |
| 8 | 0,2966 | 0,3002 | 0,3002 | 95,9 % | 94,3 % | -0,0042 | +0,0034 |
| 9 | 0,2988 | 0,3002 | 0,3002 | 93,8 % | 95,1 % | +0,0062 | +0,0160 |
| 10 | 0,2991 | 0,3002 | 0,3002 | 95,3 % | 94,5 % | -0,0035 | +0,0199 |
| 11 | 0,2993 | 0,3002 | 0,3002 | 94,7 % | 94,8 % | -0,0069 | -0,0056 |
| 12 | 0,2969 | 0,3002 | 0,3002 | 94,9 % | 95,7 % | +0,0077 | +0,0030 |
| 13 | 0,2982 | 0,3002 | 0,3002 | 94,7 % | 95,4 % | -0,0011 | -0,0184 |
| 14 | 0,2984 | 0,3002 | 0,3002 | 95,8 % | 94,8 % | -0,0058 | +0,0028 |
| 15 | 0,2971 | 0,3002 | 0,3002 | 94,4 % | 95,7 % | +0,0076 | +0,0113 |
| 16 | 0,3025 | 0,3002 | 0,3002 | 94,8 % | 95,4 % | -0,0014 | +0,0033 |
| 17 | 0,3050 | 0,3002 | 0,3002 | 95,4 % | 93,7 % | +0,0028 | +0,0058 |
| 18 | 0,2998 | 0,3002 | 0,3002 | 94,9 % | 93,2 % | -0,0069 | -0,0008 |
| 19 | 0,2987 | 0,3002 | 0,3002 | 94,8 % | 94,9 % | +0,0068 | +0,0003 |

## Reprodução

Da pasta `backend/`, com o script abaixo salvo fora do repositório:

```bash
uv run python banda.py $(seq -s, 0 19)
```

```python
"""5.4 do artigo: banda de incerteza com ajuste real (covariância do ensaio), planta de placa."""
import json, sys, time
from dataclasses import asdict
import numpy as np
sys.path.insert(0, "tests")
from test_gate_3_4 import measured_trial
from twin import host_plant, suite_run
from twin.identification_trial import window_from_samples
from twin.identify import THERMAL_PARAMETER_NAMES, fit
from twin.model import NOMINAL
from twin.storage import Sample

DAY = 86400.0
seeds = [int(s) for s in sys.argv[1].split(",")]
plant = host_plant.plant_run(2 * DAY)
out = []
for seed in seeds:
    t0 = time.perf_counter()
    rows = measured_trial(seed, NOMINAL)
    samples = [Sample(t=r[0], I_load=r[1], theta_amb=r[7], theta_oil_meas=r[4],
                      theta_hs_meas=r[5], I_load_before=r[6]) for r in rows]
    f = fit(window_from_samples(samples, 0.0, 147600.0))
    oil, hs = plant.measure(9000 + seed)
    res = {"oil": [], "hs": [], "s_oil": [], "s_hs": []}
    suite_run._twin_log_level(False)
    with suite_run.twin_session() as store:
        trial, _ = store.begin_trial(suite_run.SUITE_SESSION, 0, time.time_ns(), 10**12)
        v = {"status": "succeeded", "rms_k": f.rms_k, "condition_jtj": f.condition_number,
             "covariance_json": json.dumps(f.covariance.tolist())}
        for i, n in enumerate(THERMAL_PARAMETER_NAMES):
            v[n] = getattr(f.params, n); v[f"ci95_{n}"] = float(f.ci95_half_width[i])
        store.update_trial(trial, **v)
        for step, a in suite_run.step_responses(plant, oil, hs):
            if step.t < DAY or not step.scored or a.sigma_residual_oil_k is None:
                continue
            res["oil"].append(a.residual_oil); res["hs"].append(a.residual_hs)
            res["s_oil"].append(a.sigma_residual_oil_k); res["s_hs"].append(a.sigma_residual_hs_k)
    r = {k: np.array(x) for k, x in res.items()}
    out.append({
        "seed": seed, "n": int(r["oil"].size),
        "params": asdict(f.params), "rms_k": f.rms_k,
        "sigma_oil_min_max": [float(r["s_oil"].min()), float(r["s_oil"].max())],
        "sigma_hs_min_max": [float(r["s_hs"].min()), float(r["s_hs"].max())],
        "inside_oil": float(np.mean(np.abs(r["oil"]) <= 1.96 * r["s_oil"])),
        "inside_hs": float(np.mean(np.abs(r["hs"]) <= 1.96 * r["s_hs"])),
        "mean_oil": float(r["oil"].mean()), "mean_hs": float(r["hs"].mean()),
        "elapsed_s": time.perf_counter() - t0,
    })
    print(json.dumps(out[-1]), flush=True)
```
