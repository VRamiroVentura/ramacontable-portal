"""Series numeradas ("sagas"): El argentino que… #12, Historias de plata #27, La Plata secreta #8.

Para que la gente siga la cuenta:
  - cada video lleva su número en la etiqueta de la serie;
  - la última escena anuncia el próximo capítulo de esa serie y el día en que sale, y pide que nos sigan;
  - el próximo video de la serie cuenta justo la historia que se anunció (data/proximos.json).
Config: "sagas": ["argentino_que", "historias", "laplata"].
"""
from . import util

PROXIMOS = "data/proximos.json"
_DIAS = {1: "lunes", 2: "martes", 3: "miércoles", 4: "jueves", 5: "viernes", 6: "sábado", 7: "domingo"}


def activa(cfg, clave):
    return clave in (cfg.get("sagas") or [])


def numero(historial, clave):
    """Capítulo que toca: los videos de la serie ya publicados + 1."""
    hechos = [h for h in historial if h.get("serie") == clave and not h.get("cancelado")
              and any(isinstance(r, dict) and r.get("ok") for r in (h.get("resultados") or {}).values())]
    return len(hechos) + 1


def proximo_dia(cfg, clave, desde=None, turno=None):
    """Cuándo vuelve a salir la serie según la grilla: "hoy a las 20", "mañana", "el jueves"... ("" si no está)."""
    desde = desde or util.ahora()
    planes = [cfg.get("plan_semanal") or {}, cfg.get("plan_semanal_2") or {}]
    horas = [cfg.get("horarios") or {}, cfg.get("horarios_2") or {}]
    hoy = str(desde.isoweekday())
    if turno in (1, 2):  # el otro turno de hoy, si sale más tarde y es de esta serie
        otro = 2 if turno == 1 else 1
        h_otro, h_este = horas[otro - 1].get(hoy, ""), horas[turno - 1].get(hoy, "")
        valor = str(planes[otro - 1].get(hoy, ""))
        if h_otro and h_este and h_otro > h_este and clave in valor.replace("mejor:", "").split("|"):
            return f"hoy a las {h_otro.lstrip('0')[:-3] if h_otro.endswith(':00') else h_otro.lstrip('0')}"
    for k in range(1, 8):
        dia = desde + util.timedelta(days=k)
        valores = [str(p.get(str(dia.isoweekday()), "")) for p in planes]
        if any(clave in v.replace("mejor:", "").split("|") for v in valores):
            return "mañana" if k == 1 else f"el {_DIAS[dia.isoweekday()]}"
    return ""


def pendiente(clave):
    return (util.leer_json(PROXIMOS, {}) or {}).get(clave)


def preparar(cfg, clave, serie, historial, turno=None):
    """Le suma al prompt de la serie el número, la historia prometida y el anuncio del próximo. Devuelve (serie, info)."""
    if not activa(cfg, clave):
        return serie, None
    info = {"numero": numero(historial, clave), "dia": proximo_dia(cfg, clave, turno=turno), "prometido": pendiente(clave)}
    s = dict(serie)
    extra = [f"\n\nSERIE NUMERADA: este es el capítulo #{info['numero']} de «{serie['nombre']}»."]
    if info["prometido"] and info["prometido"].get("tema"):
        extra.append("HOY TOCA LA HISTORIA QUE ANUNCIAMOS en el capítulo anterior: «" + info["prometido"]["tema"].strip() +
                     "». Contá exactamente esa historia (con datos reales y verificables); la gente la está esperando.")
    cuando = info["dia"] or "en el próximo capítulo"
    extra.append(
        "CIERRE OBLIGATORIO: la última escena anuncia el próximo capítulo de esta serie, que sale " + cuando + ". "
        "Elegí vos una historia real, distinta de la de hoy y de los títulos ya publicados, que dé muchas ganas de "
        "volver. Anunciala en una sola frase con intriga, sin contar el final (ej.: \"" + cuando.capitalize() +
        ", el argentino que rechazó 300 millones… y no se arrepiente\"), y terminá con \"Seguinos para no "
        "perdértelo\". El texto en pantalla de esa escena: el anuncio corto + \"SEGUINOS\".\n"
        "Además del JSON de siempre, devolvé el campo \"proximo\": {\"tema\": \"qué historia es, con el nombre del "
        "protagonista y el dato central, para que el próximo guionista la cuente\", \"anuncio\": \"la frase del "
        "anuncio\"}.")
    s["prompt"] = serie["prompt"] + "\n".join(extra)
    return s, info


def nombre(serie, info):
    """Nombre de la serie con el número para la etiqueta del video y las placas."""
    if not info:
        return serie
    return dict(serie, nombre=f'{serie["nombre"]} #{info["numero"]}')


def anotar(clave, contenido, info, fecha):
    """Guarda lo que se anunció para el próximo capítulo (o borra la promesa cumplida si no se anunció nada nuevo)."""
    if not info:
        return
    datos = util.leer_json(PROXIMOS, {}) or {}
    prox = contenido.get("proximo") if isinstance(contenido.get("proximo"), dict) else None
    if prox and str(prox.get("tema") or "").strip():
        datos[clave] = {"tema": str(prox["tema"]).strip()[:400], "anuncio": str(prox.get("anuncio") or "").strip()[:200],
                        "anunciado": fecha, "en_capitulo": info["numero"]}
        util.log("Próximo capítulo anunciado:", datos[clave]["anuncio"] or datos[clave]["tema"])
    elif info.get("prometido"):
        datos.pop(clave, None)
    util.guardar_json(PROXIMOS, datos)
