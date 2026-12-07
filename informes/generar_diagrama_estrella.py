# Genera informes/img/modelo_dimensional.svg
from pathlib import Path
W, H = 1200, 820
LH = 16
cajas = {
 "dim_fecha":   (545, 20, 235, "#3b6ea5", ["fecha_key  PK  AAAAMMDD", "fecha", "anio · trimestre · mes", "anio_mes · semana_iso", "dia_semana · nombre_dia", "es_fin_semana · es_feriado", "nombre_feriado", "es_semana_santa · temporada"]),
 "dim_hora":    (20, 20, 235, "#3b6ea5", ["hora_key  PK  0–23", "hora_texto", "franja · orden_franja"]),
 "dim_clima":   (20, 250, 235, "#3b6ea5", ["clima_key  PK  (0 = Sin dato)", "condicion  UK", "severidad · es_adverso"]),
 "dim_aeronave":(20, 470, 235, "#3b6ea5", ["aeronave_key  PK  (0 = N/D)", "matricula  UK", "modelo · categoria", "capacidad · anio_fabricacion"]),
 "dim_ruta":    (545, 610, 235, "#3b6ea5", ["ruta_key  PK  (0 = N/D)", "codigo_ruta  UK", "nombre_ruta  'SJO → LIR'", "origen_iata · ciudad · region", "destino_iata · ciudad · region", "distancia_km · tarifa_base_usd"]),
 "dim_canal":   (1005, 560, 180, "#3b6ea5", ["canal_key  PK  (0 = N/D)", "canal  UK", "nombre · tipo"]),
 "fact_vuelos": (325, 230, 290, "#c05621", ["vuelo_key  PK", "id_operacion  UK  (degenerada)", "codigo_vuelo  (degenerada)", "fecha_key · hora_key  FK", "ruta_key · aeronave_key  FK", "clima_origen_key  FK (rol)", "clima_destino_key  FK (rol)", "─ medidas aditivas ─", "cantidad_vuelos · vuelos_operados", "vuelos_cancelados · vuelos_puntuales", "vuelos_retrasados · pasajeros", "asientos_ofertados · retraso_minutos", "reservas_confirmadas", "pasajeros_no_show · ingresos_usd", "─ marcas de calidad ─", "retraso_atipico · clima_sin_dato", "lote_carga"]),
 "fact_reservas": (840, 250, 255, "#c05621", ["reserva_key  PK", "id_reserva  UK  (degenerada)", "id_operacion  (degenerada)", "estado", "fecha_vuelo_key  FK (rol)", "fecha_reserva_key  FK (rol)", "ruta_key · canal_key  FK", "─ medidas aditivas ─", "cantidad_reservas · pasajeros", "monto_usd · dias_anticipacion", "─ marca de calidad ─", "pasaporte_invalido", "lote_carga"]),
}
def alto(n): return 34 + n * LH + 10
out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Carlito, \'Liberation Sans\', sans-serif">',
       '<rect width="100%" height="100%" fill="#fafafa"/>',
       '<style>.a{font-size:12px;fill:#2d3748;font-family:"DejaVu Sans Mono",monospace}.sep{font-size:11px;fill:#a0aec0;font-family:"DejaVu Sans Mono",monospace}.h{font-size:15px;font-weight:700;fill:#fff}.l{stroke:#718096;stroke-width:1.4;fill:none}.r{font-size:11px;fill:#4a5568;font-style:italic}</style>']
def centro(n):
    x, y, w, _, at = cajas[n]; return x + w / 2, y + alto(len(at)) / 2
def borde(n, lado):
    x, y, w, _, at = cajas[n]; h = alto(len(at))
    return {"l": (x, y + h / 2), "r": (x + w, y + h / 2), "t": (x + w / 2, y), "b": (x + w / 2, y + h)}[lado]
rel = [  # (desde, lado, hasta, lado, etiqueta)
 ("fact_vuelos", "t", "dim_fecha", "l", "fecha_key"),
 ("fact_vuelos", "l", "dim_hora", "r", "hora_key"),
 ("fact_vuelos", "l", "dim_clima", "r", "2 roles"),
 ("fact_vuelos", "l", "dim_aeronave", "r", "aeronave_key"),
 ("fact_vuelos", "b", "dim_ruta", "l", "ruta_key"),
 ("fact_reservas", "t", "dim_fecha", "r", "vuelo / compra"),
 ("fact_reservas", "b", "dim_ruta", "r", "ruta_key"),
 ("fact_reservas", "r", "dim_canal", "t", "canal_key"),
]
for a, la, b, lb, et in rel:
    x1, y1 = borde(a, la); x2, y2 = borde(b, lb)
    if la in "lr" and lb in "lr":
        mx = (x1 + x2) / 2; d = f"M{x1},{y1} L{mx},{y1} L{mx},{y2} L{x2},{y2}"; tx, ty = x2 + 6, y2 - 5
    elif la in "tb":
        d = f"M{x1},{y1} L{x1},{y2} L{x2},{y2}"; tx, ty = x1 - 6 - 6.2 * len(et), (y1 + y2) / 2
    else:
        d = f"M{x1},{y1} L{x2},{y1} L{x2},{y2}"; tx, ty = x2 + 5, y2 - 10
    out.append(f'<path class="l" d="{d}"/><text class="r" x="{tx}" y="{ty}">{et}</text>')
for n, (x, y, w, col, at) in cajas.items():
    h = alto(len(at))
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#fff" stroke="{col}" stroke-width="1.5"/>')
    out.append(f'<path d="M{x},{y+6} a6,6 0 0 1 6,-6 h{w-12} a6,6 0 0 1 6,6 v20 h-{w} z" fill="{col}"/>')
    out.append(f'<text class="h" x="{x+10}" y="{y+19}">dw.{n}</text>')
    for i, t in enumerate(at):
        cls = "sep" if t.startswith("─") else "a"
        out.append(f'<text class="{cls}" x="{x+10}" y="{y+44+i*LH}">{t.replace("&","&amp;")}</text>')
out.append(f'<text x="20" y="{H-18}" style="font-size:12px;fill:#4a5568">Constelación de dos estrellas con dimensiones conformadas. Grano: fact_vuelos = una operación de vuelo; fact_reservas = una reserva. Claves sustitutas IDENTITY (dim_fecha: AAAAMMDD); miembro desconocido = 0.</text>')
out.append("</svg>")
open(Path(__file__).parent / "img" / "modelo_dimensional.svg", "w", encoding="utf-8").write("\n".join(out))
