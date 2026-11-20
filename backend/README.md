# Gate 3 → 4

O teste `tests/test_gate_3_4.py` executa a planta, sensores e perfil de ensaio
C++ reais contra o ajuste TRF/LSODA, em 20 seeds fixas. O
[protocolo e a reprodução](../docs/validation/gate-3-4.md) definem a cobertura
conjunta de ≥19/20 e o condicionamento <10⁸ em todas as runs. O JSON por seed
é preservado como artefato em cada versão Python do CI, inclusive em falha.

Na API 0.10.0, `POST /twin/identify` devolve `confidence_simultaneous_95`
(Bonferroni, quatro parâmetros). `confidence_95` e os ICs persistidos em
`GET /twin/state` continuam marginais. A revisão estatística está no
[PR #85](https://github.com/RukasuDesuu/hotspot-guard/pull/85); o relatório
mantém a medição original dos marginais, sem trocar seeds ou limiares.
