/* =====================================================================
 * HAN SECTOR LOG · 섹터 등락 이유 기록기 — front-end (vanilla JS)
 * data/sectors.json  : latest close grid (1D / 5D / YTD / spark / reason)
 * data/history.json  : permanent daily log (deduped date+ticker)
 * 내 메모는 localStorage(hsl.notes.v1)에만 저장 + JSON 내보내기/가져오기
 * ===================================================================== */
(function () {
  'use strict';

  var NOTES_KEY = 'hsl.notes.v1';
  var PAGE_SIZE = 30;
  var WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'];

  var state = {
    sectorsDoc: null,
    historyDoc: null,
    entries: [],
    gridFilter: 'all',
    tl: { sector: 'all', dir: 'all', q: '', limit: PAGE_SIZE },
    notes: loadNotes()
  };

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function clip(s, n) {
    s = String(s == null ? '' : s);
    return s.length <= n ? s : s.slice(0, n - 1).trim() + '…';
  }

  /* ───────────── formatting ───────────── */
  function dirClass(v) {
    if (v == null || isNaN(v)) return 'flat';
    if (v > 0.004) return 'up';
    if (v < -0.004) return 'down';
    return 'flat';
  }
  function fmtPct(v, arrow) {
    if (v == null || isNaN(v)) return '—';
    var n = Number(v);
    var sign = n > 0 ? '+' : (n < 0 ? '-' : '');
    var a = '';
    if (arrow !== false) a = n > 0.004 ? '▲ ' : (n < -0.004 ? '▼ ' : '');
    return a + sign + Math.abs(n).toFixed(2) + '%';
  }
  function fmtNum(v) {
    if (v == null || isNaN(v)) return '—';
    return Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function weekdayOf(dateStr) {
    var p = String(dateStr).split('-');
    if (p.length !== 3) return '';
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    return WEEKDAYS[d.getDay()] || '';
  }
  function catClass(cat) {
    switch (cat) {
      case '실적/가이던스': return 'cat-earn';
      case '금리/연준': return 'cat-rate';
      case '정책/관세': return 'cat-policy';
      case '신약/임상': return 'cat-bio';
      case '수급/차익실현': return 'cat-flow';
      case '가격 변동 기록': return 'cat-price';
      default: return 'cat-other';
    }
  }
  function keyOf(e) { return e.date + '|' + e.ticker; }

  /* ───────────── notes (localStorage) ───────────── */
  function loadNotes() {
    try {
      var raw = window.localStorage.getItem(NOTES_KEY);
      var obj = raw ? JSON.parse(raw) : {};
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) return obj;
    } catch (err) { /* storage unavailable → memory only */ }
    return {};
  }
  function saveNotes() {
    try {
      window.localStorage.setItem(NOTES_KEY, JSON.stringify(state.notes));
      return true;
    } catch (err) {
      toast('브라우저 저장 공간을 쓸 수 없어요', true);
      return false;
    }
  }

  var toastTimer = null;
  function toast(msg, isErr) {
    var el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.toggle('err', !!isErr);
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('show'); }, 2400);
  }

  /* ───────────── sparkline ───────────── */
  function sparkSvg(vals, cls, ticker) {
    if (!vals || vals.length < 2) return '';
    var w = 200, h = 40, pad = 4;
    var min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
    var span = (max - min) || 1;
    var pts = vals.map(function (v, i) {
      var x = pad + (i * (w - pad * 2)) / (vals.length - 1);
      var y = h - pad - ((v - min) / span) * (h - pad * 2);
      return [x, y];
    });
    var line = pts.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ');
    var area = 'M' + pts[0][0].toFixed(1) + ',' + h + ' L' + pts.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' L') +
      ' L' + pts[pts.length - 1][0].toFixed(1) + ',' + h + ' Z';
    var stroke = cls === 'up' ? 'var(--emerald)' : (cls === 'down' ? 'var(--red)' : 'var(--text-3)');
    var gid = 'sg-' + ticker;
    return '<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none" role="img" aria-label="' + esc(ticker) + ' 최근 ' + vals.length + '거래일 종가 추이">' +
      '<defs><linearGradient id="' + gid + '" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + stroke + '" stop-opacity="0.26"/>' +
      '<stop offset="100%" stop-color="' + stroke + '" stop-opacity="0"/>' +
      '</linearGradient></defs>' +
      '<path d="' + area + '" fill="url(#' + gid + ')"/>' +
      '<polyline points="' + line + '" fill="none" stroke="' + stroke + '" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>' +
      '</svg>';
  }

  /* ───────────── hero ───────────── */
  function sectorByTicker(tk) {
    if (!state.sectorsDoc) return null;
    var arr = state.sectorsDoc.sectors || [];
    for (var i = 0; i < arr.length; i++) if (arr[i].ticker === tk) return arr[i];
    return null;
  }

  function renderHero() {
    var doc = state.sectorsDoc;
    var hist = state.historyDoc || { entries: [], stats: {} };
    var entries = hist.entries || [];

    $('#heroDate').textContent = doc.as_of_kr || doc.as_of || '—';
    $('#heroDateSub').textContent = '미장 마감 종가 · 업데이트 ' + (doc.generated_at_kr || doc.generated_at || '—');

    var top = doc.top, bottom = doc.bottom;
    var topSec = top ? sectorByTicker(top.ticker) : null;
    var botSec = bottom ? sectorByTicker(bottom.ticker) : null;

    if (top) {
      $('#heroTop').innerHTML = '<span class="hero-move-name">' + esc(top.name) + '</span>' +
        '<span class="hero-move-tick num">' + esc(top.ticker) + '</span>' +
        '<span class="hero-move-pct num ' + dirClass(top.chg1d) + '">' + esc(fmtPct(top.chg1d)) + '</span>';
      $('#heroTopSub').innerHTML = topSec
        ? '<span class="cat ' + catClass(topSec.category) + '">' + esc(topSec.category) + '</span>' + esc(clip(topSec.reason, 60))
        : '';
    }
    if (bottom) {
      $('#heroBottom').innerHTML = '<span class="hero-move-name">' + esc(bottom.name) + '</span>' +
        '<span class="hero-move-tick num">' + esc(bottom.ticker) + '</span>' +
        '<span class="hero-move-pct num ' + dirClass(bottom.chg1d) + '">' + esc(fmtPct(bottom.chg1d)) + '</span>';
      $('#heroBottomSub').innerHTML = botSec
        ? '<span class="cat ' + catClass(botSec.category) + '">' + esc(botSec.category) + '</span>' + esc(clip(botSec.reason, 60))
        : '';
    }

    var total = entries.length;
    var days = {};
    var withSrc = 0, todayCount = 0;
    entries.forEach(function (e) {
      days[e.date] = 1;
      if (e.sources && e.sources.length) withSrc++;
      if (e.date === doc.as_of) todayCount++;
    });
    $('#heroTotal').textContent = String(total);
    $('#heroLogSub').textContent = '기록 ' + Object.keys(days).length + '일 · 오늘 기록 ' + todayCount + '건 · 이유 수집 ' + withSrc + '건';
  }

  /* ───────────── sector grid ───────────── */
  function cardHtml(s) {
    var thr = (state.sectorsDoc && state.sectorsDoc.threshold_pct) || 1.5;
    var cls = dirClass(s.chg1d);
    var big = s.chg1d != null && Math.abs(s.chg1d) >= thr;
    return '<article class="scard is-' + cls + (big ? ' is-big' : '') + '" data-ticker="' + esc(s.ticker) + '">' +
      '<div class="scard-top">' +
        '<div class="scard-name"><span class="scard-title">' + esc(s.name) + '</span><span class="scard-sub">' + esc(s.sub) + '</span></div>' +
        '<span class="ticker">' + esc(s.ticker) + '</span>' +
      '</div>' +
      '<div class="scard-move">' +
        '<span class="scard-pct num ' + cls + '">' + esc(fmtPct(s.chg1d)) + '</span>' +
        '<span class="scard-last num">' + esc(fmtNum(s.last)) + '</span>' +
      '</div>' +
      '<div class="scard-stats">' +
        '<span>5D<b class="num ' + dirClass(s.chg5d) + '">' + esc(fmtPct(s.chg5d, false)) + '</b></span>' +
        '<span>YTD<b class="num ' + dirClass(s.ytd) + '">' + esc(fmtPct(s.ytd, false)) + '</b></span>' +
        (big ? '<span class="sig-badge">큰 변동 ±' + thr + '%↑</span>' : '') +
      '</div>' +
      '<div class="spark">' + sparkSvg(s.spark, cls, s.ticker) + '</div>' +
      '<button class="reason-badge" type="button" data-jump="' + esc(s.ticker) + '" aria-label="' + esc(s.name) + ' 이유 타임라인으로 이동">' +
        '<span class="cat ' + catClass(s.category) + '">' + esc(s.category) + '</span>' +
        '<span class="reason-text">' + esc(s.reason) + '</span>' +
      '</button>' +
    '</article>';
  }

  function renderGrid() {
    var doc = state.sectorsDoc;
    if (!doc) return;
    var thr = doc.threshold_pct || 1.5;
    var list = (doc.sectors || []).filter(function (s) {
      if (state.gridFilter === 'up') return s.chg1d > 0.004;
      if (state.gridFilter === 'down') return s.chg1d < -0.004;
      if (state.gridFilter === 'big') return s.chg1d != null && Math.abs(s.chg1d) >= thr;
      return true;
    });
    var grid = $('#sectorGrid');
    grid.innerHTML = list.map(cardHtml).join('');
    grid.hidden = list.length === 0;
    $('#gridEmpty').hidden = list.length !== 0;
  }

  /* ───────────── timeline ───────────── */
  function sortEntries(a, b) {
    if (a.date !== b.date) return a.date < b.date ? 1 : -1;
    var sa = a.significant ? 1 : 0, sb = b.significant ? 1 : 0;
    if (sa !== sb) return sb - sa;
    return Math.abs(b.chg1d || 0) - Math.abs(a.chg1d || 0);
  }

  function filteredEntries() {
    var q = state.tl.q.trim().toLowerCase();
    return state.entries.filter(function (e) {
      if (state.tl.sector !== 'all' && e.ticker !== state.tl.sector) return false;
      if (state.tl.dir === 'up' && !(e.chg1d > 0.004)) return false;
      if (state.tl.dir === 'down' && !(e.chg1d < -0.004)) return false;
      if (q) {
        var hay = [e.sector, e.ticker, e.category, e.reason, e.date, state.notes[keyOf(e)] || ''];
        (e.sources || []).forEach(function (s) { hay.push(s.title || '', s.publisher || ''); });
        if (hay.join(' ').toLowerCase().indexOf(q) === -1) return false;
      }
      return true;
    });
  }

  function itemHtml(e) {
    var k = keyOf(e);
    var note = state.notes[k] || '';
    var cls = dirClass(e.chg1d);
    var priceOnly = !e.sources || e.sources.length === 0;
    var sources = (e.sources || []).map(function (s) {
      return '<a class="src-link" href="' + esc(s.url) + '" target="_blank" rel="noopener noreferrer">' +
        '<span class="src-pub">' + esc(s.publisher || '뉴스') + '</span>' +
        '<span class="src-title">' + esc(s.title) + '</span>' +
        '<span class="src-arrow" aria-hidden="true">↗</span></a>';
    }).join('');
    return '<article class="tl-item' + (priceOnly ? ' is-priceonly' : '') + '" data-key="' + esc(k) + '" data-ticker="' + esc(e.ticker) + '">' +
      '<div class="tl-item-head">' +
        '<div class="tl-item-left">' +
          '<span class="tl-sector">' + esc(e.sector) + '</span>' +
          '<span class="ticker">' + esc(e.ticker) + '</span>' +
          '<span class="tl-chg num ' + cls + '">' + esc(fmtPct(e.chg1d)) + '</span>' +
        '</div>' +
        '<div class="tl-item-right">' +
          (e.significant ? '<span class="tl-sig">큰 변동</span>' : '') +
          '<span class="cat ' + catClass(e.category) + '">' + esc(e.category) + '</span>' +
          '<button class="note-btn' + (note ? ' has-note' : '') + '" type="button" data-note-toggle>' + (note ? '내 메모 ●' : '내 메모') + '</button>' +
        '</div>' +
      '</div>' +
      '<p class="tl-reason">' + esc(e.reason) + '</p>' +
      (sources ? '<div class="tl-sources">' + sources + '</div>' : '') +
      '<div class="tl-note-view"' + (note ? '' : ' hidden') + '>' + esc(note) + '</div>' +
      '<div class="tl-note-edit" hidden>' +
        '<textarea maxlength="1000" aria-label="내 메모" placeholder="이 등락에 대한 내 가설·복기 메모 (이 브라우저에만 저장)">' + esc(note) + '</textarea>' +
        '<div class="note-actions">' +
          '<button class="btn btn-primary btn-sm" type="button" data-note-save>저장</button>' +
          '<button class="btn btn-ghost btn-sm" type="button" data-note-cancel>취소</button>' +
          (note ? '<button class="btn btn-danger-ghost btn-sm" type="button" data-note-delete>삭제</button>' : '') +
        '</div>' +
      '</div>' +
    '</article>';
  }

  function renderTimeline() {
    var all = state.entries;
    var list = filteredEntries();
    var shown = list.slice(0, state.tl.limit);
    var listEl = $('#timeline');

    if (!shown.length) {
      listEl.innerHTML = '';
      $('#tlEmpty').hidden = false;
      $('#tlMore').hidden = true;
    } else {
      $('#tlEmpty').hidden = true;
      var byDate = {};
      var order = [];
      shown.forEach(function (e) {
        if (!byDate[e.date]) { byDate[e.date] = []; order.push(e.date); }
        byDate[e.date].push(e);
      });
      listEl.innerHTML = order.map(function (d) {
        var items = byDate[d];
        var withSrc = items.filter(function (e) { return e.sources && e.sources.length; }).length;
        return '<div class="tl-day" data-date="' + esc(d) + '">' +
          '<div class="tl-day-head">' +
            '<span class="tl-date num">' + esc(d) + ' (' + weekdayOf(d) + ')</span>' +
            '<span class="tl-day-meta">' + items.length + '건' + (withSrc ? ' · 이유 ' + withSrc + '건' : ' · 이유 미수집') + '</span>' +
          '</div>' +
          '<div class="tl-day-items">' + items.map(itemHtml).join('') + '</div>' +
        '</div>';
      }).join('');
      $('#tlMore').hidden = list.length <= shown.length;
      $('#tlMore').textContent = '더 보기 (' + shown.length + ' / ' + list.length + ')';
    }

    var withSrcAll = all.filter(function (e) { return e.sources && e.sources.length; }).length;
    var days = {};
    all.forEach(function (e) { days[e.date] = 1; });
    $('#tlSummary').innerHTML = '표시 <b>' + shown.length + '</b>건 / 필터 결과 <b>' + list.length + '</b>건 / 전체 <b>' + all.length + '</b>건 · 기록 <b>' + Object.keys(days).length + '</b>일 · 뉴스 이유 수집 <b>' + withSrcAll + '</b>건';
  }

  function populateSectorSelect() {
    var sel = $('#tlSector');
    var doc = state.sectorsDoc;
    var opts = ['<option value="all">전체 섹터</option>'];
    (doc.sectors || []).forEach(function (s) {
      opts.push('<option value="' + esc(s.ticker) + '">' + esc(s.name) + ' (' + esc(s.ticker) + ')</option>');
    });
    sel.innerHTML = opts.join('');
    sel.value = state.tl.sector;
  }

  function resetLimit() { state.tl.limit = PAGE_SIZE; }

  /* ───────────── notes export / import ───────────── */
  function exportNotes() {
    var payload = {
      app: 'han-sector-log',
      schema: 'notes@1',
      exported_at: new Date().toISOString(),
      notes: state.notes
    };
    var blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = 'han-sector-log-notes-' + new Date().toISOString().slice(0, 10) + '.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    toast('메모 ' + Object.keys(state.notes).length + '건 내보내기 완료');
  }

  function importNotesText(text) {
    var obj;
    try { obj = JSON.parse(text); } catch (err) { toast('JSON 파일을 읽지 못했어요', true); return false; }
    var notes = (obj && typeof obj === 'object' && obj.notes && typeof obj.notes === 'object') ? obj.notes : obj;
    if (!notes || typeof notes !== 'object' || Array.isArray(notes)) { toast('메모 파일 형식이 아니에요', true); return false; }
    var n = 0;
    Object.keys(notes).forEach(function (k) {
      var v = notes[k];
      if (typeof v === 'string' && v.trim() && /^\d{4}-\d{2}-\d{2}\|/.test(k)) {
        state.notes[k] = v.trim().slice(0, 2000);
        n++;
      }
    });
    if (n) saveNotes();
    renderTimeline();
    toast(n ? '메모 ' + n + '건을 가져왔어요' : '가져올 메모가 없어요', !n);
    return n > 0;
  }

  /* ───────────── events ───────────── */
  function bindEvents() {
    $('#gridChips').addEventListener('click', function (ev) {
      var btn = ev.target.closest('[data-filter]');
      if (!btn) return;
      state.gridFilter = btn.getAttribute('data-filter');
      $all('#gridChips .chip').forEach(function (c) {
        var on = c === btn;
        c.classList.toggle('active', on);
        c.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      renderGrid();
    });

    $('#sectorGrid').addEventListener('click', function (ev) {
      var btn = ev.target.closest('[data-jump]');
      if (!btn) return;
      var tk = btn.getAttribute('data-jump');
      state.tl.sector = tk;
      state.tl.dir = 'all';
      state.tl.q = '';
      resetLimit();
      $('#tlSector').value = tk;
      $('#tlSearch').value = '';
      $all('#tlDirChips .chip').forEach(function (c) {
        var on = c.getAttribute('data-dir') === 'all';
        c.classList.toggle('active', on);
        c.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      renderTimeline();
      var sec = $('#timelineSec');
      if (sec && sec.scrollIntoView) sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
      var first = $('#timeline .tl-item');
      if (first) first.classList.add('flash');
    });

    $('#tlSector').addEventListener('change', function (ev) {
      state.tl.sector = ev.target.value;
      resetLimit();
      renderTimeline();
    });

    $('#tlDirChips').addEventListener('click', function (ev) {
      var btn = ev.target.closest('[data-dir]');
      if (!btn) return;
      state.tl.dir = btn.getAttribute('data-dir');
      $all('#tlDirChips .chip').forEach(function (c) {
        var on = c === btn;
        c.classList.toggle('active', on);
        c.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      resetLimit();
      renderTimeline();
    });

    $('#tlSearch').addEventListener('input', function (ev) {
      state.tl.q = ev.target.value;
      resetLimit();
      renderTimeline();
    });

    $('#tlMore').addEventListener('click', function () {
      state.tl.limit += PAGE_SIZE;
      renderTimeline();
    });

    $('#timeline').addEventListener('click', function (ev) {
      var item = ev.target.closest('.tl-item');
      if (!item) return;
      var k = item.getAttribute('data-key');
      var edit = item.querySelector('.tl-note-edit');
      var view = item.querySelector('.tl-note-view');
      var ta = item.querySelector('textarea');

      if (ev.target.closest('[data-note-toggle]')) {
        if (!edit) return;
        var open = edit.hidden;
        edit.hidden = !open;
        if (open && ta) { ta.focus(); }
        return;
      }
      if (ev.target.closest('[data-note-cancel]')) {
        if (edit) edit.hidden = true;
        if (ta) ta.value = state.notes[k] || '';
        return;
      }
      if (ev.target.closest('[data-note-delete]')) {
        delete state.notes[k];
        saveNotes();
        renderTimeline();
        toast('메모를 삭제했어요');
        return;
      }
      if (ev.target.closest('[data-note-save]')) {
        var val = ta ? ta.value.trim().slice(0, 1000) : '';
        if (val) state.notes[k] = val; else delete state.notes[k];
        saveNotes();
        renderTimeline();
        toast(val ? '메모를 저장했어요' : '빈 메모는 저장하지 않았어요');
        return;
      }
    });

    $('#exportNotes').addEventListener('click', exportNotes);
    $('#importNotes').addEventListener('click', function () { $('#importNotesFile').click(); });
    $('#importNotesFile').addEventListener('change', function (ev) {
      var file = ev.target.files && ev.target.files[0];
      if (!file) return;
      var reader = new FileReader();
      reader.onload = function () {
        importNotesText(String(reader.result || ''));
        ev.target.value = '';
      };
      reader.readAsText(file);
    });

    $('#retryLoad').addEventListener('click', loadAll);
  }

  /* ───────────── load ───────────── */
  function loadAll() {
    var bust = '?t=' + Date.now();
    $('#loadError').hidden = true;
    return Promise.all([
      fetch('data/sectors.json' + bust, { cache: 'no-store' }),
      fetch('data/history.json' + bust, { cache: 'no-store' })
    ]).then(function (res) {
      if (!res[0].ok || !res[1].ok) throw new Error('HTTP ' + res[0].status + '/' + res[1].status);
      return Promise.all([res[0].json(), res[1].json()]);
    }).then(function (docs) {
      state.sectorsDoc = docs[0];
      state.historyDoc = docs[1];
      state.entries = (docs[1].entries || []).slice().sort(sortEntries);
      populateSectorSelect();
      renderHero();
      renderGrid();
      renderTimeline();
      $('#footUpdated').textContent = '· 최종 갱신 ' + (docs[0].generated_at_kr || docs[0].generated_at || '—');
    }).catch(function () {
      $('#loadError').hidden = false;
    });
  }

  // expose a tiny read-only hook for automated checks
  window.__hsl = {
    state: state,
    filteredCount: function () { return filteredEntries().length; }
  };

  bindEvents();
  loadAll();
})();
