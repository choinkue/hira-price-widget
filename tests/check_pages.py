#!/usr/bin/env python3
"""고정 페이지(pages/*.html) 정적 검증 — 표준 라이브러리만 사용.

  python3 tests/check_pages.py                  # 오류가 있으면 종료코드 1 (빈칸 placeholder 는 경고만)
  python3 tests/check_pages.py --no-placeholders # 빈칸([...입력])이 남아 있으면 오류 (게시 직전 점검용)

점검 항목: 태그 짝/단일 h1/lang/viewport/title/description, 외부 리소스·스크립트 금지, id 중복,
내부 링크·앵커(페이지 간 포함) 유효성, 목차-h2 일치, 표 캡션·scope, 외부 링크 rel, CSS 가 .kh-page 로 한정되는지,
페이지별 필수 내용, 이동 메뉴 aria-current.
"""
from __future__ import annotations

import argparse
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES_DIR = ROOT / "pages"
EXPECTED = ["terms.html", "about.html", "editorial-policy.html"]

REQUIRED_TEXT = {
    "terms.html": ["이용약관", "의료 면책", "저작권", "119", "광고", "쿠키", "준거법"],
    "about.html": ["운영자", "작성 방법론", "공식 출처", "검증 기준", "교차 확인"],
    "editorial-policy.html": ["YMYL", "팩트체크", "정정", "근거의 위계", "점검표"],
}
VOID = {"meta", "link", "br", "hr", "img", "input", "source", "area", "base", "col", "embed", "param", "track", "wbr"}


class Doc(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.tags: list[tuple[str, dict]] = []
        self.ids: list[str] = []
        self.links: list[tuple[str, dict]] = []
        self.text: list[str] = []
        self.styles: list[str] = []
        self.h2: list[tuple[str, str]] = []  # (id, text)
        self.toc_hrefs: list[str] = []
        self._in_style = False
        self._sec_id: str | None = None
        self._h2_txt: list[str] = []
        self._in_toc = False
        self._comment = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "a":
            self.links.append((a.get("href", ""), a))
            if self._in_toc:
                self.toc_hrefs.append(a.get("href", ""))
        if tag not in VOID:
            self.stack.append((tag, self.getpos()[0]))
        if tag == "style":
            self._in_style = True
        if tag == "nav" and "kh-toc" in a.get("class", ""):
            self._in_toc = True
        if tag == "h2":
            self._h2_txt = []
        if tag == "section" and a.get("id"):
            self._sec_id = a["id"]

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack:
            self.errors.append(f"line {self.getpos()[0]}: 여는 태그 없는 </{tag}>")
            return
        top, line = self.stack[-1]
        if top != tag:
            self.errors.append(f"line {self.getpos()[0]}: </{tag}> 가 <{top}>(line {line}) 와 짝이 맞지 않음")
            # 복구: 스택에서 같은 태그를 찾아 pop
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break
            return
        self.stack.pop()
        if tag == "style":
            self._in_style = False
        if tag == "nav":
            self._in_toc = False
        if tag == "h2" and self._sec_id:
            self.h2.append((self._sec_id, "".join(self._h2_txt).strip()))

    def handle_data(self, data):
        if self._in_style:
            self.styles.append(data)
        else:
            self.text.append(data)
        if self.stack and self.stack[-1][0] == "h2":
            self._h2_txt.append(data)


def selectors_outside_scope(css: str) -> list[str]:
    """@media 안쪽까지 포함해 모든 규칙 선택자가 .kh-page 로 시작하는지 검사."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bad = []
    # 중괄호 깊이를 따라가며 '선택자{본문}' 단위로 분해
    pos, depth_start = 0, None
    for m in re.finditer(r"([^{}]+)\{", css):
        sel = m.group(1).strip()
        if sel.startswith("@"):
            continue
        for one in sel.split(","):
            one = one.strip()
            if one and not one.startswith(".kh-page"):
                bad.append(one)
    return bad


def check_page(path: Path, all_ids: dict[str, set[str]], fail_placeholders: bool) -> tuple[list[str], list[str]]:
    errs: list[str] = []
    warns: list[str] = []
    raw = path.read_text(encoding="utf-8")
    d = Doc()
    d.feed(raw)
    d.close()
    errs += d.errors
    if d.stack:
        errs.append("닫히지 않은 태그: " + ", ".join(f"<{t}>(line {l})" for t, l in d.stack))

    tags = d.tags
    by = lambda n: [a for t, a in tags if t == n]  # noqa: E731

    if not raw.lstrip().lower().startswith("<!doctype html>"):
        errs.append("<!DOCTYPE html> 없음")
    html_a = by("html")
    if not html_a or html_a[0].get("lang") != "ko":
        errs.append('<html lang="ko"> 아님')
    if not any(a.get("charset", "").lower() == "utf-8" for a in by("meta")):
        errs.append("meta charset=utf-8 없음")
    vp = [a for a in by("meta") if a.get("name") == "viewport"]
    if not vp or "width=device-width" not in vp[0].get("content", ""):
        errs.append("반응형 viewport meta 없음")
    desc = [a for a in by("meta") if a.get("name") == "description"]
    if not desc or len(desc[0].get("content", "")) < 30:
        errs.append("meta description 없음/너무 짧음")
    if len(by("title")) != 1:
        errs.append("<title> 이 정확히 1개가 아님")
    if len(by("h1")) != 1:
        errs.append(f"<h1> 이 {len(by('h1'))}개 (1개여야 함)")

    # 외부 리소스·스크립트 금지 (티스토리 붙여넣기/CSP/개인정보 이유)
    if by("script"):
        errs.append("<script> 사용 금지")
    for t, a in tags:
        if t == "link" and a.get("rel") in ("stylesheet", "preload", "prefetch"):
            errs.append(f"외부 리소스 <link rel={a.get('rel')}> 금지")
        if t in ("img", "iframe", "source", "video", "audio") and re.match(r"https?:", a.get("src", "")):
            errs.append(f"외부 리소스 <{t} src=http...> 금지")
        for k in a:
            if k.startswith("on"):
                errs.append(f"인라인 이벤트 핸들러 {k} 금지")
    css = "".join(d.styles)
    if re.search(r"@import|url\(\s*['\"]?https?:", css):
        errs.append("CSS 에서 외부 리소스 로드 금지")
    bad_sel = selectors_outside_scope(css)
    if bad_sel:
        errs.append(".kh-page 로 한정되지 않은 CSS 선택자(스킨 충돌 위험): " + ", ".join(bad_sel[:5]))

    # id / 링크
    dup = {i for i in d.ids if d.ids.count(i) > 1}
    if dup:
        errs.append(f"중복 id: {sorted(dup)}")
    ids = set(d.ids)
    for href, a in d.links:
        if not href:
            errs.append("href 없는 <a>")
        elif href.startswith("#"):
            if href[1:] not in ids:
                errs.append(f"앵커 대상 없음: {href}")
        elif re.match(r"https?://", href):
            if "noopener" not in a.get("rel", ""):
                errs.append(f"외부 링크에 rel=noopener 없음: {href}")
            if not href.startswith("https://"):
                errs.append(f"https 가 아닌 외부 링크: {href}")
        else:
            target, _, frag = href.partition("#")
            if target not in all_ids:
                errs.append(f"존재하지 않는 페이지 링크: {href}")
            elif frag and frag not in all_ids[target]:
                errs.append(f"다른 페이지 앵커 대상 없음: {href}")

    # 목차 ↔ h2
    h2_ids = [i for i, _ in d.h2]
    toc = [h[1:] for h in d.toc_hrefs]
    if toc != h2_ids:
        errs.append(f"목차와 h2 section 이 일치하지 않음: toc={toc} h2={h2_ids}")
    for i, t in d.h2:
        if not re.match(r"^\d+\.\s", t):
            warns.append(f"h2 번호 형식이 아님: {t!r}")

    # 접근성
    tables = len(by("table"))
    if tables != sum(1 for t, _ in tags if t == "caption"):
        errs.append("모든 <table> 에 <caption> 이 있어야 함")
    if any(t == "th" and "scope" not in a for t, a in tags):
        errs.append("모든 <th> 에 scope 속성 필요")
    nav_cur = [a for t, a in tags if t == "a" and a.get("aria-current") == "page"]
    if len(nav_cur) != 2:  # 상단/하단 이동 메뉴 각 1개
        errs.append(f"aria-current=page 가 {len(nav_cur)}개 (상·하단 메뉴 각 1개 = 2개여야 함)")
    for t, a in tags:
        if t == "div" and "kh-table-wrap" in a.get("class", "") and a.get("tabindex") != "0":
            errs.append("스크롤되는 표 래퍼에 tabindex=0 필요(키보드 접근)")

    # 내용
    text = re.sub(r"\s+", " ", "".join(d.text))
    for need in REQUIRED_TEXT.get(path.name, []):
        if need not in text:
            errs.append(f"필수 문구 없음: {need!r}")
    if len(text) < 2500:
        errs.append(f"본문이 너무 짧음({len(text)}자) — '가치가 별로 없는 콘텐츠' 사유가 될 수 있음")
    ph = re.findall(r"\[[^\]\[]*입력[^\]\[]*\]", text)
    if ph:
        (errs if fail_placeholders else warns).append(f"채워야 할 빈칸 {len(ph)}곳: " + " / ".join(dict.fromkeys(ph)))
    if re.search(r"TODO|lorem ipsum|XXX", text, re.I):
        errs.append("TODO/lorem 등 임시 문구가 남아 있음")
    return errs, warns


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-placeholders", action="store_true", help="빈칸이 남아 있으면 오류로 처리")
    ap.add_argument("--dir", type=Path, default=PAGES_DIR)
    args = ap.parse_args()

    files = {p.name: p for p in sorted(args.dir.glob("*.html"))}
    missing = [n for n in EXPECTED if n not in files]
    rc = 0
    if missing:
        print(f"FAIL 필요한 페이지 없음: {missing}")
        rc = 1
    all_ids: dict[str, set[str]] = {}
    for n, p in files.items():
        d = Doc()
        d.feed(p.read_text(encoding="utf-8"))
        all_ids[n] = set(d.ids)

    for n, p in files.items():
        errs, warns = check_page(p, all_ids, args.no_placeholders)
        status = "FAIL" if errs else "OK  "
        size = p.stat().st_size / 1024
        print(f"{status} {n} ({size:.1f} KB)")
        for e in errs:
            print(f"   ✗ {e}")
        for w in warns:
            print(f"   ! {w}")
        rc |= 1 if errs else 0
    print("결과:", "실패" if rc else "통과")
    return rc


if __name__ == "__main__":
    sys.exit(main())
