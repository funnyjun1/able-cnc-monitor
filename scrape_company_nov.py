"""
11월 전체 자사 기사 수집 → 참조 양식 엑셀 생성
- 보도자료(주제) 그룹핑: 동일/유사 제목 → 같은 보도자료
- 구분: 배포 / 언급 / 언급(묶음 브리핑) 등
- 신유정 대표 코멘트 여부 확인 (기사 본문 fetch)
- 기사 제목에 URL 하이퍼링크
"""

import os
import sys
import json
import hashlib
import re
import time
import urllib.request
import urllib.parse
from html import unescape
from datetime import datetime, timezone, timedelta

sys.stdout.reconfigure(line_buffering=True)

NAVER_CLIENT_ID = os.environ.get("NAVER_CLIENT_ID", "")
NAVER_CLIENT_SECRET = os.environ.get("NAVER_CLIENT_SECRET", "")

COMPANY_KEYWORDS = [
    "에이블씨엔씨", "미샤", "MISSHA", "missha", "able c&c", "어퓨", "초공진", "셀라피", "apieu",
]

FASHION_EXCLUDE = [
    "착장", "코트", "하객룩", "하객", "패션", "스타일링", "룩북", "코디",
    "아우터", "원피스", "자켓", "니트", "패딩", "미샤 마이스키",
    "첼리스트", "첼리스트 미샤",
    "시선인터내셔널", "michaa", "미샤 컬렉션", "미샤 fw", "미샤 ss",
    "미샤 패션", "미샤 의류", "미샤 매장",
]

COMPANY_CORE = ["에이블씨엔씨", "미샤", "missha", "어퓨", "apieu", "초공진", "셀라피"]

TAG_RE = re.compile(r"<[^>]+>")
KST = timezone(timedelta(hours=9))

sys.path.insert(0, os.path.dirname(__file__))
from monitor import DOMAIN_TO_KOREAN, _extract_media_name


def _strip_html(text):
    return unescape(TAG_RE.sub("", text)).strip()


def collect_naver(keyword, display=100, start=1):
    if not NAVER_CLIENT_ID:
        return []
    encoded = urllib.parse.quote(keyword)
    url = f"https://naverapihub.apigw.ntruss.com/search/v1/news?query={encoded}&display={display}&start={start}&sort=date"
    req = urllib.request.Request(url)
    req.add_header("X-NCP-APIGW-API-KEY-ID", NAVER_CLIENT_ID)
    req.add_header("X-NCP-APIGW-API-KEY", NAVER_CLIENT_SECRET)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        articles = []
        for item in data.get("items", []):
            title = _strip_html(item.get("title", ""))
            link = item.get("originallink", "") or item.get("link", "")
            desc = _strip_html(item.get("description", ""))
            pub_date = item.get("pubDate", "")
            articles.append({
                "title": title, "link": link, "description": desc,
                "pub_date": pub_date, "source": _extract_media_name(link),
                "search_keyword": keyword,
            })
        return articles
    except Exception as e:
        print(f"[수집] 오류 ({keyword}, start={start}): {e}")
        return []


def parse_pub_date(pub_date_str):
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(pub_date_str)
    except Exception:
        return None


def is_fashion_missha(title, desc):
    text = (title + " " + desc).lower()
    for kw in FASHION_EXCLUDE:
        if kw.lower() in text:
            return True
    if "셀라피바이오" in text:
        return True
    return False


def fetch_article_body(url, timeout=5):
    """기사 본문을 가져온다 (신유정 대표 코멘트 확인용)"""
    try:
        req = urllib.request.Request(url)
        req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        text = TAG_RE.sub(" ", html)
        return text[:8000]
    except Exception:
        return ""


def check_ceo_comment(body_text):
    """신유정 대표 코멘트 여부 확인"""
    ceo_patterns = ["신유정", "신 대표"]
    comment_patterns = [
        "말했다", "밝혔다", "전했다", "설명했다", "강조했다",
        "덧붙였다", "언급했다", "표명했다", "소개했다",
        "라고 ", "라며 ", "이라고", "이라며",
    ]
    if not body_text:
        return "?"
    has_ceo = any(p in body_text for p in ceo_patterns)
    has_quote = any(p in body_text for p in comment_patterns)
    if has_ceo and has_quote:
        return "O"
    elif has_ceo:
        return "?"
    return "X"


def _korean_words(text):
    return set(re.findall(r"[가-힣]{2,}", text))


def _title_similarity(t1, t2):
    w1 = _korean_words(t1)
    w2 = _korean_words(t2)
    if not w1 or not w2:
        return 0
    return len(w1 & w2) / min(len(w1), len(w2))


def group_by_press_release(articles):
    """동일 보도자료 기반 기사를 그룹핑 (유사도 50% 이상)"""
    groups = []
    for art in articles:
        matched = False
        for i, (topic, group_arts) in enumerate(groups):
            for ga in group_arts:
                if _title_similarity(art["title"], ga["title"]) >= 0.5:
                    groups[i][1].append(art)
                    matched = True
                    break
            if matched:
                break
        if not matched:
            groups.append((art["title"], [art]))
    return groups


def classify_article(art, group_size):
    """기사 구분 판별"""
    title = art["title"]
    desc = art.get("description", "")
    text = title + " " + desc

    briefing_patterns = [
        "브리핑", "레이더", "트렌드", "쇼핑대전", "할인전", "특가",
        "빅스마일", "블랙프라이데이", "십일절", "세일", "뷰세라",
        "뷰티 트렌드", "유통레이더", "K리테일",
    ]
    stock_patterns = [
        "주가", "지분", "공시", "52주", "종목", "시황",
        "급등", "급락", "강세", "약세", "혼조", "투자",
    ]
    reputation_patterns = ["브랜드평판", "빅데이터", "평판지수"]

    title_has_core = any(kw.lower() in title.lower() for kw in COMPANY_CORE)

    if title_has_core and group_size >= 3:
        return "배포"
    if title_has_core and group_size >= 2:
        return "배포"
    if any(p in text for p in reputation_patterns):
        return "언급(브랜드평판)"
    if any(p in text for p in stock_patterns):
        return "언급(공시 단신)" if "지분" in text or "공시" in text else "언급(묶음 브리핑)"
    if any(p in text for p in briefing_patterns):
        return "언급(묶음 브리핑)"
    if title_has_core:
        return "언급"
    return "언급(묶음 브리핑)"


def make_topic_name(group_arts):
    titles = [a["title"] for a in group_arts]
    shortest = min(titles, key=len)
    cleaned = re.sub(r"^\[.*?\]\s*", "", shortest)
    if len(cleaned) > 50:
        cleaned = cleaned[:47] + "…"
    return cleaned


def main():
    start_date = datetime(2026, 11, 1, 0, 0, 0, tzinfo=KST)
    end_date = datetime.now(KST)

    print(f"=== 자사 기사 수집: {start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')} ===")

    all_articles = []
    seen_hashes = set()

    for kw in COMPANY_KEYWORDS:
        print(f"\n[키워드] {kw}")
        for start_pos in range(1, 1001, 100):
            arts = collect_naver(kw, display=100, start=start_pos)
            if not arts:
                break
            added = 0
            for a in arts:
                dt = parse_pub_date(a["pub_date"])
                if not dt:
                    continue
                if dt < start_date or dt > end_date:
                    continue
                if is_fashion_missha(a["title"], a["description"]):
                    continue
                h = hashlib.md5(a["title"].encode()).hexdigest()
                if h in seen_hashes:
                    continue
                seen_hashes.add(h)
                a["_dt"] = dt
                all_articles.append(a)
                added += 1
            print(f"  start={start_pos}: {len(arts)}건 수집, {added}건 추가 (누적 {len(all_articles)}건)")
            if arts:
                last_dt = parse_pub_date(arts[-1]["pub_date"])
                if last_dt and last_dt < start_date:
                    break
            time.sleep(0.3)

    all_articles.sort(key=lambda a: a.get("_dt", datetime.min.replace(tzinfo=KST)))

    print(f"\n=== 총 {len(all_articles)}건 수집 완료 ===")
    if not all_articles:
        print("자사 기사가 없습니다.")
        return

    # 보도자료 그룹핑
    print("\n[그룹핑] 보도자료별 묶기...")
    groups = group_by_press_release(all_articles)
    print(f"  → {len(groups)}개 그룹")
    for topic, arts in groups:
        if len(arts) >= 2:
            print(f"  [{len(arts)}건] {topic[:60]}")

    # 구분 + 주제명 할당
    for topic, arts in groups:
        topic_name = make_topic_name(arts)
        for a in arts:
            a["_topic"] = topic_name
            a["_category"] = classify_article(a, len(arts))

    # 신유정 대표 코멘트 확인 (본문 fetch)
    print(f"\n[코멘트] 신유정 대표 코멘트 확인 ({len(all_articles)}건)...")
    for i, a in enumerate(all_articles):
        body = fetch_article_body(a["link"])
        a["_ceo_comment"] = check_ceo_comment(body)
        if (i + 1) % 20 == 0:
            print(f"  {i+1}/{len(all_articles)}건 완료")
        time.sleep(0.15)

    ceo_o = sum(1 for a in all_articles if a["_ceo_comment"] == "O")
    ceo_q = sum(1 for a in all_articles if a["_ceo_comment"] == "?")
    print(f"  → 코멘트 O: {ceo_o}건, ?: {ceo_q}건")

    # ============================================================
    # 엑셀 생성 (참조 양식)
    # ============================================================
    print("\n[엑셀] 생성 중...")
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "배포보도 게재누적"

    header_font_white = Font(name="맑은 고딕", bold=True, size=11, color="FFFFFF")
    header_fill = PatternFill(start_color="E8730C", end_color="E8730C", fill_type="solid")
    cell_font = Font(name="맑은 고딕", size=11)
    link_font = Font(name="맑은 고딕", size=11, color="0563C1", underline="single")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    ws.merge_cells("A1:H1")
    ws["A1"] = "에이블씨엔씨(미샤) 자사 배포 보도자료 게재 현황 — 2026년 11월"
    ws["A1"].font = Font(name="맑은 고딕", bold=True, size=14)

    headers = ["보도자료(주제)", "배포일", "매체", "기사 제목", "발행일시", "구분", "경로", "대표코멘트"]
    ws.append([])
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=3, column=col, value=h)
        cell.font = header_font_white
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        cell.border = thin_border

    ws.column_dimensions["A"].width = 35
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 65
    ws.column_dimensions["E"].width = 18
    ws.column_dimensions["F"].width = 20
    ws.column_dimensions["G"].width = 10
    ws.column_dimensions["H"].width = 12

    # 배포 그룹 먼저, 그 안에서 날짜순
    deploy_groups = []
    mention_groups = []
    for topic, arts in groups:
        has_deploy = any(a.get("_category", "").startswith("배포") for a in arts)
        if has_deploy:
            deploy_groups.append((topic, arts))
        else:
            mention_groups.append((topic, arts))

    deploy_groups.sort(key=lambda g: min(a.get("_dt", datetime.max.replace(tzinfo=KST)) for a in g[1]))
    mention_groups.sort(key=lambda g: min(a.get("_dt", datetime.max.replace(tzinfo=KST)) for a in g[1]))

    ordered_groups = deploy_groups + mention_groups

    for topic, arts in ordered_groups:
        arts.sort(key=lambda a: a.get("_dt", datetime.min.replace(tzinfo=KST)))
        for a in arts:
            dt = a.get("_dt")
            pub_str = dt.strftime("%Y-%m-%d %H:%M") if dt else ""
            deploy_date = dt.strftime("%Y-%m-%d") if dt else ""

            row_data = [
                a.get("_topic", ""),
                deploy_date,
                a.get("source", ""),
                a.get("title", ""),
                pub_str,
                a.get("_category", "언급"),
                "",
                a.get("_ceo_comment", "X"),
            ]
            ws.append(row_data)
            current_row = ws.max_row

            for col in range(1, len(row_data) + 1):
                cell = ws.cell(row=current_row, column=col)
                cell.font = cell_font
                cell.border = thin_border

            # 기사 제목 하이퍼링크
            title_cell = ws.cell(row=current_row, column=4)
            link_url = a.get("link", "")
            if link_url:
                title_cell.hyperlink = link_url
                title_cell.font = link_font

            ws.cell(row=current_row, column=8).alignment = Alignment(horizontal="center")
            ws.cell(row=current_row, column=6).alignment = Alignment(horizontal="center")

    filepath = "/tmp/에이블씨엔씨_자사기사_2026년11월.xlsx"
    wb.save(filepath)

    total = len(all_articles)
    deploy_count = sum(1 for a in all_articles if a.get("_category", "").startswith("배포"))
    mention_count = total - deploy_count
    print(f"\n[엑셀] {total}건 → {filepath}")
    print(f"  배포: {deploy_count}건, 언급: {mention_count}건")
    print(f"  대표코멘트 O: {ceo_o}건, ?: {ceo_q}건")

    import shutil
    output_dir = os.environ.get("GITHUB_WORKSPACE", ".")
    output_path = os.path.join(output_dir, "에이블씨엔씨_자사기사_2026년11월.xlsx")
    shutil.copy(filepath, output_path)
    print(f"[출력] {output_path}")


if __name__ == "__main__":
    main()
