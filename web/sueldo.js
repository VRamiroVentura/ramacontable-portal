/* Ramacontable · calculadoras de sueldo por convenio (Comercio y Casas particulares).
   Toma la escala vigente cargada en la página del convenio. Si no hay escala, se carga el básico a mano. */
(function () {
  const norm = s => String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').trim();
  function numero(txt) {
    const t = String(txt == null ? '' : txt).trim().replace(/\$|\s/g, '');
    if (!t) return 0;
    const n = /,\d{1,2}$/.test(t) || (t.includes('.') && t.includes(',')) ? Number(t.replace(/\./g, '').replace(',', '.'))
      : (/^\d{1,3}(\.\d{3})+$/.test(t) ? Number(t.replace(/\./g, '')) : Number(t.replace(',', '.')));
    return isFinite(n) ? n : NaN;
  }
  const r2 = n => Math.round(n * 100) / 100;
  const fmt = n => '$ ' + n.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  // Si hay varias columnas que sirven (una por mes), se prefiere la del mes actual
  const MES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'][new Date().getMonth()];
  const col = (cab, prueba) => {
    const ok = cab.map((h, i) => prueba(norm(h)) ? i : -1).filter(i => i >= 0);
    return ok.find(i => norm(cab[i]).includes(MES)) ?? (ok.length ? ok[0] : -1);
  };
  // Escalas con importes imposibles (vieja o mal leída): mensual < $100.000 o menos de la mitad que la de referencia. Igual que _escala_creible de build.py.
  const montoTipico = esc => {
    const v = ((esc && esc.tabla) || []).slice(1).map(f => {
      for (const x of (Array.isArray(f) ? f.slice(1) : [])) { const m = String(x).match(/\d[\d.]*(?:,\d+)?/); if (m) return parseFloat(m[0].replace(/\./g, '').replace(',', '.')); }
      return null;
    }).filter(n => n != null && isFinite(n)).sort((a, b) => a - b);
    return v.length ? v[Math.floor(v.length / 2)] : 0;
  };
  const escalaCreible = (esc, ref) => {
    const t = (esc && esc.tabla) || [];
    const txt = ((t[0] || []).join(' ') + ' ' + t.slice(1).map(f => Array.isArray(f) ? f[0] : '').join(' ') + ' ' + (esc && esc.periodo || '')).toLowerCase();
    const tip = montoTipico(esc), r = ref ? montoTipico(ref) : 0;
    if (!/hora|jornal|d[ií]a/.test(txt) && tip < 100000) return false;
    return !(r && tip < r * 0.5);
  };
  // Último mes que cubre una escala («2026-12»): por los encabezados de la tabla o por el período. Igual que _fin_escala de build.py.
  const finEscala = esc => {
    if (!esc) return '0000-00';
    const AB = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
    const ME = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
    const p2 = n => String(n).padStart(2, '0');
    const col = h => {
      h = String(h).toLowerCase(); let m;
      if ((m = h.match(/\b(\d{2})\/(\d{2})\/(\d{2})\b/)) && +m[2] >= 1 && +m[2] <= 12) return `20${m[3]}-${m[2]}`;
      if ((m = h.match(/\b(\d{1,2})\/(20\d{2})\b/)) && +m[1] >= 1 && +m[1] <= 12) return `${m[2]}-${p2(m[1])}`;
      for (let i = 0; i < 12; i++) {
        m = h.match(new RegExp(AB[i] + '[a-zé]*\\.?\\s*(?:de\\s*)?(?:y\\s*\\w+\\s*)?-?\\s*(20\\d{2}|\\d{2})\\b'));
        if (m) { const y = +m[1]; return `${y < 100 ? y + 2000 : y}-${p2(i + 1)}`; }
      }
      return null;
    };
    const out = ((esc.tabla || [])[0] || []).map(col).filter(Boolean);
    const per = String(esc.periodo || '').toLowerCase(), anios = per.match(/20\d{2}/g);
    const ms = ME.map((n, i) => [per.lastIndexOf(n), i]).filter(x => x[0] >= 0).sort((a, b) => a[0] - b[0]);
    if (anios && ms.length) out.push(`${anios[anios.length - 1]}-${p2(ms[ms.length - 1][1] + 1)}`);
    return out.sort().pop() || '0000-00';
  };
  const tablaOk = t => Array.isArray(t) && t.slice(1).filter(f => Array.isArray(f) && f.slice(1).some(x => /\d/.test(String(x)))).length >= 2;

  // ---------- cálculos puros (se exportan para probarlos) ----------
  function comercio({ basico, nr = 0, horas = 48, anios = 0, presentismo = true, nrAdicionales = false, osNr = true,
    faecys = 0.5, sindicato = 2, tope = 0 }) {
    if (!(basico > 0)) throw new Error('Elegí una categoría o cargá el sueldo básico.');
    if (!(horas > 0 && horas <= 48)) throw new Error('Las horas semanales tienen que estar entre 1 y 48.');
    if (anios < 0 || anios > 60) throw new Error('Revisá los años de antigüedad.');
    const prop = horas / 48;
    const b = r2(basico * prop), ant = r2(b * anios / 100), pres = presentismo ? r2((b + ant) / 12) : 0;
    const rem = r2(b + ant + pres);
    const nrB = r2(nr * prop), nrAnt = nrAdicionales ? r2(nrB * anios / 100) : 0, nrPres = nrAdicionales && presentismo ? r2((nrB + nrAnt) / 12) : 0;
    const nrTot = r2(nrB + nrAnt + nrPres);
    // la base máxima de aportes (tope) limita jubilación, PAMI y obra social; no limita FAECYS ni el aporte sindical
    const cap = b => tope > 0 ? Math.min(b, tope) : b;
    const topeAplicado = tope > 0 && (osNr ? rem + nrTot : rem) > tope;
    const desc = [
      { n: 'Jubilación (SIPA)', p: 11, base: cap(rem) },
      { n: 'Ley 19.032 (PAMI)', p: 3, base: cap(rem) },
      { n: 'Obra social', p: 3, base: cap(osNr ? rem + nrTot : rem) },
      { n: 'Aporte FAECYS (art. 100 CCT)', p: faecys, base: rem + nrTot },
      { n: 'Cuota o aporte sindical', p: sindicato, base: rem + nrTot },
    ].filter(d => d.p > 0).map(d => ({ ...d, monto: r2(d.base * d.p / 100) }));
    const totalDesc = r2(desc.reduce((s, d) => s + d.monto, 0));
    return { prop, b, ant, pres, rem, nrB, nrAnt, nrPres, nrTot, desc, totalDesc, topeAplicado, tope, bruto: r2(rem + nrTot), neto: r2(rem + nrTot - totalDesc) };
  }

  function casas({ mensual, hora, modo = 'mensual', horasMes = 0, anios = 0, zona = 0 }) {
    let base;
    if (modo === 'hora') {
      if (!(hora > 0)) throw new Error('Elegí una categoría o cargá el valor de la hora.');
      if (!(horasMes > 0 && horasMes <= 300)) throw new Error('Cargá las horas trabajadas en el mes.');
      base = r2(hora * horasMes);
    } else {
      if (!(mensual > 0)) throw new Error('Elegí una categoría o cargá el sueldo mensual.');
      base = r2(mensual);
    }
    if (anios < 0 || anios > 60) throw new Error('Revisá los años de antigüedad.');
    const ant = r2(base * anios / 100), zon = r2(base * (zona || 0) / 100);
    return { base, ant, zon, bruto: r2(base + ant + zon) };
  }
  window.RCSueldo = { comercio, casas, numero };

  // ---------- interfaz ----------
  const form = document.getElementById('calc-sueldo');
  if (!form) return;
  const tipo = form.dataset.calc;
  const E = window.RC_ESCALA || {};
  const salida = document.getElementById('resultado-sueldo'), err = document.getElementById('err-sueldo');
  const sel = form.categoria, aviso = document.getElementById('escala-origen');

  function filas() {
    const t = E.tabla || [];
    if (t.length < 2) return { cab: [], filas: [] };
    return { cab: t[0], filas: t.slice(1).filter(f => f[0]) };
  }
  function pintarCategorias() {
    const { cab, filas: fs } = filas();
    sel.innerHTML = fs.map((f, i) => `<option value="${i}">${esc(f[0])}</option>`).join('') + '<option value="otro">Otra / cargar el importe a mano</option>';
    aviso.innerHTML = fs.length ? `Escala cargada: <b>${esc(E.periodo || '')}</b>. <a href="escala-${esc(E.slug)}.html">Ver la escala completa</a>.`
      : `Todavía no hay una escala cargada en el portal: cargá el importe a mano. <a href="escala-${esc(E.slug || '')}.html">Ver la página del convenio</a>.`;
    if (!fs.length) sel.value = 'otro';
    completar();
  }
  function completar() {
    const { cab, filas: fs } = filas();
    const f = fs[Number(sel.value)];
    if (!f) return;
    if (tipo === 'comercio') {
      const ib = col(cab, h => h.includes('basic')), inr = col(cab, h => h === 'nr' || h.includes('no rem') || h.includes('suma'));
      form.basico.value = ib >= 0 ? f[ib] : (f[1] || '');
      form.nr.value = inr >= 0 ? f[inr] : '';
    } else {
      const sin = form.retiro.value === 'sin';
      const elegir = clave => col(cab, h => h.includes(clave) && (sin ? h.includes('sin') : h.includes('con')));
      let ih = elegir('hora'), im = elegir('mens');
      if (ih < 0) ih = col(cab, h => h.includes('hora'));
      if (im < 0) im = col(cab, h => h.includes('mens'));
      form.mensual.value = im >= 0 ? (f[im] || '') : '';
      form.hora.value = ih >= 0 ? (f[ih] || '') : '';
    }
  }
  sel.addEventListener('change', completar);
  if (form.retiro) form.retiro.addEventListener('change', completar);
  if (form.modo) form.modo.addEventListener('change', () => { form.querySelector('[data-hora]').hidden = form.modo.value !== 'hora'; });

  form.addEventListener('submit', ev => {
    ev.preventDefault(); err.textContent = '';
    try {
      const cat = sel.value === 'otro' ? 'Importe cargado a mano' : sel.options[sel.selectedIndex].text;
      if (tipo === 'comercio') {
        const r = comercio({ basico: numero(form.basico.value), nr: numero(form.nr.value), horas: numero(form.horas.value), anios: numero(form.anios.value),
          presentismo: form.presentismo.checked, nrAdicionales: form.nrAdic.checked, osNr: form.osNr.checked,
          faecys: numero(form.faecys.value), sindicato: numero(form.sindicato.value), tope: TOPE });
        const parcial = r.prop < 1 ? ` × ${numero(form.horas.value)} ÷ 48 horas` : '';
        const filasR = [['Sueldo básico' + (parcial ? ' (proporcional a la jornada)' : ''), r.b], ['Antigüedad (' + numero(form.anios.value) + '% del básico)', r.ant]];
        if (r.pres) filasR.push(['Presentismo (1/12 de básico + antigüedad)', r.pres]);
        filasR.push(['<b>Total remunerativo</b>', r.rem]);
        if (r.nrTot) { filasR.push(['Suma no remunerativa' + (parcial ? ' (proporcional)' : ''), r.nrB]); if (r.nrAnt) filasR.push(['Antigüedad sobre la suma NR', r.nrAnt]); if (r.nrPres) filasR.push(['Presentismo sobre la suma NR', r.nrPres]); }
        salida.innerHTML = `
          <div class="res-top"><div><span>Bruto</span><b>${fmt(r.bruto)}</b></div><div><span>Descuentos</span><b>− ${fmt(r.totalDesc)}</b></div><div class="neto"><span>Neto estimado</span><b>${fmt(r.neto)}</b></div></div>
          <h3>Detalle · ${esc(cat)}</h3>
          <table class="tabla-desc"><tbody>${filasR.map(f => `<tr><td>${f[0]}</td><td>${fmt(f[1])}</td></tr>`).join('')}</tbody></table>
          <table class="tabla-desc"><thead><tr><th>Descuento</th><th>%</th><th>Importe</th></tr></thead><tbody>
          ${r.desc.map(d => `<tr><td>${esc(d.n)}</td><td>${d.p}%</td><td>${fmt(d.monto)}</td></tr>`).join('')}
          <tr class="tot"><td>Total</td><td></td><td>${fmt(r.totalDesc)}</td></tr></tbody></table>
          ${r.topeAplicado ? `<p class="nota-chica">Se aplicó el tope de la base máxima de aportes (${fmt(r.tope)}) a jubilación, PAMI y obra social.</p>` : ''}
          <p class="nota-chica">No incluye horas extras, adicionales particulares (cajero, idioma, etc.), OSECAC, retención de Ganancias ni otros descuentos de la empresa.</p>`;
      } else {
        const r = casas({ mensual: numero(form.mensual.value), hora: numero(form.hora.value), modo: form.modo.value, horasMes: numero(form.horasMes.value),
          anios: numero(form.anios.value), zona: numero(form.zona.value) });
        const filasR = [[form.modo.value === 'hora' ? `Horas trabajadas (${numero(form.horasMes.value)} × ${fmt(numero(form.hora.value))})` : 'Sueldo mensual de la categoría', r.base],
          ['Antigüedad (' + numero(form.anios.value) + '%)', r.ant]];
        if (r.zon) filasR.push(['Zona desfavorable (' + numero(form.zona.value) + '%)', r.zon]);
        salida.innerHTML = `
          <div class="res-top uno"><div class="neto"><span>Sueldo bruto del mes</span><b>${fmt(r.bruto)}</b></div></div>
          <h3>Detalle · ${esc(cat)} · ${form.retiro.value === 'sin' ? 'sin retiro' : 'con retiro'}</h3>
          <table class="tabla-desc"><tbody>${filasR.map(f => `<tr><td>${f[0]}</td><td>${fmt(f[1])}</td></tr>`).join('')}
          <tr class="tot"><td>Total</td><td>${fmt(r.bruto)}</td></tr></tbody></table>
          <p class="nota-chica">Los aportes y contribuciones de casas particulares son importes fijos que dependen de las horas semanales trabajadas: se pagan con el formulario 102 de ARCA según la tabla vigente.</p>`;
      }
      salida.hidden = false;
      salida.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (e) { err.textContent = e.message; salida.hidden = true; }
  });

  let TOPE = 0;
  fetch('datos/datos-del-dia.json').then(r => r.json()).then(d => {
    const x = d['tope-aportes-base-maxima']; TOPE = (x && x.estructurado && x.estructurado.base_maxima) || 0;
  }).catch(() => {});
  pintarCategorias();
  // Si el administrador actualizó la escala después de la última publicación, se usa la más nueva.
  const cfg = window.RC_CONFIG || {};
  if (cfg.url && cfg.key && E.slug) {
    fetch(`${cfg.url}/rest/v1/convenios?select=escala&slug=eq.${encodeURIComponent(E.slug)}`, { headers: { apikey: cfg.key, Authorization: 'Bearer ' + cfg.key } })
      .then(r => r.ok ? r.json() : []).then(d => {
        const nueva = d && d[0] && d[0].escala;
        if (nueva && tablaOk(nueva.tabla) && escalaCreible(nueva, E) && (nueva.tabla || []).length * 2 > (E.tabla || []).length && finEscala(nueva) >= finEscala(E) && JSON.stringify(nueva.tabla) !== JSON.stringify(E.tabla)) { Object.assign(E, nueva); pintarCategorias(); }
      }).catch(() => {});
  }
})();
