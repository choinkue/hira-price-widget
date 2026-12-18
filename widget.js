/* 내과 비급여 시세 조회 위젯 — 의존성 없음, data/prices.json 만 읽는다.
   URL 파라미터로 초기 선택 지정 가능: widget.html?item=shingles&sido=서울&sgg=강남구 */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var D = null;

  function won(n) { return n.toLocaleString('ko-KR') + '원'; }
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
    var h = Math.ceil($('app').getBoundingClientRect().height) + 4;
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

    $('region').textContent = item.name + ' · ' + c.label;
    $('avg').textContent = won(avg);
    $('avg2').textContent = won(avg);
    $('min').textContent = won(min);
    $('max').textContent = won(max);
    $('unit').textContent = '※ ' + item.unit;

    var d = $('diff');
    if (c.s === nat) {
      d.className = 'badge eq'; d.textContent = '전국 평균 기준';
    } else {
      var pct = (avg - nat[1]) / nat[1] * 100, r = Math.round(pct * 10) / 10;
      if (r === 0) { d.className = 'badge eq'; d.textContent = '전국 평균과 동일'; }
      else {
        d.className = 'badge ' + (r > 0 ? 'up' : 'down');
        d.textContent = '전국 평균 대비 ' + (r > 0 ? '▲ +' : '▼ ') + r.toFixed(1) + '%';
      }
    }

    // 범위 막대: 선택 지역 최저~최고 구간 + 평균 마커 + 전국 평균 눈금
    var lo = Math.min(min, nat[1]), hi = Math.max(max, nat[1]), w = (hi - lo) || 1;
    var pos = function (v) { return ((v - lo) / w * 100).toFixed(2) + '%'; };
    $('span').style.left = pos(min);
    $('span').style.width = ((max - min) / w * 100).toFixed(2) + '%';
    $('mka').style.left = pos(avg);
    $('mkn').style.left = pos(nat[1]);

    var ne = $('n');
    if (n == null) ne.textContent = '';
    else ne.textContent = '조사 의료기관 ' + n.toLocaleString('ko-KR') + '곳' +
      (n < 3 ? ' · 표본이 적어 참고용으로만 보세요' : '');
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
  function onSido2() { onSido(); }

  function init(data) {
    D = data;
    var m = D.meta;
    fill($('item'), D.items.map(function (x) { return [x.id, x.name]; }));
    $('asof').textContent = m.base_date;
    $('source').textContent = m.source_label;
    $('note').textContent = m.note || '';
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
    $('sido').addEventListener('change', onSido2);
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
      $('region').className = 'err';
      $('region').textContent = '시세 데이터를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.';
      postHeight();
    });
})();
