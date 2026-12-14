# Vida consumida sob perfil nominal e sob sobrecarga — medição da Seção 5.7 do artigo

A suíte da Fase 5 publica a razão entre a vida consumida da F-005 e a do cenário nominal
(`life_ratio`, [`suite-5-2.md`](suite-5-2.md)), porque é esse o critério da especificação. Os
**valores absolutos** — quantas horas de vida o dia nominal consome, qual o pico de ponto quente em
cada caso — nunca tinham sido registrados, e a Seção 5.7 do artigo os afirma. Esta medição é a
evidência deles. Não é gate nem critério de tarefa.

## Protocolo

- **Planta:** `host_plant.plant_run` e `host_plant.fault_plant_run`, isto é, a mesma planta C++ do
  firmware que a suíte usa, com os parâmetros de placa e ambiente fixa de 25 °C.
- **Duração:** dois dias simulados. O primeiro é aquecimento e é descartado, como na suíte; a
  medição é só o segundo, para que a trajetória não carregue a condição inicial.
- **Sobrecarga:** `Fault(since_s = 1 dia + 06 h, k_scale = 1,3)`, que é a F-005 como a suíte a
  injeta: o pico do perfil diário multiplicado por 1,3 a partir das 06 h do dia medido.
- **Vida:** `life.cumulative_life_s` sobre o ponto quente **verdadeiro** da planta, sem sensor. É a
  vida que a unidade de fato gastou, e não a que o gêmeo prevê — a distinção que
  [`report-6-1.md`](report-6-1.md) registra.

Executado em `6f581ea`, Python 3.11.15.

## Resultado

| | Perfil nominal | F-005 (pico × 1,3 a partir das 06 h) |
|---|---|---|
| Vida consumida em 24 h | **2,57 h** | **51,30 h** |
| Ponto quente máximo | **93,4 °C** | **122,3 °C** |
| Óleo de topo máximo | 72,2 °C | 92,7 °C |
| K máximo | 1,01 | 1,31 |

A razão é 19,96, contra o requisito de mais que o dobro, e o pico de 122,3 °C excede em 2,3 K o
limite de 120 °C da Tabela 2 da IEC 60076-7:2018 para carregamento normal cíclico — limite que o
gêmeo não avalia (spec §4.1 d).

Esse pico é bem menor que os 137,1 °C que a spec §9 calcula para K = 1,3, e a diferença não é
divergência: os 137,1 °C são o **regime permanente** sob K = 1,3 contínuo, enquanto o cenário leva o
perfil diário ao pico por poucas horas, longe do regime.

## Carga nominal constante, por cálculo

Os dois pontos de comparação da Seção 5.7 não precisam da planta, porque são regime permanente, e
saem das Eq. (5) a (8) com K = 1: Δθ_o = Δθ_or = 55 K e Δθ_h = Δθ_hr = 23 K, isto é 78 K de
elevação de ponto quente.

- A 20 °C de ambiente, θ_h = 98 °C, que é o ponto de referência V = 1 da lei de envelhecimento:
  **24 h de vida por dia**, exatamente.
- A 25 °C, que é a ambiente fixa deste trabalho, θ_h = 103 °C e V = 2^(5/6) = 1,783:
  **42,8 h por dia**.

A razão de 1,78 entre os dois é o custo da ambiente fixa, discutido na Seção 4.10 c) do artigo.

## Reprodução

Da pasta `backend/`, com o script abaixo salvo fora do repositório:

```bash
uv run python vida.py
```

```python
"""5.7 do artigo: vida consumida e pico de ponto quente, nominal e sob F-005."""
import numpy as np
from twin import host_plant, life

DAY = 86400.0
nom = host_plant.plant_run(2 * DAY)
f005 = host_plant.fault_plant_run(2 * DAY, host_plant.Fault(since_s=DAY + 6 * 3600, k_scale=1.3))

for name, run in (("nominal", nom), ("F-005", f005)):
    m = run.t_s >= DAY
    t, hs = run.t_s[m] - DAY, run.theta_hs_k[m]
    cum = life.cumulative_life_s(hs, t)
    print(f"{name}: vida 24 h = {cum[-1] / 3600:.2f} h | hotspot max = {hs.max() - 273.15:.1f} C "
          f"| oleo max = {run.theta_oil_k[m].max() - 273.15:.1f} C | K max = {run.k_load[m].max():.2f}")
```
