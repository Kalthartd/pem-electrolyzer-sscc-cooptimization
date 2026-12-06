from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pypsa

# ==============================================================================
# 0. CONFIGURACIÓN DE RUTAS DEL PROYECTO
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_PATH = BASE_DIR / "data" / "red_4barras_PyPSA_inputs.xlsx"
FIGURES_DIR = BASE_DIR / "results" / "figuras"
FIGURES_DIR.mkdir(parents=True, exist_ok=True)

# ==============================================================================
# 1. CARGA DE DATOS DESDE EL EXCEL ESTRUCTURADO
# ==============================================================================
if not DATA_PATH.exists():
    raise FileNotFoundError(
        f"No se encontró el archivo de entrada en: {DATA_PATH}\n"
        "Asegúrate de colocar 'red_4barras_PyPSA_inputs.xlsx' en la carpeta 'data/'."
    )

df_buses = pd.read_excel(DATA_PATH, sheet_name="Buses")
df_lines = pd.read_excel(DATA_PATH, sheet_name="Lines")
df_gen = pd.read_excel(DATA_PATH, sheet_name="Generators")
df_ts = pd.read_excel(DATA_PATH, sheet_name="TimeSeries_8760h")

# Ventana del mes piloto (744 horas continuas a partir de la hora 2000)
HORAS_PILOTO = 744
IDX_INICIO = 2000
sub_ts = (
    df_ts.iloc[IDX_INICIO : IDX_INICIO + HORAS_PILOTO]
    .copy()
    .reset_index(drop=True)
)
sub_ts["Fecha_Hora"] = pd.to_datetime(sub_ts["Fecha_Hora"])
snapshots = pd.DatetimeIndex(sub_ts["Fecha_Hora"])


# ==============================================================================
# 2. DEFINICIÓN DE LA FUNCIÓN DE RESERVA SECUNDARIA (LINOPY CON COSTO DE SSCC)
# ==============================================================================
def agregar_restricciones_reserva(network: pypsa.Network, snapshots: pd.DatetimeIndex) -> None:
    """Añade la restricción sistémica de reserva secundaria a subir (CSF+)

    con costo de oportunidad explícito para los generadores térmicos.
    """
    m = network.model

    # Variables de despacho
    p_link = m.variables["Link-p"].loc[:, "Electrolizador_PEM"]
    p_gen = m.variables["Generator-p"].loc[:, "Gen_Grid_Cardones"]

    # 1. Variable independiente de reserva aportada por el generador [MW]
    r_gen_up = m.add_variables(
        lower=0.0, upper=2500.0, coords=[snapshots], name="Reserva_Gen_Up"
    )

    # 2. Restricción de capacidad máxima del generador: Generación + Reserva <= P_nom
    m.add_constraints(
        p_gen + r_gen_up <= 2500.0, name="Limite_Capacidad_Gen_Cardones"
    )

    # 3. Holgura de reserva a subir del electrolizador (reducción de consumo):
    # R_load^up <= P_t - P_min (donde P_min = 1.0 MW por seguridad de gas crossover)
    r_load_up = p_link - 1.0

    # 4. Requerimiento de reserva secundaria zonal del CEN (45 MW)
    req_reserva = 45.0

    # Restricción sistémica de reserva <--> [mu_t^up]
    m.add_constraints(
        r_gen_up + r_load_up >= req_reserva, name="Reserva_Secundaria_Up"
    )

    # 5. Costo de oportunidad de la reserva térmica (referencia CEN: 12 USD/MW-h)
    costo_reserva_termica = 12.0
    m.objective += (r_gen_up * costo_reserva_termica).sum()


# ==============================================================================
# 3. CONSTRUCCIÓN DE LA RED EN PyPSA
# ==============================================================================
n = pypsa.Network()
n.set_snapshots(snapshots)

# A. Definición de Carriers
n.add("Carrier", name="AC", color="#1f77b4")
n.add("Carrier", name="H2", color="#2ca02c")
n.add("Carrier", name="Solar", color="#ff7f0e")
n.add("Carrier", name="Grid", color="#7f7f7f")

# B. Barras Eléctricas (220 kV)
for _, row in df_buses.iterrows():
    n.add("Bus", name=row["Bus"], v_nom=row["v_nom [kV]"], carrier="AC")

# C. Barra Química para Hidrógeno
n.add("Bus", name="Mejillones H2", carrier="H2")

# D. Líneas de Transmisión
for _, row in df_lines.iterrows():
    n.add(
        "Line",
        name=row["Line"],
        bus0=row["Bus0"],
        bus1=row["Bus1"],
        x=row["x [ohm]"],
        r=row["r [ohm]"],
        s_nom=row["s_nom [MVA]"],
    )

# E. Generadores Equivalentes
n.add(
    "Generator",
    name="Gen_Solar_Mejillones",
    bus="Mejillones 220",
    p_nom=50.0,
    carrier="Solar",
    marginal_cost=0.0,
)

n.add(
    "Generator",
    name="Gen_Grid_Cardones",
    bus="Cardones 220",
    p_nom=2500.0,
    carrier="Grid",
    marginal_cost=sub_ts["CMg_Cardones"].values,
)

# F. Demandas Eléctricas Inflexibles del SEN
n.add("Load", name="Demanda_Encuentro", bus="Encuentro 220", p_set=sub_ts["Demanda_Encuentro"].values)
n.add("Load", name="Demanda_Ohiggins", bus="O'Higgins 220", p_set=sub_ts["Demanda_Ohiggins"].values)
n.add("Load", name="Demanda_Cardones", bus="Cardones 220", p_set=sub_ts["Demanda_Cardones"].values)

# G. Electrolizador PEM (10 MW)
eta_kg_por_mwh = 1000.0 / 52.5  # 19.0476 kg H2/MWh

n.add(
    "Link",
    name="Electrolizador_PEM",
    bus0="Mejillones 220",
    bus1="Mejillones H2",
    p_nom=10.0,
    p_min_pu=0.10,  # Mínimo técnico 10% (1 MW)
    efficiency=eta_kg_por_mwh,
)

# H. Estanque Buffer a 450 bar (12 h de autonomía base)
E_NOM_BUFFER = 2285.7  # kg H2
E_MIN_PU_BUFFER = 0.10  # Colchón mínimo 10% (228.6 kg H2)

n.add(
    "Store",
    name="Buffer_450bar",
    bus="Mejillones H2",
    e_nom=E_NOM_BUFFER,
    e_min_pu=E_MIN_PU_BUFFER,
    e_cyclic=True,
)

# I. Demanda Plana del Offtaker Industrial (75% régimen nominal)
m_offtaker_flat = (10.0 * 0.75) * eta_kg_por_mwh  # 142.86 kg/h
n.add(
    "Load",
    name="Demanda_Offtaker_H2",
    bus="Mejillones H2",
    p_set=m_offtaker_flat,
)

# ==============================================================================
# 4. RESOLUCIÓN: CASO CO-OPTIMIZADO (SPOT + RESERVA SECUNDARIA)
# ==============================================================================
print("--> Resolviendo Caso Co-optimizado (Spot + SSCC) con HiGHS...")
status_opt, condition_opt = n.optimize(
    solver_name="highs",
    extra_functionality=agregar_restricciones_reserva,
)
print(f"Caso Co-optimizado - Estado: {status_opt}, Condición: {condition_opt}")

# Extracción temprana de variables Linopy antes de liberar el solver model
try:
    mu_up = n.model.constraints["Reserva_Secundaria_Up"].dual.to_pandas().clip(lower=0.0)
    r_gen_up_series = n.model.variables["Reserva_Gen_Up"].solution.to_pandas()
except Exception:
    mu_up = pd.Series(0.0, index=snapshots)
    r_gen_up_series = pd.Series(0.0, index=snapshots)

# ==============================================================================
# 5. RESOLUCIÓN: CASO BASE (INFLEXIBLE A 7.5 MW)
# ==============================================================================
print("\n--> Configurando y resolviendo Caso Base (Inflexible)...")
if hasattr(n, "model") and n.model is not None:
    n.model.solver_model = None

n_base = n.copy()
n_base.links.loc["Electrolizador_PEM", "p_min_pu"] = 0.75
n_base.links.loc["Electrolizador_PEM", "p_max_pu"] = 0.75

status_base, condition_base = n_base.optimize(solver_name="highs")
print(f"Caso Base - Estado: {status_base}, Condición: {condition_base}")

# ==============================================================================
# 6. EXTRACCIÓN DE RESULTADOS Y CÁLCULO DE LCOH
# ==============================================================================
p_pem_opt = n.links_t.p0["Electrolizador_PEM"]
p_pem_base = n_base.links_t.p0["Electrolizador_PEM"]
soc_buffer_opt = n.stores_t.e["Buffer_450bar"]
cmg_mejillones = n.buses_t.marginal_price["Mejillones 220"]

m_total_opt = (-n.links_t.p1["Electrolizador_PEM"]).sum()
m_total_base = (-n_base.links_t.p1["Electrolizador_PEM"]).sum()

costo_elec_opt = (p_pem_opt * cmg_mejillones).sum()
costo_elec_base = (p_pem_base * cmg_mejillones).sum()

reserva_aportada_pem = (p_pem_opt - 1.0).clip(lower=0.0)
ingresos_sscc = (reserva_aportada_pem * mu_up).sum()

# Parámetros de Inversión (11 MUSD, 20 años, WACC 7%)
capex_total = 11_000_000.0
wacc = 0.07
n_anios = 20
crf = (wacc * (1 + wacc) ** n_anios) / ((1 + wacc) ** n_anios - 1)
costo_fijo_mes = ((capex_total * crf) + (capex_total * 0.025)) * (HORAS_PILOTO / 8760.0)

lcoh_base = (costo_fijo_mes + costo_elec_base) / m_total_base
lcoh_spot = (costo_fijo_mes + costo_elec_opt) / m_total_opt
lcoh_coop_sscc = (costo_fijo_mes + (costo_elec_opt - ingresos_sscc)) / m_total_opt

ahorro_spot_pct = ((lcoh_base - lcoh_spot) / lcoh_base) * 100.0
ahorro_total_pct = ((lcoh_base - lcoh_coop_sscc) / lcoh_base) * 100.0

print("\n=======================================================")
print("          EVALUACIÓN COMPARATIVA HITO 2 (744 h)        ")
print("=======================================================")
print(f"Hidrógeno total producido:         {m_total_opt:,.2f} kg H2")
print(f"Costo Eléctrico Caso Base:         $ {costo_elec_base:,.2f} USD")
print(f"Costo Eléctrico Co-optimizado:     $ {costo_elec_opt:,.2f} USD")
print(f"Reserva media aportada por PEM:    {reserva_aportada_pem.mean():.2f} MW")
print(f"Precio sombra medio (mu_t^up):     {mu_up.mean():.2f} USD/MW-h")
print(f"Ingresos calculados por SSCC:      $ {ingresos_sscc:,.2f} USD")
print("-------------------------------------------------------")
print(f"LCOH Caso 1 (Base Rígido):         {lcoh_base:.3f} USD/kg H2")
print(f"LCOH Caso 2 (Solo Arbitraje Spot): {lcoh_spot:.3f} USD/kg H2 (-{ahorro_spot_pct:.2f}%)")
print(f"LCOH Caso 3 (Spot + SSCC):         {lcoh_coop_sscc:.3f} USD/kg H2 (-{ahorro_total_pct:.2f}%)")
print("=======================================================\n")

# ==============================================================================
# 7. VERIFICACIÓN DE FLUJOS EN LÍNEAS DE TRANSMISIÓN
# ==============================================================================
print("--> Verificación de carga en líneas de transmisión:")
line_flows = n.lines_t.p0.abs().max()
for line_name in n.lines.index:
    capacidad = n.lines.loc[line_name, "s_nom"]
    flujo_max = line_flows[line_name]
    cargas_pct = (flujo_max / capacidad) * 100.0
    print(f" - {line_name:24s}: Flujo Máx = {flujo_max:6.1f} MW / {capacidad:5.1f} MVA ({cargas_pct:5.1f}% carga)")


# ==============================================================================
# 8. GENERACIÓN Y EXPORTACIÓN AUTOMÁTICA DE FIGURAS (VENTANA 168 HORAS)
# ==============================================================================
def exportar_graficos(ventana_horas: int = 168) -> None:
    """Genera y guarda los 3 gráficos clave de operación en results/figuras/."""
    horas = np.arange(ventana_horas)
    p_opt_w = p_pem_opt.iloc[:ventana_horas].values
    p_base_w = p_pem_base.iloc[:ventana_horas].values
    cmg_w = cmg_mejillones.iloc[:ventana_horas].values
    soc_w = soc_buffer_opt.iloc[:ventana_horas].values
    r_pem_w = reserva_aportada_pem.iloc[:ventana_horas].values
    r_gen_w = r_gen_up_series.iloc[:ventana_horas].values

    # --- FIGURA 1: Despacho Horario PEM vs. Costo Marginal en Mejillones ---
    fig, ax1 = plt.subplots(figsize=(11, 4.5), dpi=300)
    ax1.step(horas, p_opt_w, where="mid", color="#1f77b4", linewidth=1.8, label="PEM Co-optimizado (1–10 MW)")
    ax1.plot(horas, p_base_w, color="#d62728", linestyle="--", linewidth=1.4, label="Caso Base Rígido (7,5 MW)")
    ax1.set_xlabel("Horas continuas de simulación [h]", fontsize=10, fontweight="bold")
    ax1.set_ylabel("Potencia Consumida PEM [MW]", color="#1f77b4", fontsize=10, fontweight="bold")
    ax1.set_ylim(0, 11.5)
    ax1.tick_params(axis="y", labelcolor="#1f77b4")
    ax1.grid(True, linestyle="--", alpha=0.5)

    ax2 = ax1.twinx()
    ax2.plot(horas, cmg_w, color="#ff7f0e", linewidth=1.4, alpha=0.85, label="CMg Mejillones 220 kV")
    ax2.set_ylabel("Costo Marginal [USD/MWh]", color="#ff7f0e", fontsize=10, fontweight="bold")
    ax2.tick_params(axis="y", labelcolor="#ff7f0e")

    lines_1, labels_1 = ax1.get_legend_handles_labels()
    lines_2, labels_2 = ax2.get_legend_handles_labels()
    ax1.legend(lines_1 + lines_2, labels_1 + labels_2, loc="upper right", fontsize=8.5, framealpha=0.9)
    plt.title("Despacho Horario del Electrolizador PEM vs. Costo Marginal en Mejillones (168 h)", fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIGURES_DIR / "01_despacho_pem_vs_cmg.png")
    plt.close(fig)

    # --- FIGURA 2: Estado de Carga (Inventario) del Estanque Buffer 450 bar ---
    fig, ax1 = plt.subplots(figsize=(11, 4.5), dpi=300)
    ax1.plot(horas, soc_w, color="#2ca02c", linewidth=2.0, label="Inventario H2 (Buffer 450 bar)")
    ax1.axhline(E_NOM_BUFFER, color="#555555", linestyle=":", linewidth=1.2, label=f"Capacidad Máx. ({E_NOM_BUFFER:.1f} kg)")
    ax1.axhline(E_NOM_BUFFER * E_MIN_PU_BUFFER, color="#d62728", linestyle="--", linewidth=1.2, label=f"Colchón Mín. 10% ({E_NOM_BUFFER * E_MIN_PU_BUFFER:.1f} kg)")
    ax1.set_xlabel("Horas continuas de simulación [h]", fontsize=10, fontweight="bold")
    ax1.set_ylabel("Inventario de Hidrógeno [kg H2]", color="#2ca02c", fontsize=10, fontweight="bold")
    ax1.set_ylim(0, E_NOM_BUFFER * 1.12)
    ax1.tick_params(axis="y", labelcolor="#2ca02c")
    ax1.grid(True, linestyle="--", alpha=0.5)

    ax2 = ax1.twinx()
    ax2.step(horas, p_opt_w, where="mid", color="#1f77b4", alpha=0.35, linewidth=1.2, label="Potencia PEM [MW]")
    ax2.set_ylabel("Potencia Consumida PEM [MW]", color="#1f77b4", fontsize=10, fontweight="bold")
    ax2.set_ylim(0, 11.5)
    ax2.tick_params(axis="y", labelcolor="#1f77b4")

    lines_1, labels_1 = ax1.get_legend_handles_labels()
    lines_2, labels_2 = ax2.get_legend_handles_labels()
    ax1.legend(lines_1 + lines_2, labels_1 + labels_2, loc="upper left", fontsize=8.5, framealpha=0.9)
    plt.title("Estado de Carga del Estanque Buffer (450 bar) y Modulación PEM (168 h)", fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIGURES_DIR / "02_estado_carga_buffer.png")
    plt.close(fig)

    # --- FIGURA 3: Aporte de Reserva Secundaria a Subir (CSF+) ---
    fig, ax = plt.subplots(figsize=(11, 4.5), dpi=300)
    ax.stackplot(
        horas,
        r_pem_w,
        r_gen_w,
        labels=["Reserva PEM (CSF+ vía reducción de carga)", "Reserva Térmica Respaldo (Cardones)"],
        colors=["#2ca02c", "#7f7f7f"],
        alpha=0.82,
    )
    ax.axhline(45.0, color="#d62728", linestyle="--", linewidth=1.5, label="Requerimiento Zonal CEN (45 MW)")
    ax.set_xlabel("Horas continuas de simulación [h]", fontsize=10, fontweight="bold")
    ax.set_ylabel("Reserva Secundaria a Subir [MW]", fontsize=10, fontweight="bold")
    ax.set_ylim(0, 52.0)
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend(loc="upper right", fontsize=8.5, framealpha=0.9)
    plt.title("Aporte Horario de Reserva Secundaria (CSF+) y Cobertura del Requerimiento Zonal (168 h)", fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIGURES_DIR / "03_aporte_reserva_secundaria.png")
    plt.close(fig)

    print(f"--> Figuras exportadas exitosamente en: {FIGURES_DIR}")


if __name__ == "__main__":
    exportar_graficos(ventana_horas=168)