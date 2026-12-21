/* 내과 비급여 시세 조회 위젯 — 4060 초심플 UI (2026-12-21 개편)
   의존성 없음, data/prices.json 만 읽는다.
   URL 파라미터로 초기 선택 지정 가능: widget.html?item=shingles&sido=서울&sgg=강남구 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var D = null;

  function won(n) { return Math.round(n).toLocaleString('ko-KR') + '원'; }
  function cleanNote(s) {
    return String(s || '').replace(/\(자동\s*fallback[^)]*\)/g, '').replace(/\s+/g, ' ').trim();
  }
  function opt(sel, value, text) {
    var o = document.createElement('option');
    o.value = value; o.textContent = text; sel.appendChild(o);
  }
  function fill(sel, rows, first) {
    sel.innerHTML = '';
    if (first) opt(sel, '', first);
    rows.forEach(function (r) { opt(sel, r[0], r[1]); });
  }

  /* iframe 높이 자동 조절: 부모 페이지로 {type:'hira-widget-height', height} 전송 */
  var lastH = 0;
  function postHeight() {
    var app = $('app');
    if (!app) return;
    var h = Math.ceil(app.getBoundingClientRect().bottom + (window.scrollY || 0)) + 4;
    if (h === lastH) return;
    lastH = h;
    if (window.parent !== window) {
      window.parent.postMessage({ type: 'hira-widget-height', height: h }, '*');
    }
  }

  function current() {
    var iid = $('item').value, sido = $('sido').value, sgg = $('sgg').value;
    var reg = D.regions[iid] || {};
    if (sido && reg[sido]) {
      if (sgg && reg[sido].sgg[sgg]) return { s: reg[sido].sgg[sgg], label: sido + ' ' + sgg };
      return { s: reg[sido].all, label: sido + ' 전체' };
    }
    return { s: D.national[iid], label: '전국' };
  }

  function render() {
    var iid = $('item').value;
    var item = D.items.filter(function (x) { return x.id === iid; })[0];
    var c = current(), nat = D.national[iid];
    var min = c.s[0], avg = c.s[1], max = c.s[2], n = c.s[3];

    $('region').textContent = c.label + ' · ' + item.name;
    $('avg').textContent = won(avg);
    $('avg2').textContent = won(avg);
    $('min').textContent = won(min);
    $('max').textContent = won(max);
    $('unit').textContent = item.unit ? '※ ' + item.unit : '';

    var lineEl = $('line');
    if (c.s === nat) {
      lineEl.textContent = '전국 평균과 같은 가격이에요.';
    } else {
      var pct = (avg - nat[1]) / nat[1] * 100, r = Math.round(pct * 10) / 10;
      if (r === 0) lineEl.textContent = '전국 평균과 같은 가격이에요.';
      else lineEl.textContent = '전국 평균보다 ' + Math.abs(r).toFixed(1) + '% ' + (r > 0 ? '비싸요.' : '싸요.');
    }

    var ne = $('n');
    if (n == null || n === 0) {
      ne.hidden = true;
    } else {
      ne.hidden = false;
      ne.textContent = '조사한 병원 ' + n.toLocaleString('ko-KR') + '곳' + (n < 3 ? ' · 적어서 참고용으로만 보세요' : '');
    }
    postHeight();
  }

  function onItem() { onSido(); }
  function onSido() {
    var iid = $('item').value, sido = $('sido').value;
    var sgg = $('sgg'), g = ((D.regions[iid] || {})[sido] || {}).sgg || {};
    var names = Object.keys(g).sort(function (a, b) { return a.localeCompare(b, 'ko'); });
    fill(sgg, names.map(function (x) { return [x, x]; }), sido ? '전체' : '전체 (시/도 먼저 선택)');
    sgg.disabled = !sido || !names.length;
    render();
  }

  function init(data) {
    D = data;
    var m = D.meta;
    fill($('item'), D.items.map(function (x) { return [x.id, x.name]; }));
    $('asof').textContent = m.base_date;
    $('source').textContent = m.source_label;
    $('note').textContent = cleanNote(m.note);
    $('sample-banner').hidden = !m.is_sample;

    function sidoList() {
      var reg = D.regions[$('item').value] || {};
      return D.sido_order.filter(function (s) { return reg[s]; }).map(function (s) { return [s, s]; });
    }
    function refillSido() {
      var keep = $('sido').value;
      fill($('sido'), sidoList(), '전국 전체');
      if (keep && D.regions[$('item').value][keep]) $('sido').value = keep;
    }
    $('item').addEventListener('change', function () { refillSido(); onItem(); });
    $('sido').addEventListener('change', onSido);
    $('sgg').addEventListener('change', render);

    var q = new URLSearchParams(location.search);
    if (q.get('item') && D.items.some(function (x) { return x.id === q.get('item'); })) $('item').value = q.get('item');
    refillSido();
    if (q.get('sido')) $('sido').value = q.get('sido');
    onSido();
    if (q.get('sgg') && !$('sgg').disabled) { $('sgg').value = q.get('sgg'); render(); }

    if (window.ResizeObserver) new ResizeObserver(postHeight).observe($('app'));
    window.addEventListener('resize', postHeight);
    window.addEventListener('load', postHeight);
    postHeight();
  }

  fetch('data/prices.json', { cache: 'no-cache' })
    .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(init)
    .catch(function () {
      $('region').className = 'w-hero-label';
      $('region').textContent = '가격 정보를 불러오지 못했어요';
      $('line').textContent = '잠시 후 다시 열어 보세요.';
      postHeight();
    });
})();
