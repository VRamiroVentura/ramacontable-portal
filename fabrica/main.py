"""Fábrica de notas de Ramacontable.

Cada vuelta: lee fuentes oficiales y portales → agrupa por tema → decide qué publicar →
redacta con Gemini → verifica que no haya datos inventados → publica (o deja para revisar) → avisa por mail.
En modo "ensayo" no guarda nada: muestra en el resumen de la ejecución lo que hubiera publicado."""
import glob
import json
import os
import re
import unicodedata
from datetime import timedelta

from . import fuentes, gemini, mail, util

FUENTES_EXTRA = [{"nombre": "ARBA", "tipo": "oficial", "url": "https://web.arba.gov.ar/noticias"}, {"nombre": "Gobierno nacional (argentina.gob.ar)", "tipo": "oficial", "url": "https://www.argentina.gob.ar/noticias", "filtro": ["cronograma", "calendario de pago", "fechas de cobro", "aguinaldo", "bono", "puam", "pnc", "haberes", "arca", "afip", "anses", "monotribut", "ganancias", "impuest", "iva", "salario", "jubil", "asignaci", "auh", "bcra", "banco central", "feriado", "decreto", "resolucion general", "aportes", "contribuciones", "trabajo", "empleo", "paritari", "convenio", "srt", "riesgos del trabajo", "aduana", "retencion", "percepcion"]}, {"nombre": "Tributum", "tipo": "portal", "url": "https://tributum.news/feed/"}, {"nombre": "Estudio Vilaplana", "tipo": "portal", "url": "https://www.estudiovilaplana.com.ar/feed/"}, {"nombre": "iProfesional Impuestos", "tipo": "apoyo", "url": "https://www.iprofesional.com/rss/impuestos.xml", "filtro": ["arca", "afip", "anses", "monotribut", "ganancias", "iva", "bienes personales", "ingresos brutos", "arba", "agip", "impuesto", "boletin oficial", "resolucion general", "decreto", "convenio", "paritaria", "escala", "salari", "sueldo", "aguinaldo", "indemniz", "aportes", "contribuciones", "seguridad social", "art ", "feriado", "vencimiento", "bcra", "comunicacion a", "reforma laboral"]}, {"nombre": "Calcular Sueldo", "tipo": "apoyo", "url": "https://calcularsueldo.com.ar/feed/", "filtro": ["arca", "afip", "anses", "monotribut", "ganancias", "iva", "bienes personales", "ingresos brutos", "arba", "agip", "impuesto", "boletin oficial", "resolucion general", "decreto", "convenio", "paritaria", "escala", "salari", "sueldo", "aguinaldo", "indemniz", "aportes", "contribuciones", "seguridad social", "art ", "feriado", "vencimiento", "bcra", "comunicacion a", "reforma laboral"]}, {"nombre": "Econoblog", "tipo": "apoyo", "url": "https://www.econoblog.com.ar/feed/", "filtro": ["arca", "afip", "anses", "monotribut", "ganancias", "iva", "bienes personales", "ingresos brutos", "arba", "agip", "impuesto", "boletin oficial", "resolucion general", "decreto", "convenio", "paritaria", "escala", "salari", "sueldo", "aguinaldo", "indemniz", "aportes", "contribuciones", "seguridad social", "art ", "feriado", "vencimiento", "bcra", "comunicacion a", "reforma laboral"]}]

# Diarios (pedido de Ramiro, 16/11/2026): tipo «diario». NUNCA arrancan una nota: las notas las disparan los blogs contables
# y las fuentes oficiales; los diarios solo sirven de segunda fuente (doble chequeo). Además, para el doble chequeo se busca en
# Google Noticias si lo publicó algún diario grande (Clarín, La Nación, Infobae, Ámbito, Cronista, etc.): fuentes.confirmar_en_diarios.
# Feeds chequeados el 16/11/2026 (EconoJournal, Cronista, Clarín y TN no dejan leer su RSS).
_FILTRO_DIARIOS = next(f["filtro"] for f in FUENTES_EXTRA if f["nombre"] == "iProfesional Impuestos")
FUENTES_EXTRA += [{"nombre": n, "tipo": "diario", "url": u, "filtro": _FILTRO_DIARIOS} for n, u in [
    ("Economis", "https://economis.com.ar/feed/"),
    ("Ámbito Economía", "https://www.ambito.com/rss/pages/economia.xml"),
    ("Infobae Economía", "https://www.infobae.com/arc/outboundfeeds/rss/category/economia/"),
    ("La Nación Economía", "https://www.lanacion.com.ar/arc/outboundfeeds/rss/category/economia/"),
]]

CONFIABLE = "Ignacio Online"  # lo que publica Ignacio se toma como correcto (pedido de Ramiro); se vigila si después lo edita o borra
# Blogs de confianza (pedido de Ramiro): con una sola nota de ellos alcanza para publicar; se vigila si la editan o la borran.
# Los de menor confianza (tipo "apoyo") siguen necesitando dos blogs o la fuente oficial. Se puede cambiar con "fuentes_confiables" en config.json.
CONFIABLES = ("Ignacio Online", "Contadores en Red", "Blog del Contador", "Tributum", "Estudio Vilaplana")



def cortar_oracion(texto, maximo):
    """Acorta sin dejar palabras por la mitad: hasta la última oración completa que entra (o la última palabra, con «…»)."""
    texto = (texto or "").strip()
    if len(texto) <= maximo:
        return texto
    corte = texto[:maximo]
    fin = max(corte.rfind(". "), corte.rfind(".\n"))
    if fin > maximo * 0.4:
        return corte[:fin + 1]
    return corte.rsplit(" ", 1)[0].rstrip(",;:") + "…"

def _prompt(nombre):
    return (util.RAIZ / "prompts" / nombre).read_text(encoding="utf-8")


def _slug(t):
    t = unicodedata.normalize("NFD", str(t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    if len(t) > 80:  # se corta en una palabra completa (antes quedaban direcciones como «...-diciembre-20»)
        t = t[:81].rsplit("-", 1)[0]
    return t or "nota"


def _slug_sin_anio_falso(slug, nota):
    """El redactor a veces inventa un año viejo en la dirección (ej.: «...-octubre-2024» en una nota de 2026).
    Si el año de la dirección no figura en el título ni en el «En corto», se saca (junto con el mes que lo acompaña)."""
    texto = f"{nota.get('titulo', '')} {nota.get('encorto', '')} {nota.get('seo_titulo', '')}"
    meses = "enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre"
    for anio in set(re.findall(r"(?<![0-9])(20[0-9]{2})(?![0-9])", slug)):
        if anio in texto or anio == str(util.ahora().year):
            continue
        actual = str(util.ahora().year)
        if actual in texto and actual not in slug:  # el título habla de este año: se corrige el año y se conserva el mes
            slug = re.sub(rf"(?<![0-9]){anio}(?![0-9])", actual, slug)
            continue
        slug = re.sub(rf"(-(?:{meses}))*-{anio}(?=-|$)", "", slug)
        slug = re.sub(rf"^{anio}-", "", slug)
    return slug.strip("-") or "nota"


def _tabla_ok(tabla):
    """Una escala sirve si tiene encabezado y al menos una fila con importes."""
    filas = [f for f in (tabla or [])[1:] if isinstance(f, list) and any(re.search(r"\d", str(x)) for x in f[1:])]
    return isinstance(tabla, list) and len(tabla) >= 2 and len(filas) >= 1


def _monto_tipico(tabla):
    """Mediana del primer importe de cada fila de una escala (0 si no hay)."""
    vals = []
    for f in (tabla or [])[1:]:
        for x in (f[1:] if isinstance(f, list) else []):
            m = re.search(r"\d[\d.]*(?:,\d+)?", str(x))
            if m:
                try:
                    vals.append(float(m.group(0).replace(".", "").replace(",", ".")))
                except ValueError:
                    pass
                break
    vals.sort()
    return vals[len(vals) // 2] if vals else 0


def _escala_imposible(esc, vieja):
    """Motivo si la escala nueva tiene importes imposibles (mensual < $100.000, o menos de la mitad que la anterior), si no None.
    Caso real: la escala de Gastronómicos de 2016 (básico $6.106) cargada como septiembre 2026."""
    t = esc.get("tabla") or [[]]
    txt = (" ".join(map(str, t[0] or [])) + " " + " ".join(str(f[0]) for f in t[1:] if isinstance(f, list) and f) + " " + str(esc.get("periodo") or "")).lower()
    tip, ref = _monto_tipico(t), (_monto_tipico(vieja.get("tabla")) if _tabla_ok((vieja or {}).get("tabla")) else 0)
    txt += " " + str(esc.get("aclaraciones") or "").lower() + " " + str(esc.get("vigencia") or "").lower()
    if ref and ref * 0.5 <= tip <= ref * 2:  # mismo orden que la escala anterior: no es un error de unidades
        return None  # (UOCRA 17/12: valor hora $ 6.831 rechazado como «sueldo mensual demasiado bajo»)
    if not re.search(r"hora|jornal|d[ií]a", txt) and 0 < tip < 100000:
        return f"básico típico de ${tip:,.0f}: demasiado bajo para un sueldo mensual"
    if ref and tip < ref * 0.5:
        return f"básico típico de ${tip:,.0f}, menos de la mitad que la escala anterior (${ref:,.0f})"
    return None


def _cct_distinto(c, texto):
    """True si el texto cita algún CCT y ninguno es el del convenio (p. ej. un acta de laboratorios 42/89 para Sanidad 122/75)."""
    propios = set(re.findall(r"\d{2,4}/\d{2}", str(c.get("cct") or "")))
    citados = set(re.findall(r"CCT\s*(?:N[°º.]?\s*)?(\d{2,4}/\d{2})", str(texto or ""), flags=re.I))
    return bool(propios and citados and not (propios & citados))


_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
_MES_CORTO = {m[:3]: i + 1 for i, m in enumerate(_MESES)}


def _fin_escala(esc):
    """Último (año, mes) que cubre una escala, por los encabezados de la tabla («Nov 2026», «nov y dic 2026») y el período. (0, 0) si no se sabe."""
    esc = esc if isinstance(esc, dict) else {}
    t = esc.get("tabla") or [[]]
    textos = [str(x) for x in (t[0] if t and isinstance(t[0], list) else [])] + [str(esc.get("periodo") or "")]
    fin = (0, 0)
    for txt in textos:
        n = unicodedata.normalize("NFD", txt.lower()).encode("ascii", "ignore").decode()
        n = re.sub(r"\d{1,2}/\d{1,2}/20\d\d", " ", n.replace("set", "sep"))  # fechas de firma («acuerdo 15/10/2026») no cuentan
        anios = [(x.start(), int(x.group(1))) for x in re.finditer(r"(?<!\d)(20\d\d)(?!\d)", n)]
        for x in re.finditer(r"\b(ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)", n):
            sig = [a for pos, a in anios if pos > x.start()]  # cada mes con el primer año que lo sigue («nov 2026 a ene 2027»)
            anio = sig[0] if sig else (anios[-1][1] if anios else None)
            if anio:
                fin = max(fin, (anio, _MES_CORTO[x.group(1)]))
    return fin


def _buscar_nueva(esc):
    """True si conviene buscar un acuerdo nuevo aunque el documento oficial no cambió: la escala ya venció o vence este mes
    (desde el día 10). Caso real: UOCRA firmó el 15/12/2026 y la fábrica seguía leyendo el PDF de septiembre."""
    hoy = util.ahora().date()
    fin = _fin_escala(esc)
    return fin != (0, 0) and (fin < (hoy.year, hoy.month) or (fin == (hoy.year, hoy.month) and hoy.day >= 10))


def _anio_periodo(txt):
    anios = [int(x) for x in re.findall(r"(?<!\d)(20\d\d)(?!\d)", str(txt or ""))]
    return max(anios) if anios else None


def _bloques_ok(cuerpo):
    salida = []
    for b in cuerpo if isinstance(cuerpo, list) else []:
        if isinstance(b, dict):
            if b.get("h"):
                salida.append({"h": str(b["h"])[:200]})
            elif b.get("p"):
                salida.append({"p": str(b["p"])[:3000]})
            elif isinstance(b.get("tabla"), list) and b["tabla"]:
                salida.append({"tabla": [[str(c)[:200] for c in fila][:8] for fila in b["tabla"][:40] if isinstance(fila, list)]})
    return salida


def _clasificar(control, dudas=()):
    """Separa los problemas del verificador en graves (pueden arruinar la nota) y menores."""
    altas, bajas = [], []
    for p in (control or {}).get("problemas") or []:
        if isinstance(p, dict):
            (bajas if str(p.get("gravedad", "")).lower() == "baja" else altas).append(
                {"dato": str(p.get("dato") or "")[:220], "fuente": str(p.get("fuente") or "")[:220], "revisar": str(p.get("revisar") or "")[:220]})
        elif str(p).strip():  # formato viejo (texto suelto): se trata como grave para no dejar pasar nada
            altas.append({"dato": str(p)[:300], "fuente": "", "revisar": ""})
    for d in dudas or []:
        altas.append({"dato": f"Duda del redactor: {str(d)[:250]}", "fuente": "", "revisar": ""})
    if (control or {}).get("agrega_ejemplos"):
        bajas.append({"dato": "Agrega un ejemplo práctico que no está en las fuentes", "fuente": "", "revisar": ""})
    return altas, bajas


def _motivo(altas):
    """Texto claro para el administrador: cuántos datos chequear y qué mirar en cada uno."""
    if not altas:
        return None
    lineas = [f"🔴 {len(altas)} {'dato' if len(altas) == 1 else 'datos'} para chequear antes de publicar"]
    for i, a in enumerate(altas, 1):
        txt = f"{i}) {a['revisar'] or a['dato']}"
        if a["revisar"] and a["dato"]:
            txt += f" — La nota dice: {a['dato']}"
        if a["fuente"]:
            txt += f" — Las fuentes: {a['fuente']}"
        lineas.append(txt)
    return "\n".join(lineas)[:1500]


class Fabrica:
    def __init__(self, db=None):
        self.cfg = util.config()
        self.activo = self.cfg.get("modo") == "activo"
        # vuelta rápida (cada 30 min): solo fuentes oficiales y el sumario del Boletín de Tributum; nada de guías ni escalas
        self.rapido = os.environ.get("RC_RAPIDO") == "1"
        self.db = db
        self.confiables = set(self.cfg.get("fuentes_confiables") or CONFIABLES)
        self.publicadas, self.revision, self.descartes, self.esperando = [], [], [], []
        self.convenios_act, self.convenios_rev = [], []
        self.guias = []
        self.guias_info = ""
        self.vencimientos_info, self.vencimientos_cambio = [], False
        self.observaciones, self.alertas, self.datos_obs = [], [], []
        self.convenios = self.cargar_convenios()
        self._ult_escala = None

    # ---------- memoria ----------
    def notas_recientes(self):
        if not self.db:
            return []
        desde = (util.ahora() - timedelta(days=30)).date().isoformat()
        return [n for n in self.db.select("notas", {"select": "slug,titulo,tema,fecha,estado", "fecha": f"gte.{desde}",
                                                    "order": "fecha.desc", "limit": "200"}) if not str(n["slug"]).startswith("ajuste-")]

    def fuentes_conocidas(self):
        if not self.db:
            return set()
        try:
            return {f["fuente"] for f in self.db.select("radar", {"select": "fuente", "limit": "5000"})}
        except gemini.SinTiempo:
            raise
        except Exception:  # noqa
            return set()

    def radar_previo(self):
        if not self.db:
            return {}
        desde = (util.ahora() - timedelta(days=self.cfg.get("dias_espera_segunda_fuente", 5))).isoformat()
        filas = self.db.select("radar", {"select": "*", "visto": f"gte.{desde}", "limit": "1000"})
        return {f["url"]: f for f in filas}

    def cargar_convenios(self):
        base = {}
        for ruta in glob.glob(str(util.RAIZ / "convenios" / "*.json")):
            c = json.load(open(ruta, encoding="utf-8"))
            base[c["slug"]] = c
        if self.db:
            try:
                for c in self.db.select("convenios", {"select": "*"}):
                    base[c["slug"]] = c
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.log("No pude leer convenios:", util.ocultar(str(e)))
        return base

    def sembrar(self):
        """Sube a Supabase las notas iniciales del repo (carpeta notas/) para poder editarlas desde la web."""
        filas = []
        for ruta in glob.glob(str(util.RAIZ / "notas" / "*.json")):
            n = json.load(open(ruta, encoding="utf-8"))
            filas.append({"slug": n["slug"], "fecha": n["fecha"], "seccion": n["seccion"], "antetitulo": n["antetitulo"],
                          "titulo": n["titulo"], "dato": n.get("dato"), "encorto": n["encorto"], "cuerpo": n["cuerpo"],
                          "fuente": n.get("fuente", ""), "fuentes": [], "verificada": bool(n.get("verificada")),
                          "estado": "publicada", "tema": n["titulo"]})
        if filas and self.db and self.activo:
            self.db.insertar_si_no_existe("notas", filas, "slug")
        if self.db and self.activo:
            convs = []
            for ruta in glob.glob(str(util.RAIZ / "convenios" / "*.json")):
                c = json.load(open(ruta, encoding="utf-8"))
                convs.append({k: c[k] for k in ("slug", "nombre", "cct", "partes", "descripcion")})
            if convs:
                try:
                    self.db.insertar_si_no_existe("convenios", convs, "slug")
                except gemini.SinTiempo:
                    raise
                except Exception as e:  # noqa
                    util.avisar("No pude guardar los convenios (¿falta correr esquema.sql en Supabase?)", str(e))

    # ---------- pasos ----------
    def leer_fuentes(self):
        items = []
        lista = list(self.cfg.get("fuentes", []))
        ya = {f.get("nombre") for f in lista}
        lista += [f for f in FUENTES_EXTRA if f["nombre"] not in ya]  # se suman solas, sin tocar config.json
        for ruta in sorted((util.RAIZ / "jurisdicciones").glob("*.json")):  # fuentes de provincias y municipios
            try:
                lista += [f for f in json.loads(ruta.read_text(encoding="utf-8")).get("fuentes") or [] if f.get("nombre") not in ya]
            except Exception as e:  # noqa
                util.avisar(f"No pude leer {ruta.name}", str(e))
        lista = [f for f in lista if "boletinoficial.gob.ar" not in f.get("url", "") or self.cfg.get("leer_boletin")]
        if self.rapido:
            lista = [f for f in lista if f.get("tipo") == "oficial" or f.get("nombre") == "Tributum"]  # no responde a GitHub; Tributum trae el sumario
        for f in lista:
            try:
                nuevos = fuentes.leer(f)
                util.log(f"{f['nombre']}: {len(nuevos)} novedades")
                items += nuevos
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar(f"No pude leer {f['nombre']}", str(e))
        return items

    def agrupar(self, items, recientes):
        lista = [{"id": i, "fuente": it["fuente"], "tipo": it["tipo"], "titulo": it["titulo"],
                  "resumen": (it.get("texto") or "")[:500]} for i, it in enumerate(items)]
        pedido = ("NOVEDADES:\n" + json.dumps(lista, ensure_ascii=False) +
                  "\n\nCONVENIOS:\n" + json.dumps([{"slug": c["slug"], "nombre": c["nombre"], "cct": c["cct"]} for c in self.convenios.values()], ensure_ascii=False) +
                  "\n\nNOTAS YA PUBLICADAS POR RAMACONTABLE (últimos 30 días):\n" +
                  json.dumps([{k: n.get(k) for k in ("slug", "titulo", "tema", "fecha")} for n in recientes if n.get("estado") != "borrada"],
                             ensure_ascii=False))
        return gemini.gemini(_prompt("agrupar.md"), pedido, temperatura=0.2, liviano=True).get("grupos", [])

    def redactar(self, grupo, items, recientes):
        textos = []
        for it in items:
            if len(it.get("texto") or "") < 1500:
                completo, _ = fuentes.detalle(it["url"])
                if len(completo) > len(it.get("texto") or ""):
                    it["texto"] = completo
            textos.append(f"--- FUENTE: {it['fuente']} ({'oficial' if it['tipo'] == 'oficial' else 'portal'})\n"
                          f"Título: {it['titulo']}\nTexto: {(it.get('texto') or '')[:6000]}")
        anterior = ""
        if grupo.get("actualiza"):
            prev = next((n for n in recientes if n["slug"] == grupo["actualiza"]), None)
            if prev:
                anterior = f"\n\nESTA NOTA ACTUALIZA la nota anterior «{prev['titulo']}» (slug {prev['slug']})."
        pedido = f"TEMA: {grupo.get('tema')}\nSECCIÓN: {grupo.get('seccion')}{anterior}\n\nFUENTES:\n" + "\n\n".join(textos)
        nota = gemini.gemini(_prompt("redactar.md"), pedido, temperatura=0.4)
        control = gemini.gemini(_prompt("verificar.md"),
                                "NOTA:\n" + json.dumps(nota, ensure_ascii=False) + "\n\nFUENTES:\n" + "\n\n".join(textos),
                                temperatura=0.1)
        self._textos = textos
        return nota, control

    def actualizar_convenio(self, grupo, nota_slug, textos=None, adjunto=None, doc=None):
        c = self.convenios.get(grupo.get("convenio"))
        if not c:
            return
        textos = textos if textos is not None else self._textos
        actual = {k: c.get(k) for k in ("nombre", "cct", "escala", "novedades", "calculo", "nr", "recibo", "preguntas", "fuente")}
        pedido = "PÁGINA ACTUAL DEL CONVENIO:\n" + json.dumps(actual, ensure_ascii=False) + "\n\nFUENTES DEL NUEVO ACUERDO:\n" + "\n\n".join(textos)
        control_txt = "\n\nFUENTES:\n" + "\n\n".join(textos)
        if adjunto:  # PDF oficial: va como archivo para que Gemini lea la tabla tal cual
            pedido = [{"text": pedido + "\n(La fuente principal es el PDF oficial adjunto.)"}, adjunto]
        nuevo = gemini.gemini(_prompt("convenio.md"), pedido, temperatura=0.3)
        verif = "NOTA:\n" + json.dumps(nuevo, ensure_ascii=False) + control_txt
        control = gemini.gemini(_prompt("verificar.md"), [{"text": verif + "\n(Las fuentes incluyen el PDF oficial adjunto.)"}, adjunto] if adjunto else verif, temperatura=0.1)
        esc = nuevo.get("escala") if isinstance(nuevo.get("escala"), dict) else None
        if esc:
            tabla = esc.get("tabla") if isinstance(esc.get("tabla"), list) else []
            esc = {"periodo": str(esc.get("periodo") or "")[:80], "vigencia": str(esc.get("vigencia") or "")[:120],
                   "tabla": [[str(x)[:80] for x in f][:10] for f in tabla[:80] if isinstance(f, list)], "aclaraciones": str(esc.get("aclaraciones") or "")[:800],
                   "doc": doc}
        vieja = c.get("escala") or {}
        if esc and not _tabla_ok(esc.get("tabla")):
            util.avisar(f"Escala {c['nombre']}: el documento no trajo la tabla", f"{doc or ''} — se mantiene la escala anterior")
            esc = None
            self._ult_escala = "sin_tabla"
        elif esc:
            nuevo_a, viejo_a, hoy_ = _anio_periodo(esc.get("periodo")), _anio_periodo(vieja.get("periodo")), util.ahora().date()
            minimo = hoy_.year - (1 if hoy_.month <= 3 else 0)
            anio_doc = re.search(r"/uploads/(20\d{2})/", str(doc or ""))  # PDF subido en 2016 a WordPress: es viejo aunque diga otra cosa
            imposible = _escala_imposible(esc, vieja)
            if imposible:
                util.avisar(f"Escala {c['nombre']}: importes imposibles", f"{imposible}. {doc or ''} — no se usa; se mantiene la escala anterior")
                esc = None
                self._ult_escala = "vieja"
            elif (anio_doc and int(anio_doc.group(1)) < minimo) or (nuevo_a and nuevo_a < minimo) or (nuevo_a and viejo_a and _tabla_ok(vieja.get("tabla")) and nuevo_a < viejo_a):
                util.avisar(f"Escala {c['nombre']}: el documento es viejo ({esc.get('periodo')})", f"{doc or ''} — no se usa; se mantiene la escala anterior")
                esc = None
                self._ult_escala = "vieja"
            else:
                self._ult_escala = "ok"
        if not esc and not _tabla_ok(vieja.get("tabla")) and not _bloques_ok(nuevo.get("novedades")) and doc:
            return  # nada útil para guardar: que la próxima vuelta pruebe otra fuente
        if not esc and _tabla_ok(vieja.get("tabla")):
            return  # sin tabla nueva no se tocan los textos: si no, «Qué cambió» describe un acuerdo que la escala no muestra
        datos = {"escala": esc or c.get("escala"), "novedades": _bloques_ok(nuevo.get("novedades")), "calculo": _bloques_ok(nuevo.get("calculo")) or c.get("calculo") or [],
                 "nr": _bloques_ok(nuevo.get("nr")) or c.get("nr") or [], "recibo": _bloques_ok(nuevo.get("recibo")) or c.get("recibo") or [],
                 "preguntas": [{"p": str(q.get("p"))[:200], "r": str(q.get("r"))[:500]} for q in (nuevo.get("preguntas") or []) if isinstance(q, dict) and q.get("p") and q.get("r")][:6],
                 "fuente": str(nuevo.get("fuente") or c.get("fuente") or "")[:300]}
        hist = list(c.get("historial") or [])
        per = str(nuevo.get("periodo_historial") or (esc or {}).get("periodo") or grupo.get("tema"))[:80]
        if not any(h.get("periodo") == per for h in hist):
            ap = nuevo.get("aumento_pct")
            hist.append({"periodo": per, "fecha": util.ahora().date().isoformat(), "nota": nota_slug,
                         "aumento_pct": float(ap) if isinstance(ap, (int, float)) and 0 < ap < 100 else None})
        altas, bajas = _clasificar(control, nuevo.get("dudas"))
        if esc and _cct_distinto(c, datos["fuente"]):  # fuente de otro convenio: no se aplica sola, queda como propuesta para revisar
            altas = list(altas) + [{"dato": f"la fuente cita otro CCT que el {c.get('cct')}: «{datos['fuente'][:120]}»", "fuente": "", "revisar": ""}]
        ok = not altas
        if ok and bajas:
            self.observaciones.append((f"Escala {c['nombre']}", "; ".join(b["dato"] for b in bajas)[:400]))
        motivo = _motivo(altas) or ""
        registro = {"slug": c["slug"], "nombre": c["nombre"], "periodo": per, "motivo": motivo, "datos": datos}
        (self.convenios_act if ok else self.convenios_rev).append(registro)
        if self.activo and self.db:
            if ok:
                self.db.update("convenios", {"slug": f"eq.{c['slug']}"}, dict(datos, historial=hist, propuesta=None, motivo_propuesta=None))
            else:
                self.db.update("convenios", {"slug": f"eq.{c['slug']}"}, {"propuesta": dict(datos, historial=hist), "motivo_propuesta": motivo})

    def _escala_de_portales(self, slug, nota_slug=None):
        c = self.convenios.get(slug)
        ruta = util.RAIZ / "convenios" / f"{slug}.json"
        if not c or not ruta.exists():
            return
        loc = json.load(open(ruta, encoding="utf-8"))
        notas = self._notas_escala(loc, c) if loc.get("buscar_portal") else []
        doc = (c.get("escala") or {}).get("doc")
        if notas and notas[0]["url"] != doc:
            util.log(f"{c['nombre']}: la noticia no trajo la tabla; pruebo con {notas[0]['url']}")
            textos = ["\n\n".join(f"--- FUENTE: {n['fuente']} (portal)\nTítulo: {n['titulo']}\n{n['texto']}" for n in notas[:3])]
            self.actualizar_convenio({"convenio": slug, "tema": c["nombre"]}, nota_slug, textos, None, notas[0]["url"])

    @staticmethod
    def _notas_escala(loc, c):
        """Notas de escala de los blogs (Ignacio Online, Contadores en Red) probando varias búsquedas, de la más precisa a la más amplia."""
        sig = re.sub(r"[^a-z0-9 ]", " ", _slug(c.get("nombre", "")).replace("-", " ")).split()
        consultas = [loc.get("buscar_portal") or ""] + [f"escala {c['slug'].replace('-', ' ')}", f"escala salarial {' '.join(sig[:3])}",
                                                         f"paritarias {c['slug'].replace('-', ' ')}"]
        vistas = set()
        for q in consultas:
            q = " ".join(q.split())
            if not q or q in vistas:
                continue
            vistas.add(q)
            claves = {w for w in [c["slug"].split("-")[0]] + sig if len(w) > 3}
            notas = [n for n in fuentes.buscar_portales(q, 3, recientes=True)
                     if ("escala" in _slug(n["titulo"]) or "paritaria" in _slug(n["titulo"])
                         or (any(k in _slug(n["titulo"]) for k in ("aumento", "acuerdo", "salari", "incremento")) and any(k in _slug(n["titulo"]) for k in claves)))]
            if notas:
                return notas
        return []

    def revisar_escalas_oficiales(self):
        """Lee la página o el PDF oficial de cada sindicato y actualiza la escala si hay un documento nuevo."""
        locales = {}
        for ruta in glob.glob(str(util.RAIZ / "convenios" / "*.json")):
            c = json.load(open(ruta, encoding="utf-8"))
            if c.get("oficial") or c.get("buscar_portal"):
                locales[c["slug"]] = c
        import random
        # primero las que no tienen tabla (en orden al azar, para que no se trabe siempre en las mismas), después la más vieja
        orden = sorted((s for s in locales if s in self.convenios),
                       key=lambda s: (_tabla_ok((self.convenios[s].get("escala") or {}).get("tabla")), not _buscar_nueva(self.convenios[s].get("escala")),
                                      "" if not _tabla_ok((self.convenios[s].get("escala") or {}).get("tabla")) else str(self.convenios[s].get("actualizado") or ""),
                                      random.random()))
        hechos = 0
        for slug in orden:
            if hechos >= int(self.cfg.get("escalas_por_vuelta", 3)):
                break
            c, loc = self.convenios[slug], locales[slug]
            url = tipo = contenido = None
            if loc.get("oficial"):
                try:
                    url, tipo, contenido = fuentes.documento_oficial(loc["oficial"], loc.get("buscar_doc") or ())
                except gemini.SinTiempo:
                    raise
                except Exception as e:  # noqa
                    util.avisar(f"No pude leer la escala oficial de {c['nombre']}", str(e))
            if not url and loc.get("buscar_portal"):
                # sin fuente oficial (o no se pudo leer): las notas de escalas de Ignacio Online y Contadores en Red
                notas = self._notas_escala(loc, c)
                if notas:
                    url, tipo = notas[0]["url"], "portal"
                    contenido = "\n\n".join(f"--- FUENTE: {n['fuente']} (portal)\nTítulo: {n['titulo']}\n{n['texto']}" for n in notas[:3])
            if not url:
                if util.ahora().hour == 9:  # una vez por día alcanza (antes salía en cada vuelta)
                    util.avisar(f"Escala de {c['nombre']}", "no encontré documento oficial ni notas de escala en los portales")
                continue
            ya = {(c.get("escala") or {}).get("doc") if _tabla_ok((c.get("escala") or {}).get("tabla")) else None,
                  ((c.get("propuesta") or {}).get("escala") or {}).get("doc")} - {None}
            if url in ya and tipo != "portal" and loc.get("buscar_portal") and _buscar_nueva(c.get("escala")):
                notas = self._notas_escala(loc, c)  # el sindicato todavía no subió el acta nueva: los portales suelen tenerla el mismo día
                if notas and notas[0]["url"] not in ya:
                    util.log(f"{c['nombre']}: el documento oficial no cambió y la escala vence; pruebo con {notas[0]['url']}")
                    url, tipo = notas[0]["url"], "portal"
                    contenido = "\n\n".join(f"--- FUENTE: {n['fuente']} (portal)\nTítulo: {n['titulo']}\n{n['texto']}" for n in notas[:3])
            if url in ya:
                util.log(f"{c['nombre']}: sin escala nueva ({url})")
                continue
            hechos += 1
            util.log(f"{c['nombre']}: documento nuevo {url}")
            if tipo == "pdf":
                import base64
                adjunto = {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(contenido).decode()}}
                textos = [f"--- FUENTE OFICIAL (PDF del sindicato): {url}"]
            elif tipo == "portal":
                adjunto, textos = None, [contenido]
            else:
                adjunto, textos = None, [f"--- FUENTE OFICIAL (página del sindicato): {url}\n{contenido}"]
            try:
                self._ult_escala = None
                self.actualizar_convenio({"convenio": slug, "tema": c["nombre"]}, None, textos, adjunto, url)
                if self._ult_escala in ("sin_tabla", "vieja") and tipo != "portal" and loc.get("buscar_portal"):
                    # el documento oficial no sirvió: se prueba con las notas de escala de los blogs de confianza
                    notas = self._notas_escala(loc, c)
                    if notas:
                        util.log(f"{c['nombre']}: pruebo con las notas de escala de los portales")
                        textos = ["\n\n".join(f"--- FUENTE: {n['fuente']} (portal)\nTítulo: {n['titulo']}\n{n['texto']}" for n in notas[:3])]
                        self.actualizar_convenio({"convenio": slug, "tema": c["nombre"]}, None, textos, None, notas[0]["url"])
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar(f"No pude actualizar la escala de {c['nombre']}", str(e))

    # ---------- vencimientos y feriados ----------
    MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

    def actualizar_vencimientos(self):
        """Una vez por día: arma los vencimientos y feriados del mes actual y del siguiente con lo que publicaron
        los portales. Solo se publica lo que confirman al menos `minimo_fuentes` fuentes distintas y no es estimado."""
        if not self.db:
            return
        try:
            cfg = json.loads((util.RAIZ / "vencimientos" / "fuentes.json").read_text(encoding="utf-8"))
            previos = {r["mes"]: r for r in self.db.select("vencimientos", {"select": "mes,actualizado"})}
        except gemini.SinTiempo:
            raise
        except Exception as e:  # noqa
            util.avisar("No pude leer la agenda de vencimientos (¿falta correr esquema.sql?)", str(e))
            return
        hoy = util.ahora().date()
        minimo = int(cfg.get("minimo_fuentes", 2))
        for k in (0, 1):
            anio, mes = hoy.year + (hoy.month - 1 + k) // 12, (hoy.month - 1 + k) % 12 + 1
            clave = f"{anio}-{mes:02d}"
            if str((previos.get(clave) or {}).get("actualizado") or "")[:10] == hoy.isoformat():
                continue
            nombre_mes = self.MESES[mes - 1]
            textos, vistos = [], set()
            for plantilla in cfg.get("paginas", []):
                url = plantilla.format(mes=nombre_mes, anio=anio, mm=f"{mes:02d}")
                texto, _ = fuentes.detalle(url, largo=15000)
                if len(texto) > 300:
                    nombre = url.split("/")[2].replace("www.", "")
                    textos.append(f"--- FUENTE: {nombre}\n{texto}")
                    vistos.add(nombre)
            for consulta in cfg.get("buscar", []):
                for it in fuentes.buscar_portales(consulta.format(mes=nombre_mes, anio=anio), 2, cfg.get("wordpress")):
                    if nombre_mes in _slug(it["titulo"]) or nombre_mes in _slug(it["texto"][:600]):
                        textos.append(f"--- FUENTE: {it['fuente']}\nTítulo: {it['titulo']}\n{it['texto'][:6000]}")
                        vistos.add(it["fuente"])
            oficiales = tuple(cfg.get("oficiales") or ())  # organismos (ej.: Comisión Arbitral): su fecha alcanza sola
            if len(vistos) < minimo and CONFIABLE not in vistos and "lanacion.com.ar" not in vistos and not vistos & set(oficiales):
                util.avisar(f"Vencimientos de {nombre_mes}", f"solo encontré {len(vistos)} fuente(s); queda la agenda anterior")
                continue
            try:
                r = gemini.gemini(_prompt("vencimientos.md"), f"MES: {nombre_mes} {anio}\n\nFUENTES:\n" + "\n\n".join(textos), temperatura=0.1, liviano=True)
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar(f"No pude armar los vencimientos de {nombre_mes}", str(e))
                continue
            def confirmados(lista, campos, confiables=(CONFIABLE,)):
                salida = []
                for x in lista if isinstance(lista, list) else []:
                    if not isinstance(x, dict) or not re.match(r"^\d{4}-\d{2}-\d{2}$", str(x.get("fecha", ""))):
                        continue
                    n = len({str(f) for f in (x.get("fuentes") or [])})
                    de_ignacio = any(c in [str(f) for f in (x.get("fuentes") or [])] for c in confiables)
                    if (n >= minimo or de_ignacio) and not x.get("estimado") and str(x["fecha"]).startswith(clave):
                        salida.append({c: str(x.get(c) or "")[:160] for c in campos} | {"fuentes": n})
                return sorted(salida, key=lambda x: x["fecha"])
            venc = confirmados(r.get("vencimientos"), ("fecha", "concepto", "detalle"), (CONFIABLE,) + oficiales)
            # feriados: La Nación alcanza sola (pedido de Ramiro); los vencimientos siguen pidiendo 2 fuentes o Ignacio
            fer = confirmados(r.get("feriados"), ("fecha", "nombre", "tipo", "norma"), (CONFIABLE, "lanacion.com.ar"))
            util.log(f"Vencimientos {clave}: {len(venc)} confirmados, {len(fer)} feriados ({len(vistos)} fuentes)")
            self.vencimientos_info.append(f"{nombre_mes} {anio}: {len(venc)} vencimientos y {len(fer)} feriados confirmados por {minimo}+ fuentes ({', '.join(sorted(vistos))})")
            if self.activo and venc:
                self.db.upsert("vencimientos", [{"mes": clave, "items": venc, "feriados": fer, "fuentes": sorted(vistos),
                                                 "actualizado": util.ahora().isoformat()}], "mes")
                self.vencimientos_cambio = True

    def armar_fila(self, grupo, items, nota, control, usados):
        base = _slug_sin_anio_falso(_slug(nota.get("slug") or nota.get("titulo")), nota)
        slug, k = base, 2
        repetida = base in usados
        while slug in usados:
            slug, k = f"{base}-{k}", k + 1
        usados.add(slug)
        # Solo frena la nota lo grave (montos, fechas, normas, alcance...). Lo menor se publica y queda anotado.
        # Vale también para lo que viene de Ignacio: si el problema grave lo agregó la redacción, hay que mirarlo.
        altas, bajas = _clasificar(control, nota.get("dudas"))
        ok = not altas
        if ok and bajas:
            self.observaciones.append((nota.get("titulo", ""), "; ".join(b["dato"] for b in bajas)[:400]))
        oficial = any(it["tipo"] == "oficial" for it in items)
        if repetida:  # 23/12: las «-2» le restan calidad al sitio ante Google; la repetida no se publica (queda borrada, para mirar)
            altas = [{"dato": f"Ya hay una nota con este tema («{base}»): no se publica una repetida", "fuente": "", "revisar": ""}]
            self.descartes.append((grupo.get("tema"), f"repetida de {base}: no se publica"))
            ok = False
        return {
            "slug": slug, "fecha": util.ahora().date().isoformat(), "seccion": grupo.get("seccion") if grupo.get("seccion") in ("sueldos", "impuestos", "profesion") else "profesion",
            "antetitulo": str(nota.get("antetitulo", ""))[:120], "titulo": str(nota.get("titulo", ""))[:160],
            "dato": (str(nota["dato"])[:40] if nota.get("dato") else None), "encorto": cortar_oracion(str(nota.get("encorto", "")), 700),
            "clave": (str(nota["clave"])[:80] if nota.get("clave") else None),
            "cuerpo": _bloques_ok(nota.get("cuerpo")), "fuente": str(nota.get("fuente", ""))[:300],
            "fuentes": [{"nombre": it["fuente"], "url": it["url"], "titulo": it["titulo"]} for it in items],
            "verificada": oficial and ok and not repetida, "estado": "borrada" if repetida else ("publicada" if ok else "revision"), "tema": grupo.get("tema"),
            "actualiza": grupo.get("actualiza"),
            "convenio": grupo.get("convenio") if grupo.get("convenio") in self.convenios else None,
            "seo_titulo": str(nota.get("seo_titulo") or "")[:70] or None,
            "descripcion_seo": str(nota.get("descripcion_seo") or "")[:170] or None,
            "preguntas": [{"p": str(q.get("p", ""))[:200], "r": str(q.get("r", ""))[:500]} for q in (nota.get("preguntas") or [])
                          if isinstance(q, dict) and q.get("p") and q.get("r")][:5], "motivo_revision": _motivo(altas) if not ok else None,
        }

    def correr(self):
        util.log("Modo:", "ACTIVO (publica)" if self.activo else "ENSAYO (no publica nada)")
        if self.activo:
            self.sembrar()
            self.autopublicar_revision()
            if self.rapido and self.db:
                try:
                    self.aplicar_ajustes()  # los ajustes de guías fáciles también se aplican a la hora
                except Exception as e:  # noqa
                    util.avisar("No pude aplicar los ajustes de guías", str(e))
        recientes = self.notas_recientes()
        previos = self.radar_previo()
        nuevos = [it for it in self.leer_fuentes() if it["url"] not in previos]
        # las páginas sin fecha (ARBA, portadas HTML) muestran notas viejas: se descartan las que ya pasaron por el radar alguna vez
        sin_fecha = [it["url"] for it in nuevos if not it.get("fecha")]
        if sin_fecha and self.db:
            vistas = set()
            for i in range(0, len(sin_fecha), 40):
                lote = ",".join('"' + u.replace('"', '') + '"' for u in sin_fecha[i:i + 40])
                try:
                    vistas |= {f["url"] for f in self.db.select("radar", {"select": "url", "url": f"in.({lote})"})}
                except gemini.SinTiempo:
                    raise
                except Exception:  # noqa
                    pass
            if vistas:
                util.log(f"{len(vistas)} notas sin fecha ya vistas antes: no se vuelven a procesar")
                nuevos = [it for it in nuevos if it["url"] not in vistas]
        conocidas = {f["fuente"] for f in previos.values()} | self.fuentes_conocidas()
        base = [it for it in nuevos if it["fuente"] not in conocidas and not it.get("fecha")]
        if base:
            util.log(f"{len(base)} notas viejas sin fecha de fuentes nuevas: quedan como vistas, no se publican")
            if self.activo and self.db:
                self.db.upsert("radar", [{"url": it["url"], "fuente": it["fuente"], "tipo": it["tipo"], "titulo": it["titulo"][:300],
                                          "usado": True, "tema": "ya existente al empezar"} for it in base], "url")
            nuevos = [it for it in nuevos if it not in base]
        # novedades vistas en vueltas anteriores que siguen esperando una segunda fuente
        esperando = [{"titulo": f["titulo"], "url": f["url"], "fecha": f.get("fecha"), "texto": f.get("texto") or "",
                      "fuente": f["fuente"], "tipo": f["tipo"]} for f in previos.values() if not f.get("usado")]
        if self.rapido:
            esperando = [f for f in esperando if f.get("tipo") == "oficial"]
        # los diarios solo confirman: se guardan 2 días y como mucho 40 (para no inflar el pedido a Gemini)
        lim_d = (util.ahora() - timedelta(days=2)).isoformat()
        esperando = [f for f in esperando if f.get("tipo") != "diario" or str(previos.get(f["url"], {}).get("visto") or "") >= lim_d]
        items = nuevos + esperando
        dia_ = [it for it in items if it.get("tipo") == "diario"]
        if len(dia_) > 40:
            fuera = {id(x) for x in dia_[40:]}
            items = [it for it in items if id(it) not in fuera]
        util.log(f"{len(nuevos)} novedades nuevas y {len(esperando)} esperando segunda fuente")
        if self.activo and self.db and nuevos:
            self.db.upsert("radar", [{"url": it["url"], "fuente": it["fuente"], "tipo": it["tipo"], "titulo": it["titulo"][:300],
                                      "texto": (it.get("texto") or "")[:4000], "fecha": it.get("fecha")} for it in nuevos], "url")
        if not items:
            self.tareas_finales()
            return
        try:
            grupos = self.agrupar(items, recientes)
        except gemini.SinTiempo:
            raise
        except Exception as e:  # noqa  (las novedades quedan en el radar y se procesan en la próxima vuelta)
            util.avisar("No pude agrupar las novedades (quedan para la próxima vuelta)", str(e))
            grupos = []
        # Calidad y llegar antes: primero lo que adelanta algo que se va a buscar (prioridad 1), y lo de bajo interés (3) no se publica
        def _prio(g):
            try:
                return int(g.get("prioridad") or 2)
            except (TypeError, ValueError):
                return 2
        grupos = sorted(grupos, key=lambda g: (0 if g.get("escala") else _prio(g)))
        usados_slug = {n["slug"] for n in recientes}
        hechas = 0
        for g in grupos:
            if _prio(g) >= 3 and not g.get("escala") and not g.get("actualiza"):
                self.descartes.append((g.get("tema"), "bajo interés (prioridad 3): no se publica para cuidar la calidad y el cupo de Gemini"))
                self.marcar([items[i]["url"] for i in g.get("items", []) if isinstance(i, int) and 0 <= i < len(items)], g.get("tema"), None)
                continue
            miembros = [items[i] for i in g.get("items", []) if isinstance(i, int) and 0 <= i < len(items)]
            if not miembros:
                continue
            urls = [m["url"] for m in miembros]
            if not g.get("profesion") or g.get("repetido"):
                self.descartes.append((g.get("tema"), "no es de la profesión" if not g.get("profesion") else "ya publicado"))
                self.marcar(urls, g.get("tema"), None)
                continue
            oficial = any(m["tipo"] == "oficial" for m in miembros)
            portales = {m["fuente"] for m in miembros if m["tipo"] not in ("oficial", "diario")}
            diarios = {m["fuente"] for m in miembros if m["tipo"] == "diario"}
            if not oficial and not portales:
                # solo diarios: no arrancan notas; quedan en el radar para confirmar si después lo publica un blog contable
                continue
            # Las notas propias de un medio (investigaciones, encuestas, opinión) no se replican:
            # solo novedades normativas u oficiales, o temas que ya publicaron varios portales.
            # (pedido de Ramiro: con un solo blog no se replican; si la sacan dos o más blogs distintos se arma pero queda en revisión)
            propia_varios = False
            if not oficial and not diarios and len(portales) == 1 and not (portales & self.confiables):
                # doble chequeo: ¿lo publicó algún diario grande? (Google Noticias)
                extra = fuentes.confirmar_en_diarios(g.get("tema") or miembros[0]["titulo"], [m["titulo"] for m in miembros])
                if extra:
                    diarios = {x["fuente"] for x in extra}
                    self.observaciones.append((g.get("tema") or "", "Confirmado en diarios: " + ", ".join(f"{x['fuente']} («{x['titulo'][:80]}»)" for x in extra[:3])))
            if g.get("clase") == "propia" and not oficial:
                if len(portales) >= 2:
                    propia_varios = True
                else:
                    self.descartes.append((g.get("tema"), "nota propia de un blog (no sale de una norma, actualización ni novedad oficial): no se replica"))
                    self.marcar(urls, g.get("tema"), None)
                    continue
            # Regla de fuentes: se publica si hay fuente oficial, si lo trae Ignacio Online, si lo publicaron
            # al menos 2 portales, o si la nota del portal cita la fuente oficial y la podemos leer para chequear.
            # Los blogs de "apoyo" (generalistas) nunca arrancan una nota solos: solo confirman un tema
            # que ya trae una fuente oficial o un blog contable principal.
            principales = {m["fuente"] for m in miembros if m["tipo"] == "portal"}
            if not oficial and not principales:
                # blogs de apoyo solos: alcanza si coinciden dos distintos, o si uno cita la fuente oficial y se puede chequear
                apoyos = {m["fuente"] for m in miembros if m["tipo"] == "apoyo"}
                if len(apoyos) >= 2 or (apoyos and diarios):
                    self.observaciones.append((g.get("tema") or "", f"Lo confirman {', '.join(sorted(apoyos | diarios))}"))
                else:
                    citada = None
                    for m in [x for x in miembros if x["tipo"] == "apoyo"][:2]:
                        try:
                            citada = fuentes.fuente_oficial_citada(m["url"])
                        except Exception:  # noqa
                            citada = None
                        if citada and not citada.get("pdf"):
                            break
                        citada = None
                    if not citada:
                        self.esperando.append((g.get("tema"), f"solo en un blog de apoyo ({', '.join(sorted(portales))}) y sin fuente oficial para chequear: espera otro blog o la fuente oficial"))
                        continue
                    miembros = miembros + [citada]
                    oficial = True
                    self.observaciones.append((g.get("tema") or "", f"Un blog de apoyo; se chequeó con la fuente oficial que cita: {citada['url']}"))
            de_confianza = portales & self.confiables
            if not oficial and de_confianza:
                # un blog de confianza alcanza; si cita la fuente oficial y se puede leer, se suma para chequear los datos
                try:
                    m0 = next(x for x in miembros if x["fuente"] in de_confianza)
                    citada = fuentes.fuente_oficial_citada(m0["url"])
                except Exception:  # noqa
                    citada = None
                if citada and not citada.get("pdf"):
                    miembros = miembros + [citada]
                    oficial = True
            if not oficial and not de_confianza and len(portales) < int(self.cfg.get("portales_minimos", 2)) and diarios:
                self.observaciones.append((g.get("tema") or "", f"Un solo blog ({', '.join(sorted(portales))}); lo confirman diarios: {', '.join(sorted(diarios))}"))
            elif not oficial and not de_confianza and len(portales) < int(self.cfg.get("portales_minimos", 2)):
                citada = None
                for m in [x for x in miembros if x["tipo"] == "portal"][:2]:
                    try:
                        citada = fuentes.fuente_oficial_citada(m["url"])
                    except Exception:  # noqa
                        citada = None
                    if citada and not citada.get("pdf"):
                        break
                    citada = None
                if not citada:
                    self.esperando.append((g.get("tema"), f"solo en {', '.join(sorted(portales))} y sin fuente oficial para chequear: espera un segundo portal"))
                    continue
                miembros = miembros + [citada]
                oficial = True
                self.observaciones.append((g.get("tema") or "", f"Un solo portal; se chequeó con la fuente oficial que cita: {citada['url']}"))
            if hechas >= self.cfg.get("max_notas_por_vuelta", 6):
                self.esperando.append((g.get("tema"), "queda para la próxima vuelta"))
                continue
            try:
                nota, control = self.redactar(g, miembros, recientes)
                fila = self.armar_fila(g, miembros, nota, control, usados_slug)
                if propia_varios:
                    puntos = [f"Es una nota propia de {', '.join(sorted(portales))} (no sale de una norma ni de una novedad oficial). "
                              "La armamos porque la publicaron dos o más blogs: decidí si la publicamos"]
                    previo = fila.get("motivo_revision") or ""
                    if previo.startswith("🔴"):
                        puntos += [re.sub(r"^\d+\)\s*", "", x) for x in previo.split("\n")[1:] if x.strip()]
                    fila["estado"], fila["verificada"] = "revision", False
                    fila["motivo_revision"] = (f"🔴 {len(puntos)} {'dato' if len(puntos) == 1 else 'datos'} para chequear antes de publicar\n"
                                               + "\n".join(f"{i}) {t}" for i, t in enumerate(puntos, 1)))[:1500]
            except gemini.SinTiempo:
                self.esperando.append((g.get("tema"), "sin tiempo en esta vuelta: queda para la próxima"))
                continue
            except Exception as e:  # noqa
                util.avisar(f"No pude escribir «{g.get('tema')}»", str(e))
                continue
            if fila["estado"] == "revision" and not propia_varios and self._es_primicia(miembros):
                # pedido de Ramiro: lo que salió hoy no espera; se publica ya y los datos dudosos quedan anotados en el mail y en el panel
                fila["estado"] = "publicada"
                fila["motivo_revision"] = ("⚡ Primicia: se publicó al instante. Revisá: " + (fila.get("motivo_revision") or ""))[:1500]
                self.observaciones.append(("⚡ Publicada al instante (salió hoy) con datos para chequear", f"{fila['titulo']} — {(fila.get('motivo_revision') or '')[:300]}"))
            hechas += 1
            (self.publicadas if fila["estado"] == "publicada" else self.revision).append(fila)
            try:
                self.datos_por_nota(fila, miembros)
            except gemini.SinTiempo:
                pass
            if self.activo and self.db:
                self.db.upsert("notas", [fila], "slug")
                self.marcar(urls, g.get("tema"), fila["slug"])
                for mi in miembros:
                    if mi["fuente"] in self.confiables:
                        base_txt, _ = fuentes.detalle(mi["url"], largo=6000)
                        if base_txt:
                            self.db.update("radar", {"url": f"eq.{mi['url']}"}, {"texto": base_txt[:6000]})
            if g.get("escala") and fila.get("convenio"):
                try:
                    self._ult_escala = None
                    self.actualizar_convenio(g, fila["slug"] if fila["estado"] == "publicada" else None)
                    if self._ult_escala != "ok":  # la noticia trae los porcentajes pero no la tabla: se busca en Ignacio Online / Contadores en Red
                        self._escala_de_portales(fila["convenio"], fila["slug"] if fila["estado"] == "publicada" else None)
                except gemini.SinTiempo:
                    raise
                except Exception as e:  # noqa
                    util.avisar(f"No pude actualizar el convenio {fila['convenio']}", str(e))
        self.tareas_finales()

    def tareas_finales(self):
        if self.rapido:  # la vuelta rápida solo publica novedades; el resto lo hace la vuelta completa
            return self.cierre()
        """Guías, escalas, vencimientos y vigilancia, en ese orden. Si se acaba el tiempo, lo que falta queda
        para la próxima vuelta y la vuelta cierra igual (publica la web, manda el mail y deja el resumen)."""
        try:
            # la vigilancia va primero: no usa Gemini y si un blog de confianza borró o corrigió algo, nuestra nota sale ya
            for nombre, tarea in [("vigilancia de los blogs de confianza", self.vigilar_ignacio), ("datos al día", self.actualizar_respuestas), ("guías", self.escribir_guias), ("ajustes de guías fáciles", self.ajustes_guias_faciles),
                                  ("escalas oficiales", self.revisar_escalas_oficiales), ("vencimientos", self.actualizar_vencimientos)]:
                try:
                    gemini._queda()
                    tarea()
                except gemini.SinTiempo:
                    self.observaciones.append(("⏱️ Sin tiempo", f"{nombre} y lo que sigue quedan para la próxima vuelta"))
                    util.log(f"Sin tiempo: {nombre} y lo que sigue quedan para la próxima vuelta")
                    break
                except gemini.SinTiempo:
                    raise
                except Exception as e:  # noqa
                    util.avisar(f"Falló el paso de {nombre} (sigue el resto)", str(e))
        finally:
            self.cierre()

    # ---------- datos del día (páginas respuesta) ----------
    def _temas_y_previos(self):
        if not hasattr(self, "_resp_cache"):
            temas = json.load(open(util.RAIZ / "respuestas" / "temas.json", encoding="utf-8"))
            previos = {r["slug"]: r for r in self.db.select("respuestas", {"select": "*"})} if self.db else {}
            for f in (util.RAIZ / "respuestas" / "inicial").glob("*.json"):  # punto de partida si todavía no hay dato guardado
                r = json.load(open(f, encoding="utf-8"))
                previos.setdefault(r["slug"], r)
            try:
                ipc = json.load(open(util.RAIZ / "respuestas" / "ipc.json", encoding="utf-8")).get("fechas", [])
            except Exception:  # noqa
                ipc = []
            self._resp_cache = (temas, previos, ipc)
            self.pedidos_datos = 0
        return self._resp_cache

    @staticmethod
    def _es_primicia(miembros):
        """Noticia del día: alguna de sus fuentes se publicó hoy (hora argentina)."""
        hoy = util.ahora().date()
        for m in miembros:
            f = fuentes._fecha(str(m.get("fecha") or "")) if m.get("fecha") else None
            if f and (f.astimezone(util.ZONA).date() if f.tzinfo else f.date()) == hoy:
                return True
        return False

    def autopublicar_revision(self):
        """Pedido de Ramiro: si una nota queda en revisión y no la aceptás ni la borrás en 1 hora, se publica sola.
        No toca guías ni ajustes de guías fáciles (esos tienen su propia regla)."""
        if not (self.activo and self.db):
            return
        horas = float(self.cfg.get("horas_autopublicar", 1))
        limite = (util.ahora() - timedelta(hours=horas)).isoformat()
        try:
            filas = self.db.select("notas", {"select": "slug,titulo,motivo_revision,tipo", "estado": "eq.revision", "tipo": "eq.nota",
                                             "slug": "not.like.ajuste-*", "creado": f"lte.{limite}", "limit": "50"})
        except Exception as e:  # noqa
            util.log("No pude leer las notas en revisión:", util.ocultar(str(e)))
            return
        for f in filas or []:
            previo = f.get("motivo_revision") or ""
            motivo = (f"⏱️ Publicada sola: pasó {horas:g} h sin respuesta del panel. Revisá: " + previo)[:1500]
            try:
                self.db.update("notas", {"slug": f"eq.{f['slug']}"}, {"estado": "publicada", "motivo_revision": motivo})
            except Exception as e:  # noqa
                util.log("No pude publicar", f["slug"], util.ocultar(str(e)))
                continue
            self.vencimientos_cambio = True  # fuerza republicar la web
            self.observaciones.append(("⏱️ Publicada sola a la hora", f"{f['titulo']} — {(previo or 'sin motivo')[:300]}"))
            util.log("Publicada sola (1 h sin respuesta):", f["slug"])

    @staticmethod
    def _dia(v):
        try:
            return util.ahora().date().fromisoformat(str(v)[:10])
        except Exception:  # noqa
            return None

    def _toca(self, t, prev, ipc):
        """Motivo para rechequear hoy un dato (o None). Ciclo: semanal en espera; ventana diaria solo
        alrededor de la fecha esperada y mientras no haya cambiado; rechequeo único al día siguiente de un cambio."""
        hoy = util.ahora().date()
        rev, camb = self._dia(prev.get("revisado")), self._dia(prev.get("cambiado"))
        if not prev:
            return "primera carga"
        if rev == hoy:
            return None
        if camb and rev and (hoy - camb).days in (1, 2) and rev <= camb:
            return "rechequeo después del cambio"
        c = t.get("ciclo") or {}
        tipo = c.get("tipo")
        if tipo == "movilidad":
            fechas = [self._dia(x) for x in ipc]
            for m in (hoy.replace(day=1) - timedelta(days=1), hoy):  # mes sin fecha oficial cargada: se estima el 13
                if not any(x and (x.year, x.month) == (m.year, m.month) for x in fechas):
                    fechas.append(m.replace(day=13))
            for d in [x for x in fechas if x]:
                if 4 <= (hoy - d).days <= 7 and (not camb or camb < d):
                    return "fecha esperada (después del IPC del INDEC)"
                if (hoy - d).days == 8 and (not camb or camb < d):
                    self.datos_obs.append((f"Dato «{t['titulo']}»", f"pasó la fecha esperada (IPC del {d:%d/%m}) y todavía no se confirmó el cambio"))
        for v in c.get("ventanas") or []:
            ini, fin = v.split("/")
            i = hoy.replace(month=int(ini[:2]), day=int(ini[3:]))
            f = hoy.replace(month=int(fin[:2]), day=int(fin[3:]))
            if i > f:  # ventana que cruza el año (ej.: 26/12 al 10/02)
                i = i.replace(year=hoy.year - 1) if hoy <= f else i
                f = f if hoy <= f else f.replace(year=hoy.year + 1)
            if i <= hoy <= f and (not camb or camb < i) and (not rev or (hoy - rev).days >= 2):
                return "ventana de actualización"
        if c.get("diario_desde") and self._dia(c["diario_desde"]) and self._dia(c["diario_desde"]) <= hoy \
                and (not camb or camb < self._dia(c["diario_desde"])) and (not rev or (hoy - rev).days >= 2):
            return "se espera un acuerdo nuevo"
        if not rev or (hoy - rev).days >= 7 * int(c.get("semanas", 1)):
            return "chequeo semanal"
        return None

    def _chequear(self, t, prev, textos, usadas, motivo):
        hoy = util.ahora().date().isoformat()
        pedido = (f"FECHA DE HOY: {hoy}\nTEMA: {t['titulo']}\nPREGUNTA: {t['pregunta']}\nQUÉ HAY QUE INFORMAR: {t['pide']}\n"
                  f"FORMATO ESTRUCTURADO: {t.get('estructura') or 'null'}\n\n"
                  f"DATO ANTERIOR: {json.dumps(prev.get('datos') or {}, ensure_ascii=False)}\n\nFUENTES:\n" + "\n\n".join(textos))
        self.pedidos_datos += 1
        r = gemini.gemini(_prompt("respuesta.md"), pedido, temperatura=0.1, liviano=True)
        nombres = {u["nombre"] for u in usadas}
        confirman = [c for c in (r.get("confirman") or []) if c in nombres]
        fuerte = any(c.startswith("Fuente oficial") or c == CONFIABLE for c in confirman) or len(set(confirman)) >= 2
        if not r.get("ok") or r.get("dudas") or not fuerte or not r.get("valor"):
            self.datos_obs.append((t["titulo"], f"Sin confirmar ({motivo}); queda el anterior: "
                                       + "; ".join(map(str, r.get("dudas") or ["no lo confirmaron 2 fuentes"]))[:300]))
            return False
        ahora = util.ahora().isoformat()
        cambio = not prev or (prev.get("datos") or {}).get("valor") != r.get("valor")
        hist = list(prev.get("historial") or [])
        if cambio:
            hist = ([{"fecha": hoy, "valor": r["valor"], "norma": r.get("norma")}] + hist)[:24]
        fila = {"slug": t["slug"], "titulo": t["titulo"], "datos": r,
                "fuentes": [u for u in usadas if u["nombre"] in confirman][:6], "revisado": ahora,
                "cambiado": ahora if cambio else (prev.get("cambiado") or ahora), "historial": hist}
        if self.activo:
            self.db.upsert("respuestas", [fila], "slug")
            self.vencimientos_cambio = True
        self._resp_cache[1][t["slug"]] = fila
        self.vencimientos_info.append(f"Dato del día «{t['titulo']}» ({motivo}): {'CAMBIÓ a ' if cambio else 'sin cambios, '}{r['valor']} (confirman: {', '.join(confirman)})")
        return True

    def datos_por_nota(self, fila, miembros):
        """La nota nueva sobre un tema actualiza su dato del día con las mismas fuentes (1 pedido, solo ese día)."""
        if not self.db or fila.get("estado") != "publicada":
            return
        try:
            temas, previos, _ = self._temas_y_previos()
        except Exception:  # noqa
            return
        texto = (fila.get("titulo", "") + " " + fila.get("encorto", "")).lower()
        hoy = util.ahora().date()
        for t in temas:
            if not any(c.lower() in texto for c in t.get("claves", [])):
                continue
            prev = previos.get(t["slug"]) or {}
            camb = self._dia(prev.get("cambiado"))
            if self._dia(prev.get("revisado")) == hoy or (camb and (hoy - camb).days < 5):
                continue  # ya se revisó hoy o el ciclo ya cerró con un cambio reciente
            textos = [f"[{m['fuente']}] {m['titulo']} {m['url']}\n{(m.get('texto') or '')[:6000]}" for m in miembros]
            usadas = [{"nombre": ("Fuente oficial (" + m["url"].split("/")[2].replace("www.", "") + ")") if m["tipo"] == "oficial" else m["fuente"],
                       "url": m["url"], "titulo": m["titulo"]} for m in miembros]
            textos = [x.replace(f"[{m['fuente']}]", f"[{u['nombre']}]", 1) for x, m, u in zip(textos, miembros, usadas)]
            try:
                self._chequear(t, prev, textos, usadas, "nota nueva: " + fila.get("titulo", "")[:80])
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar(f"No pude actualizar el dato «{t['titulo']}» con la nota", str(e))

    def actualizar_respuestas(self):
        """Chequeos programados de los datos del día, solo en días hábiles de 9 a 20 y como mucho 2 por vuelta."""
        if not self.db:
            return
        try:
            temas, previos, ipc = self._temas_y_previos()
        except gemini.SinTiempo:
            raise
        except Exception as e:  # noqa
            util.avisar("No pude leer los datos del día (¿falta correr esquema.sql en Supabase?)", str(e))
            return
        ahora = util.ahora()
        primera = any(t["slug"] not in previos for t in temas)
        if not primera and (ahora.weekday() >= 5 or not 9 <= ahora.hour < 20):
            return
        hechos = 0
        for t in temas:
            if hechos >= int(self.cfg.get("respuestas_por_vuelta", 2)):
                break
            prev = previos.get(t["slug"]) or {}
            motivo = self._toca(t, prev, ipc)
            if not motivo:
                continue
            textos, usadas = [], []
            for u in t.get("oficial") or []:
                try:
                    tx, _ = fuentes.detalle(u, largo=8000)
                except gemini.SinTiempo:
                    raise
                except Exception:  # noqa
                    tx = ""
                if len(tx) > 200:
                    nombre = "Fuente oficial (" + u.split("/")[2].replace("www.", "") + ")"
                    textos.append(f"[{nombre}] {u}\n{tx}"); usadas.append({"nombre": nombre, "url": u, "oficial": True})
            for it in fuentes.buscar_portales(t["busqueda"], por_portal=2):
                textos.append(f"[{it['fuente']}] {it['titulo']} {it['url']}\n{it['texto'][:5000]}")
                usadas.append({"nombre": it["fuente"], "url": it["url"], "titulo": it["titulo"]})
            hechos += 1
            if not textos:
                self.datos_obs.append((t["titulo"], f"No encontré fuentes para rechequear ({motivo})"))
                continue
            try:
                self._chequear(t, prev, textos, usadas, motivo)
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar(f"No pude rechequear «{t['titulo']}»", str(e))

    def cierre(self):
        if self.activo:
            if self.publicadas or self.convenios_act or self.vencimientos_cambio:
                self.republicar_web()
            mail.avisar(self.publicadas + self.revision, self.cfg.get("sitio_url", ""), self.cfg.get("mail_aviso"), self.convenios_act, self.convenios_rev,
                        self.alertas, self.observaciones)
        self.informe()

    # ---------- guías ----------
    def escribir_guias(self):
        """Escribe de a poco las guías del catálogo que todavía no existen (máximo guias_por_dia)."""
        try:
            catalogo = json.loads((util.RAIZ / "guias" / "catalogo.json").read_text(encoding="utf-8"))
        except gemini.SinTiempo:
            raise
        except Exception:  # noqa
            return
        por_dia = int(self.cfg.get("guias_por_dia", 2))
        existentes, hoy = set(), util.ahora().date().isoformat()
        if self.db:
            try:
                filas = self.db.select("notas", {"select": "slug,fecha,actualizado", "tipo": "eq.guia", "limit": "1000"})
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar("No pude leer las guías (¿falta correr esquema.sql en Supabase?)", str(e))
                return
            # "rehacer" en el catálogo: la guía se vuelve a escribir si es anterior a esa fecha (misma dirección)
            rehacer = {"guia-" + g["slug"]: g["rehacer"] for g in catalogo if g.get("rehacer")}
            # «rehacer_anual»: fechas MM-DD de cada año (antes del pico de búsquedas). La guía se reescribe si es anterior
            # a la última de esas fechas que ya pasó (misma dirección: suma posicionamiento año tras año).
            hoy_d = util.ahora().date()
            for g in catalogo:
                fechas = []
                for md in g.get("rehacer_anual") or []:
                    try:
                        f_ = hoy_d.replace(month=int(md[:2]), day=int(md[3:]))
                    except ValueError:
                        continue
                    fechas.append(f_ if f_ <= hoy_d else f_.replace(year=f_.year - 1))
                if fechas:
                    tope = max(fechas).isoformat()
                    rehacer["guia-" + g["slug"]] = max(rehacer.get("guia-" + g["slug"], ""), tope)
            self.guias_a_rehacer = {f["slug"] for f in filas} & set(rehacer)
            existentes = {f["slug"] for f in filas
                          if not (f["slug"] in rehacer and str(f.get("actualizado") or f.get("fecha") or "")[:10] < rehacer[f["slug"]])}
            por_dia -= sum(1 for f in filas if str(f["fecha"]) == hoy)
        pendientes = [g for g in catalogo if "guia-" + g["slug"] not in existentes]
        self.guias_info = (f"{len(existentes)} escritas (publicadas o para revisar), {len(pendientes)} pendientes; "
                           f"cupo que queda hoy: {max(0, por_dia)} (guias_por_dia en config.json)")
        util.log("Guías:", self.guias_info)
        for g in pendientes[:max(0, min(por_dia, int(self.cfg.get("guias_por_vuelta", 3))))]:
            try:
                self.escribir_guia(g)
            except gemini.SinTiempo:
                raise
            except Exception as e:  # noqa
                util.avisar(f"No pude escribir la guía «{g['titulo']}»", str(e))

    def escribir_guia(self, g):
        items = fuentes.buscar_portales(g["buscar"])
        claves = [_slug(c).replace("-", " ") for c in g.get("claves") or []]
        trata = lambda txt: any(re.search(rf"(?<![a-z0-9]){re.escape(c)}(?![a-z0-9])", _slug(txt).replace("-", " ")) for c in claves)
        if claves:
            # la búsqueda de los portales trae notas de otros temas (ej. "iva" aparece dentro de "operativa"):
            # solo quedan las que hablan del tema en el título o lo nombran varias veces en el texto
            items = [it for it in items if trata(it["titulo"]) or sum(1 for _ in re.finditer(
                rf"(?<![a-z0-9]){re.escape(claves[0])}(?![a-z0-9])", _slug(it["texto"]).replace("-", " "))) >= 3]
        textos = []
        for ref in g.get("oficial") or []:
            t = fuentes.texto_oficial(ref)
            if t:
                textos.append(f"--- FUENTE OFICIAL: {ref['url']}\n{t}")
        textos += [f"--- FUENTE: {it['fuente']} (portal)\nTítulo: {it['titulo']}\nTexto: {it['texto']}" for it in items]
        if not textos:
            util.avisar("Guía sin fuentes", f"«{g['titulo']}»: los portales no devolvieron material; queda para otra vuelta.")
            return
        pedido = f"TEMA DE LA GUÍA: {g['titulo']}\nSECCIÓN: {g['seccion']}\n\nFUENTES:\n" + "\n\n".join(textos)
        nota = gemini.gemini(_prompt("guia.md"), pedido, temperatura=0.4)
        if str(nota.get("titulo", "")).strip().upper() == "SIN MATERIAL":
            util.avisar("Guía sin material del tema", f"«{g['titulo']}»: las fuentes de hoy no hablan del tema; queda para otra vuelta.")
            return
        control = gemini.gemini(_prompt("verificar.md"), "NOTA:\n" + json.dumps(nota, ensure_ascii=False) + "\n\nFUENTES:\n" + "\n\n".join(textos), temperatura=0.1)
        nota["slug"] = "guia-" + g["slug"]
        oficiales = [{"nombre": "Norma oficial", "url": r["url"], "titulo": g["titulo"]} for r in g.get("oficial") or []]
        fila = self.armar_fila({"seccion": g["seccion"], "tema": "guía: " + g["titulo"]}, items + [dict(x, tipo="oficial", fuente=x["nombre"]) for x in oficiales], nota, control, set())
        fila["slug"], fila["tipo"] = "guia-" + g["slug"], "guia"
        if claves and not trata(f"{nota.get('titulo', '')} {nota.get('encorto', '')}"):
            fila["estado"], fila["verificada"] = "revision", False
            fila["motivo_revision"] = (f"🔴 1 dato para chequear antes de publicar\n1) La guía salió sobre otro tema: se pidió «{g['titulo']}» "
                                       f"y el texto no lo trata. Borrala o reescribila — no publicar así.")
        fila["fuentes"] = [{"nombre": it["fuente"], "url": it["url"], "titulo": it["titulo"]} for it in items] + oficiales
        if fila["slug"] in getattr(self, "guias_a_rehacer", set()) and fila["estado"] != "publicada":
            # reescritura de una guía que ya está publicada: si la nueva no pasó el control, queda la anterior (no se pierde la página)
            util.avisar("Guía para rehacer: la versión nueva no pasó el control", f"«{g['titulo']}»: sigue la anterior; se reintenta en otra vuelta. "
                        + str(fila.get("motivo_revision") or "")[:600])
            return
        self.guias.append(fila)
        (self.publicadas if fila["estado"] == "publicada" else self.revision).append(fila)
        if self.activo and self.db:
            self.db.upsert("notas", [fila], "slug")

    # ---------- guías fáciles: ajustes que se aplican solos ----------
    @staticmethod
    def _norm_txt(t):
        t = unicodedata.normalize("NFKC", str(t)).replace(" ", " ")
        return re.sub(r"\s+", " ", t).strip().lower()

    @staticmethod
    def _numeros(t):
        return {re.sub(r"[.,]+$", "", n) for n in re.findall(r"\d[\d.,]*", str(t))}

    _NO_TEXTO = ("ruta", "profesional", "profesionales_extra", "calculadora", "datos", "destino", "id", "tema_ids", "orden", "salto_anio")

    @staticmethod
    def _textos_guia(x):
        if isinstance(x, str):
            yield x
        elif isinstance(x, list):
            for v in x:
                yield from Fabrica._textos_guia(v)
        elif isinstance(x, dict):
            for k, v in x.items():
                if not k.startswith("_") and k not in Fabrica._NO_TEXTO:
                    yield from Fabrica._textos_guia(v)

    @staticmethod
    def _reemplazar_guia(x, actual, nuevo):
        if isinstance(x, str):
            return x.replace(actual, nuevo)
        if isinstance(x, list):
            return [Fabrica._reemplazar_guia(v, actual, nuevo) for v in x]
        if isinstance(x, dict):
            return {k: (v if k.startswith("_") or k in Fabrica._NO_TEXTO else Fabrica._reemplazar_guia(v, actual, nuevo)) for k, v in x.items()}
        return x

    @staticmethod
    def _guias_faciles():
        """ruta.html -> (archivo relativo, guía) de explicado/*.json"""
        out = {}
        for f in sorted((util.RAIZ / "explicado").glob("*.json")):
            try:
                g = json.loads(f.read_text(encoding="utf-8"))
                out[g["ruta"] + ".html"] = (f"explicado/{f.name}", g)
            except Exception:  # noqa
                continue
        return out

    def validar_cambios(self, cambios, guia, items):
        """Solo quedan los cambios que: copian tal cual un pedazo de la guía, citan textual una fuente que leímos y cuyos números
        nuevos están en esa cita y en una fuente oficial, un blog de confianza o dos fuentes distintas."""
        textos = list(self._textos_guia(guia))
        por_url = {it["url"]: it for it in items}
        ok, malos = [], []
        for c in cambios if isinstance(cambios, list) else []:
            actual, nuevo, cita, url = (str(c.get(k) or "").strip() for k in ("actual", "nuevo", "cita", "url"))
            motivo = None
            if not actual or not nuevo or actual == nuevo:
                motivo = "vacío o sin cambio"
            elif "{" in actual or "{" in nuevo or "}" in nuevo:
                motivo = "toca un dato que se actualiza solo"
            elif sum(t.count(actual) for t in textos) != 1:
                motivo = "lo que dice la guía no está tal cual (o está más de una vez)"
            elif len(nuevo) > 2 * len(actual) + 60:
                motivo = "el cambio es demasiado largo (no es una corrección de dato)"
            elif url not in por_url:
                motivo = "la fuente no es una de las que leímos"
            elif not cita or self._norm_txt(cita) not in self._norm_txt(por_url[url]["texto"]):
                motivo = "la cita no está textual en la fuente"
            else:
                nuevos = self._numeros(nuevo) - self._numeros(actual)
                en_cita = self._numeros(cita)
                if not nuevos and self._numeros(nuevo) == self._numeros(actual):
                    motivo = "no cambia ningún dato (solo redacción)"
                elif nuevos - en_cita:
                    motivo = "el número nuevo no está en la cita: " + ", ".join(sorted(nuevos - en_cita))
                else:
                    it = por_url[url]
                    fuerte = it.get("tipo") == "oficial" or it.get("fuente") in self.confiables
                    otras = {o["fuente"] for o in items if o["url"] != url and nuevos <= self._numeros(o["texto"])}
                    if not fuerte and not otras:
                        motivo = "lo dice una sola fuente que no es oficial ni de confianza"
            (malos if motivo else ok).append((c, motivo))
        return [c for c, _ in ok], [(c, m) for c, m in malos]

    def ajustes_guias_faciles(self):
        if not self.db:
            return
        self.aplicar_ajustes()
        self.proponer_ajustes()

    def proponer_ajustes(self):
        try:
            cal = json.loads((util.RAIZ / "guias" / "calendario.json").read_text(encoding="utf-8")).get("avisos") or []
        except Exception:  # noqa
            return
        hoy = util.ahora().date()
        md = hoy.strftime("%m-%d")
        en_ventana = lambda a: a["desde"] <= md <= a["hasta"] if a["desde"] <= a["hasta"] else (md >= a["desde"] or md <= a["hasta"])
        guias = self._guias_faciles()
        anio, semana, _ = hoy.isocalendar()
        hechos = set()
        for a in cal:
            if a.get("tipo") != "actualizar" or not en_ventana(a) or a["guia"] in hechos or a["guia"] not in guias:
                continue
            hechos.add(a["guia"])
            archivo, guia = guias[a["guia"]]
            base = "ajuste-" + guia["ruta"][:60]
            slug = f"{base}-{anio}s{semana:02d}"
            existentes = self.db.select("notas", {"select": "slug,estado", "slug": f"like.{base}-*", "limit": "60"})
            if any(f["slug"] == slug for f in existentes):
                continue  # ya se revisó esta semana
            if any(f["estado"] in ("revision", "publicada") for f in existentes):
                continue  # hay un ajuste esperando: no se apilan
            items = fuentes.buscar_portales(a.get("buscar") or guia["titulo"], por_portal=4)
            for ref in a.get("oficial") or []:
                t = fuentes.texto_oficial(ref)
                if t:
                    items.append({"fuente": "Norma oficial", "tipo": "oficial", "titulo": ref["url"], "url": ref["url"], "texto": t})
            marca = {"slug": slug, "fecha": hoy.isoformat(), "seccion": "impuestos", "titulo": f"Revisión de la guía fácil {guia['ruta']}",
                     "estado": "borrada", "tipo": "nota", "tema": "ajuste: " + a["guia"]}
            if not items:
                util.log("Ajustes: sin fuentes para", a["guia"])
                continue
            pedido = ("GUÍA (JSON):\n" + json.dumps({k: v for k, v in guia.items() if not k.startswith("_")}, ensure_ascii=False)
                      + "\n\nQUÉ REVISAR ESTA VEZ: " + a.get("que", "") + "\n\nFUENTES:\n"
                      + "\n\n".join(f"--- FUENTE: {it['fuente']} ({it.get('tipo', 'portal')})\nURL: {it['url']}\nTítulo: {it['titulo']}\nTexto: {it['texto']}" for it in items))
            r = gemini.gemini(_prompt("revisar_facil.md"), pedido, temperatura=0.1, liviano=True)
            ok, malos = self.validar_cambios((r or {}).get("cambios"), guia, items)
            for c, m in malos:
                util.log("Ajuste descartado", a["guia"], "·", m, "·", str(c.get("actual"))[:80])
            if not ok:
                if self.activo:  # queda anotado que esta semana ya se revisó (borrada: no se ve en ningún lado)
                    self.db.upsert("notas", [dict(marca, motivo_revision="Sin cambios: " + (f"{len(malos)} propuesta(s) descartada(s) por el control" if malos else "las fuentes no muestran datos nuevos"))], "slug")
                continue
            cuando = util.ahora() + timedelta(hours=float(self.cfg.get("horas_ajuste", 1)))
            sitio = self.cfg.get("sitio_url", "")
            fila = dict(marca, estado="revision", verificada=False,
                        antetitulo="Ajuste de guía fácil", titulo=f"Ajuste propuesto: {guia['titulo']}"[:200],
                        encorto=f"La fábrica encontró {len(ok)} dato(s) para actualizar en {sitio}{a['guia']}. Se aplica sola el {cuando.day}/{cuando.month} a las {cuando:%H:%M} si no hacés nada.",
                        cuerpo=[{"p": f"Guía: {sitio}{a['guia']} (archivo {archivo})."},
                                {"tabla": [["Dice", "Pasa a decir", "Fuente"]] + [[c["actual"], c["nuevo"], c["url"]] for c in ok]},
                                *[{"p": f"• {c.get('por_que') or ''} — Cita: «{c['cita']}» ({c['url']})"} for c in ok],
                                {"p": "Podés corregir la columna «Pasa a decir» con ✏️ Editar: se aplica lo que quede en la tabla."}],
                        fuente=", ".join(sorted({it["fuente"] for it in items if it["url"] in {c["url"] for c in ok}})),
                        fuentes=[{"nombre": it["fuente"], "url": it["url"], "titulo": it["titulo"]} for it in items if it["url"] in {c["url"] for c in ok}],
                        actualiza=archivo,
                        motivo_revision=(f"✏️ Se aplica SOLA el {cuando.day}/{cuando.month} a las {cuando:%H:%M} si no hacés nada. "
                                         f"✅ Publicar = aplicarlo ya (en la próxima vuelta). 🗑️ Borrar = no aplicarlo. "
                                         + " | ".join(f"«{c['actual']}» → «{c['nuevo']}»" for c in ok))[:1500])
            self.revision.append(fila)
            if self.activo:
                self.db.upsert("notas", [fila], "slug")

    def aplicar_ajustes(self):
        """Aplica los ajustes con fecha cumplida (o publicados por el administrador): cambia el JSON de la guía en el repo
        (commit con GITHUB_TOKEN) y pide republicar la web. Los borrados en el panel no se aplican nunca."""
        filas = self.db.select("notas", {"select": "slug,fecha,creado,estado,cuerpo,actualiza,tema", "slug": "like.ajuste-*",
                                         "estado": "in.(revision,publicada)", "limit": "50"})
        if not filas:
            return
        horas = float(self.cfg.get("horas_ajuste", 1))
        hoy = util.ahora().date()
        repo, token = os.getenv("GITHUB_REPOSITORY"), util.secreto("GITHUB_TOKEN")
        for f in filas:
            creado = fuentes._fecha(str(f.get("creado") or ""))
            if f["estado"] != "publicada" and (not creado or creado + timedelta(hours=horas) > util.ahora()):
                continue
            archivo = f.get("actualiza") or ""
            tabla = next((b["tabla"] for b in f.get("cuerpo") or [] if "tabla" in b), None)
            if not archivo.startswith("explicado/") or not tabla:
                continue
            if not self.activo or not repo or not token:
                util.log("Ajuste listo para aplicar (ensayo o sin GITHUB_TOKEN):", f["slug"])
                continue
            api = f"https://api.github.com/repos/{repo}/contents/{archivo}"
            cab = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
            rama = os.getenv("GITHUB_REF_NAME", "main")
            r = util.pedir("GET", api, headers=cab, params={"ref": rama}, intentos=2, timeout=30)
            if getattr(r, "status_code", 0) != 200:
                util.avisar("No pude leer la guía para aplicar un ajuste", f"{f['slug']}: {archivo} ({getattr(r, 'status_code', '?')})")
                continue
            import base64
            dato = r.json()
            guia = json.loads(base64.b64decode(dato["content"]).decode("utf-8"))
            hechos, saltados = [], []
            for fila in tabla[1:]:
                actual, nuevo = str(fila[0]), str(fila[1])
                if actual and nuevo and actual != nuevo and sum(t.count(actual) for t in self._textos_guia(guia)) == 1:
                    guia = self._reemplazar_guia(guia, actual, nuevo)
                    hechos.append(f"«{actual}» → «{nuevo}»")
                else:
                    saltados.append(actual)
            if hechos:
                cuerpo = json.dumps(guia, ensure_ascii=False, indent=1) + "\n"
                r = util.pedir("PUT", api, headers=cab, intentos=2, timeout=30, json={
                    "message": f"Guía fácil: ajuste automático ({f['slug']}) [fábrica]", "sha": dato["sha"], "branch": rama,
                    "content": base64.b64encode(cuerpo.encode("utf-8")).decode("ascii"),
                    "committer": {"name": "ramacontable-bot", "email": "bot@ramacontable.com.ar"}})
                if getattr(r, "status_code", 0) not in (200, 201):
                    util.avisar("No pude guardar el ajuste de la guía", f"{f['slug']}: {getattr(r, 'status_code', '?')} {getattr(r, 'text', '')[:300]}")
                    continue
                self.vencimientos_cambio = True  # fuerza republicar la web
            texto = (f"Aplicado el {hoy.day}/{hoy.month}: " + "; ".join(hechos)) if hechos else "No se aplicó: el texto de la guía ya había cambiado."
            if saltados:
                texto += " · Sin aplicar (la guía ya no decía eso): " + "; ".join(s[:80] for s in saltados)
            self.db.update("notas", {"slug": f"eq.{f['slug']}"}, {"estado": "borrada", "motivo_revision": texto[:1500]})
            self.observaciones.append((f"✏️ Guía fácil actualizada sola ({archivo})", texto[:400]))

    def vigilar_ignacio(self):
        """Revisa las notas de los blogs de confianza que usamos en los últimos días. Si la borraron o cambiaron algún
        número, nuestra nota sale de la portada y queda en revisión con el motivo claro; si solo cambió la redacción, avisa."""
        if not self.db:
            return
        import difflib
        desde = (util.ahora() - timedelta(days=int(self.cfg.get("dias_vigilancia", 4)))).isoformat()
        lista = ",".join('"' + f.replace('"', "") + '"' for f in sorted(self.confiables))
        try:
            filas = self.db.select("radar", {"select": "url,titulo,texto,nota,fuente", "fuente": f"in.({lista})", "usado": "eq.true",
                                             "nota": "not.is.null", "visto": f"gte.{desde}", "limit": "300"})
        except gemini.SinTiempo:
            raise
        except Exception as e:  # noqa
            util.log("No pude leer el radar para vigilar los blogs de confianza:", util.ocultar(str(e)))
            return
        def a_revision(slug, texto):
            if not self.activo:
                return
            try:
                self.db.update("notas", {"slug": f"eq.{slug}"}, {"estado": "revision", "motivo_revision": texto[:1500]})
                self.vencimientos_cambio = True  # fuerza que el sitio se vuelva a armar sin la nota
            except Exception as e:  # noqa
                util.log("No pude pasar a revisión", slug, util.ocultar(str(e)))
        for f in filas:
            antes = f.get("texto") or ""
            quien = f.get("fuente") or "El blog"
            if antes.startswith("__BORRADA__") or len(antes) < 300:
                continue
            codigo = fuentes.estado(f["url"])
            if codigo in (404, 410):
                self.alertas.append({"titulo": f["titulo"], "nota": f["nota"], "url": f["url"], "que": f"{quien} BORRÓ la publicación (nuestra nota pasó a revisión)"})
                a_revision(f["nota"], f"🔴 1 dato para chequear antes de publicar\n1) {quien} borró la publicación en la que se basa esta nota: confirmá si la novedad sigue vigente; si no, borrá la nota — {f['url']}")
                if self.activo:
                    self.db.update("radar", {"url": f"eq.{f['url']}"}, {"texto": "__BORRADA__" + antes[:5000]})
                continue
            ahora, _ = fuentes.detalle(f["url"], largo=6000)
            if not ahora:
                continue
            norm = lambda t: re.sub(r"\s+", " ", t).strip().lower()
            a_, b_ = norm(antes), norm(ahora)
            parecido = difflib.SequenceMatcher(None, a_, b_, autojunk=False).ratio()
            na, nb = set(re.findall(r"\d[\d.,%]*", a_)), set(re.findall(r"\d[\d.,%]*", b_))
            negacion = a_.count("no remunerativ") != b_.count("no remunerativ")
            if a_ != b_ and (parecido < float(self.cfg.get("umbral_edicion", 0.99)) or na != nb or negacion):
                grave = na != nb or negacion
                self.alertas.append({"titulo": f["titulo"], "nota": f["nota"], "url": f["url"],
                                     "que": f"{quien} EDITÓ la publicación" + (" (cambió algún número)" if na != nb else "") + (" (cambió remunerativo/no remunerativo)" if negacion else "")
                                     + f" · coincide {parecido:.1%}" + (" · nuestra nota pasó a revisión" if grave else "")})
                if grave:
                    det = []
                    if na - nb:
                        det.append("ya no dice: " + ", ".join(sorted(na - nb)[:6]))
                    if nb - na:
                        det.append("ahora dice: " + ", ".join(sorted(nb - na)[:6]))
                    if negacion:
                        det.append("cambió lo de remunerativo / no remunerativo")
                    a_revision(f["nota"], f"🔴 1 dato para chequear antes de publicar\n1) {quien} corrigió la publicación en la que se basa esta nota ({'; '.join(det)}): revisá esos datos en nuestra nota — {f['url']}")
                if self.activo:
                    self.db.update("radar", {"url": f"eq.{f['url']}"}, {"texto": ahora[:6000]})

    def marcar(self, urls, tema, slug):
        if self.activo and self.db and urls:
            for u in urls:
                self.db.update("radar", {"url": f"eq.{u}"}, {"usado": True, "tema": tema, "nota": slug})

    def republicar_web(self):
        repo, token = os.getenv("GITHUB_REPOSITORY"), util.secreto("GITHUB_TOKEN")
        if not repo or not token:
            return
        r = util.pedir("POST", f"https://api.github.com/repos/{repo}/actions/workflows/web.yml/dispatches",
                       headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                       json={"ref": os.getenv("GITHUB_REF_NAME", "main")}, intentos=2, timeout=30)
        util.log("Web: pedido de republicación", getattr(r, "status_code", "?"))

    def informe(self):
        md = [f"# Fábrica de notas · {'ACTIVO' if self.activo else 'ENSAYO (no se publicó nada)'}\n"]
        def nota_md(n):
            cuerpo = []
            for b in n["cuerpo"]:
                if "h" in b:
                    cuerpo.append(f"**{b['h']}**")
                elif "p" in b:
                    cuerpo.append(b["p"])
                elif "tabla" in b:
                    t = b["tabla"]
                    cuerpo.append("| " + " | ".join(t[0]) + " |\n|" + "---|" * len(t[0]) + "\n" +
                                  "\n".join("| " + " | ".join(f) + " |" for f in t[1:]))
            fuentes_txt = ", ".join(f"[{f['nombre']}]({f['url']})" for f in n["fuentes"])
            return (f"### {n['titulo']}\n*{n['antetitulo']}* · sección {n['seccion']}"
                    + (f" · actualiza `{n['actualiza']}`" if n.get("actualiza") else "") + "\n\n"
                    f"> **En corto:** {n['encorto']}\n\n" + "\n\n".join(cuerpo) +
                    f"\n\n*Fuente:* {n['fuente']} · *Leído en:* {fuentes_txt}\n"
                    + (f"\n**Motivo de revisión:** {n['motivo_revision']}\n" if n.get("motivo_revision") else "") + "\n---\n")
        md.append(f"## ✅ Se publicarían solas ({len(self.publicadas)})\n" if not self.activo else f"## ✅ Publicadas ({len(self.publicadas)})\n")
        md += [nota_md(n) for n in self.publicadas] or ["Ninguna.\n"]
        md.append(f"## 🟡 Para revisar ({len(self.revision)})\n")
        md += [nota_md(n) for n in self.revision] or ["Ninguna.\n"]
        md.append(f"## 📊 Convenios actualizados ({len(self.convenios_act)})\n" + "".join(f"- {c['nombre']}: {c['periodo']}\n" for c in self.convenios_act))
        md.append(f"## 🟡 Convenios para revisar ({len(self.convenios_rev)})\n" + "".join(f"- {c['nombre']}: {c['periodo']} — {c['motivo']}\n" for c in self.convenios_rev))
        for c in self.convenios_act + self.convenios_rev:
            t = (c["datos"].get("escala") or {}).get("tabla") or []
            if t:
                md.append(f"**Escala {c['nombre']} {c['periodo']}**\n\n| " + " | ".join(t[0]) + " |\n|" + "---|" * len(t[0]) + "\n" + "\n".join("| " + " | ".join(f) + " |" for f in t[1:]) + "\n")
        md.append(f"## 🚨 Blogs de confianza que editaron o borraron ({len(self.alertas)})\n" + "".join(f"- {a['que']}: [{a['titulo']}]({a['url']}) → nuestra nota `{a['nota']}`\n" for a in self.alertas))
        md.append(f"## 📊 Datos del día sin confirmar ({len(self.datos_obs)})\n" + ("".join(f"- {t}: {o}\n" for t, o in self.datos_obs) or "Ninguno.\n"))
        md.append(f"## 📝 Publicadas con observaciones menores, no hace falta revisar ({len(self.observaciones)})\n" + "".join(f"- {t}: {o}\n" for t, o in self.observaciones))
        md.append(f"**Pedidos a Gemini en esta vuelta:** {gemini.PEDIDOS[0]} (datos del día: {getattr(self, 'pedidos_datos', 0)})"
                  + (f" · por modelo: {', '.join(f'{k} {v}' for k, v in sorted(gemini.USO.items()))}" if gemini.USO else "") + "\n")
        if gemini.AGOTADOS_LOG:
            md.append(f"**⚠️ Modelos sin cupo en esta vuelta:** {', '.join(dict.fromkeys(gemini.AGOTADOS_LOG))}\n")
        md.append("## 📅 Vencimientos y datos del día\n" + ("\n".join(f"- {x}" for x in self.vencimientos_info) or "Sin cambios (ya actualizados hoy).") + "\n")
        md.append(f"## 📘 Guías\n{self.guias_info or 'Sin datos.'}\n")
        md.append(f"## ⏳ Esperando segunda fuente ({len(self.esperando)})\n" + "".join(f"- {t} ({d})\n" for t, d in self.esperando))
        md.append(f"## 🚫 Descartadas ({len(self.descartes)})\n" + "".join(f"- {t}: {d}\n" for t, d in self.descartes))
        util.resumen("\n".join(md))


def main():
    db = None
    if util.secreto("SUPABASE_URL") and util.secreto("SUPABASE_SECRET_KEY"):
        from .db import DB
        db = DB()
    Fabrica(db).correr()


if __name__ == "__main__":
    main()
