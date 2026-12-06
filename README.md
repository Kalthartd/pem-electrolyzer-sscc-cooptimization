# Co-optimización de Hidrógeno Verde y Servicios Complementarios en PyPSA (WIP)

![Estado](https://img.shields.io/badge/Estado-En%20Desarrollo%20(WIP)-yellow)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Framework](https://img.shields.io/badge/PyPSA-Linopy%20%7C%20HiGHS-green)

Repositorio de simulación tecno-económica desarrollado en el marco del **Proyecto de Título**. El modelo evalúa el despacho conjunto de energía y reserva secundaria de frecuencia (**CSF+**) mediante flujo de carga óptimo en corriente continua (**DC-OPF**) para una planta de electrólisis PEM de $10\text{ MW}$ conectada al Sistema Eléctrico Nacional (SEN) de Chile[cite: 1, 2].

---

## Estructura del Repositorio

```text
pem-electrolyzer-sscc-cooptimization/
├── data/
│   └── red_4barras_PyPSA_inputs.xlsx  # Parámetros circuitales y series PMP 2027 (CEN)
├── results/
│   └── figuras/                       # Gráficos exportados de despacho, CMg, SoC y reservas
├── src/
│   └── cooptimization_model.py        # Modelo DC-OPF y co-optimización en PyPSA + Linopy
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Topología de la Red Zonal Equivalente (220 kV)

El sistema modela un equivalente zonal de 4 barras en $220\text{ kV}$ del Norte Grande de Chile, parametrizado con datos de Infotécnica y el Programa de Mediano Plazo (PMP 2027) del Coordinador Eléctrico Nacional (CEN)[cite: 6, 7]:

```text
  [Parque Solar 50 MW]                                            [Demanda Minera]
           │                                                             │
           ▼                                                             ▼
  ( Mejillones 220 kV ) ─── 115 km / 680 MVA ───► ( Encuentro 220 kV ) ──┴── 85 km / 550 MVA ──► ( O'Higgins 220 kV )
           │                                               │
           ▼                                        390 km / 600 MVA
  [Electrolizador PEM 10 MW]                               │
           │                                               ▼
  ( Mejillones H2 )                               ( Cardones 220 kV ) ◄── [Red SEN Sur / Gen. Térmica]
           │
           ├──► [Buffer 450 bar (2.285,7 kg H2)]
           └──► [Offtaker Industrial (142,86 kg/h)]
```

---

## Formulación Matemática y Restricciones en Linopy

El problema minimiza el costo total de despacho térmico y el costo de oportunidad de mantener reserva rodante rápida sobre el horizonte horario $\mathcal{T}$ ($744\text{ h}$ en la validación piloto)[cite: 2, 4]:

$$\min_{\Xi} Z = \sum_{t \in \mathcal{T}} \left[ \sum_{i \in \mathcal{G}} C_{i,t}^{\text{gen}} \cdot P_{i,t}^{\text{gen}} + c_{\text{res}}^{\text{gen}} \cdot R_{\text{gen},t}^{\text{up}} \right]$$

### Acoplamiento Power-to-Gas y Reserva Secundaria ($\text{CSF}^+$)
* **Rango operativo PEM:** $P_{\min}^{\text{pem}} \le P_t^{\text{pem}} \le P_{\text{nom}}^{\text{pem}}$, con $P_{\min}^{\text{pem}} = 1{,}0\text{ MW}$ ($10\%$) para evitar *gas crossover* y rendimiento $\eta_{\text{pem}} = 19{,}0476\text{ kg H}_2/\text{MWh}$ ($52{,}5\text{ kWh/kg}$)[cite: 5].
* **Balance del estanque buffer ($450\text{ bar}$):** $M_t^{\text{buf}} = M_{t-1}^{\text{buf}} + \eta_{\text{pem}} P_t^{\text{pem}} - \dot{m}_t^{\text{offtaker}}$, acotado entre $10\%$ y $100\%$ de su capacidad con condición cíclica ($M_{0}^{\text{buf}} = M_{\vert{}\mathcal{T}\vert{}}^{\text{buf}}$)[cite: 5, 6].
* **Inyección de restricciones de reserva en `Linopy` (`extra_functionality`):**
  La holgura de reducción de consumo del electrolizador ($R_{\text{load},t}^{\text{up}} = P_t^{\text{pem}} - P_{\min}^{\text{pem}}$) compite directamente contra la reserva térmica convencional ($c_{\text{res}}^{\text{gen}} = 12\text{ USD/MW-h}$) para cubrir el requerimiento zonal de $45\text{ MW}$, extrayendo el precio sombra $\mu_t^{\text{up}}$ de la variable dual[cite: 4, 6, 13]:

```python
r_gen_up = m.add_variables(lower=0.0, upper=2500.0, coords=[snapshots], name="Reserva_Gen_Up")
m.add_constraints(p_gen + r_gen_up <= 2500.0, name="Limite_Capacidad_Gen_Cardones")

r_load_up = p_link - 1.0
m.add_constraints(r_gen_up + r_load_up >= 45.0, name="Reserva_Secundaria_Up")
m.objective += (r_gen_up * 12.0).sum()
```

---

## Resultados Piloto (Ventana de 744 Horas)

Evaluación considerando un $\text{CAPEX}$ de $11\text{ MUSD}$ ($1.100\text{ USD/kW}$) a $20\text{ años}$ con $\text{WACC} = 7\%$ ($\text{CRF} = 0{,}09439$) y suministro continuo al *offtaker* de $142{,}86\text{ kg H}_2/\text{h}$[cite: 6, 7, 10]:

| Métrica / Parámetro | Caso 1: Base Rígido ($7{,}5\text{ MW}$) | Caso 2: Arbitraje Spot | Caso 3: Co-optimizado (Spot + SSCC) | Unidad |
| :--- | :---: | :---: | :---: | :---: |
| **Rango de modulación PEM** | $7{,}50$ (plano) | $1{,}00 - 10{,}00$ | $1{,}00 - 10{,}00$ | $\text{MW}$ |
| **Producción acumulada $\text{H}_2$** | $106.285{,}71$ | $106.285{,}71$ | $106.285{,}71$ | $\text{kg}$ |
| **Costo eléctrico bruto mensual** | $290.592{,}00$ | $283.882{,}70$ | $283.882{,}70$ | $\text{USD}$ |
| **Reserva media aportada ($R_{\text{load}}^{\text{up}}$)** | $0{,}00$ | $0{,}00$ | $6{,}50$ | $\text{MW}$ |
| **Precio sombra medio ($\mu_t^{\text{up}}$)** | $0{,}00$ | $0{,}00$ | $12{,}00$ | $\text{USD/MW-h}$ |
| **Ingresos por SSCC ($\text{CSF}^+$)** | $0{,}00$ | $0{,}00$ | $58.032{,}00$ | $\text{USD}$ |
| **Costo operacional neto mensual** | $290.592{,}00$ | $283.882{,}70$ | $225.850{,}70$ | $\text{USD}$ |
| **LCOH resultante** | **$3{,}784$** | **$3{,}720$** | **$3{,}174$** | **$\text{USD/kg H}_2$** |
| **Variación porcentual LCOH** | — | **$-1{,}67\%$** | **$-16{,}10\%$** | — |

---

## Instalación y Ejecución

1. **Clonar el repositorio e instalar dependencias:**
   ```bash
   git clone [https://github.com/](https://github.com/)<tu-usuario>/pem-electrolyzer-sscc-cooptimization.git
   cd pem-electrolyzer-sscc-cooptimization
   pip install -r requirements.txt
   ```

2. **Ejecutar el modelo de simulación:**
   ```bash
   python src/cooptimization_model.py
   ```
   Los resultados numéricos se imprimen en consola y las figuras se exportan automáticamente en `results/figuras/`[cite: 13].

---
