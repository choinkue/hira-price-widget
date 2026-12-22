/* 내과 비급여 시세 조회 위젯 — 친근·실용·재방문 UX (2026-12-22 리뉴얼)
   의존성 없음, data/prices.json 만 읽는다.
   URL 파라미터로 초기 선택 지정 가능: widget.html?item=shingles&sido=서울&sgg=강남구
   직전 선택은 이 브라우저에만 저장(localStorage)되고, URL 파라미터가 있으면 그 값을 우선한다. */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var D = null;
  var STORE_KEY = 'hira-price-widget:v2';
  var hydrated = false;
  var copyTimer = null;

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
  function baseLabel(s) {
    var p = String(s || '').split('-');
    return (p.length >= 2) ? p[0] + '년 ' + Number(p[1]) + '월' : String(s || '');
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

  /* ---------- 저장/복원 (이 기기 브라우저에만) ---------- */
  function persist() {
    if (!hydrated) return;
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify({
        item: $('item').value, sido: $('sido').value, sgg: $('sgg').value
      }));
    } catch (e) { /* ignore */ }
  }
  function readSaved() {
    try {
      var s = JSON.parse(localStorage.getItem(STORE_KEY) || 'null');
      return (s && typeof s === 'object') ? s : null;
    } catch (e) { return null; }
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
    var pct = (avg - nat[1]) / nat[1] * 100;
    var r = Math.round(pct * 10) / 10;
    if (c.s === nat) {
      lineEl.textContent = '전국 평균과 같은 가격이에요.';
    } else if (r === 0) {
      lineEl.textContent = '전국 평균과 같은 가격이에요.';
    } else {
      lineEl.textContent = '전국 평균보다 ' + Math.abs(r).toFixed(1) + '% ' + (r > 0 ? '비싸요.' : '싸요.');
    }

    var ne = $('n');
    if (n == null || n === 0) {
      ne.hidden = true;
    } else {
      ne.hidden = false;
      ne.textContent = '조사한 병원 ' + n.toLocaleString('ko-KR') + '곳' + (n < 3 ? ' · 적어서 참고용으로만 보세요' : '');
    }

    /* 가격 범위 막대: 이 지역 최저~최고 안에 평균(핀)과 전국 평균(선)을 표시 */
    var rangeEl = $('range');
    if (rangeEl) {
      rangeEl.hidden = false;
      var lo = Math.min(min, nat[1]);
      var hi = Math.max(max, nat[1]);
      var pos = function (v) {
        if (!(hi > lo)) return 50;
        return Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
      };
      var bMin = pos(min), bMax = pos(max);
      var band = $('range-band');
      band.style.left = bMin.toFixed(2) + '%';
      band.style.width = Math.max(0, bMax - bMin).toFixed(2) + '%';
      $('range-avg').style.left = pos(avg).toFixed(2) + '%';
      $('range-nat').style.left = pos(nat[1]).toFixed(2) + '%';
      $('range-min').textContent = '가장 싼 곳 ' + won(min);
      $('range-max').textContent = '가장 비싼 곳 ' + won(max);
    }

    /* 그래서 지금 뭐 하면 되나요? */
    var actionEl = $('action');
    if (actionEl) {
      var advice;
      if (c.s === nat || r === 0) {
        advice = '우리 동네 가격이 궁금하면 위에서 시·도를 골라 보세요. 진료 전에 병원에 전화해 실제 가격을 꼭 확인하세요.';
      } else if (r > 0) {
        advice = '우리 지역 평균이 전국 평균보다 비싸요. 다른 병원이나 옆 지역과 비교해 보고, 진료 전에 전화로 실제 가격을 확인하세요.';
      } else {
        advice = '우리 지역 평균이 전국 평균보다 싸요. 병원마다 다르니 진료 전에 전화로 확인하고, 영수증은 실손보험 청구에 챙겨 두세요.';
      }
      if (n != null && n > 0 && n < 3) advice = '조사한 병원이 적어 참고용으로만 봐 주세요. ' + advice;
      actionEl.textContent = advice;
    }

    /* 생활 예시 칩 활성 표시 */
    var pbtns = document.querySelectorAll('[data-preset]');
    for (var i = 0; i < pbtns.length; i++) {
      var ok = pbtns[i].getAttribute('data-preset') === iid &&
        pbtns[i].getAttribute('data-sido') === $('sido').value &&
        pbtns[i].getAttribute('data-sgg') === $('sgg').value;
      pbtns[i].classList.toggle('is-on', ok);
    }

    persist();
    postHeight();
  }

  /* ---------- 가족 공유용 3줄 요약 ---------- */
  function summaryText() {
    if (!D) return '';
    var iid = $('item').value;
    var item = D.items.filter(function (x) { return x.id === iid; })[0];
    if (!item) return '';
    var c = current();
    return [
      '내과 비급여 시세 조회 결과',
      c.label + ' · ' + item.name + ': 평균 ' + won(c.s[1]) + ' (최저 ' + won(c.s[0]) + ' ~ 최고 ' + won(c.s[2]) + ')',
      '(' + baseLabel(D.meta.base_date) + ' 심평원 신고가 기준 · 병원마다 다름)'
    ].join('\n');
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copySummary() {
    var text = summaryText();
    var fb = $('copy-feedback');
    if (!fb) return;
    var done = function (ok) {
      fb.textContent = ok
        ? '복사됐어요! 카카오톡·문자에 붙여넣어 가족에게 보내세요.'
        : '복사가 안 됐어요. 결과를 길게 눌러 직접 복사해 주세요.';
      if (copyTimer) clearTimeout(copyTimer);
      copyTimer = setTimeout(function () { fb.textContent = ''; }, 3500);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { done(true); }).catch(function () { done(fallbackCopy(text)); });
    } else {
      done(fallbackCopy(text));
    }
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

    /* URL 파라미터가 있으면 그 값을, 없으면 직전에 본 값을 복원 */
    var q = new URLSearchParams(location.search);
    var hasUrl = q.has('item') || q.has('sido') || q.has('sgg');
    var saved = hasUrl ? null : readSaved();

    if (saved && saved.item && D.items.some(function (x) { return x.id === saved.item; })) {
      $('item').value = saved.item;
    } else if (q.get('item') && D.items.some(function (x) { return x.id === q.get('item'); })) {
      $('item').value = q.get('item');
    }
    refillSido();
    var wantSido = saved ? saved.sido : q.get('sido');
    if (wantSido && D.regions[$('item').value][wantSido]) $('sido').value = wantSido;
    onSido();
    var wantSgg = saved ? saved.sgg : q.get('sgg');
    if (wantSgg && !$('sgg').disabled) {
      var reg = D.regions[$('item').value][$('sido').value];
      if (reg && reg.sgg && reg.sgg[wantSgg]) { $('sgg').value = wantSgg; render(); }
    }

    /* 생활 예시 칩 */
    var pbtns = document.querySelectorAll('[data-preset]');
    for (var i = 0; i < pbtns.length; i++) {
      pbtns[i].addEventListener('click', function () {
        var iid = this.getAttribute('data-preset');
        if (!D.items.some(function (x) { return x.id === iid; })) return;
        $('item').value = iid;
        refillSido();
        var sd = this.getAttribute('data-sido') || '';
        $('sido').value = (sd && D.regions[iid][sd]) ? sd : '';
        onSido();
        var sg = this.getAttribute('data-sgg') || '';
        if (sg && !$('sgg').disabled) {
          var reg = D.regions[iid][$('sido').value];
          if (reg && reg.sgg && reg.sgg[sg]) { $('sgg').value = sg; render(); }
        }
      });
    }

    /* 새로 입력: 첫 화면 상태로 되돌리고 저장값을 지움 */
    var resetBtn = $('reset');
    if (resetBtn) {
      resetBtn.addEventListener('click', function () {
        $('item').value = D.items[0].id;
        refillSido();
        $('sido').value = '';
        onSido();
        try { localStorage.removeItem(STORE_KEY); } catch (e) { /* ignore */ }
        var fb = $('copy-feedback');
        if (fb) fb.textContent = '';
      });
    }

    var copyBtn = $('copy');
    if (copyBtn) copyBtn.addEventListener('click', copySummary);

    hydrated = true;
    persist();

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
