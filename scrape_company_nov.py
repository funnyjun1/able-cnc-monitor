"""
11월 전체 자사 기사 수집 → 엑셀 파일 생성
GitHub Actions에서 실행하고 아티팩트로 업로드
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

TAG_RE = re.compile(r"<[^>]+>")
KST = timezone(timedelta(hours=9))

# monitor.py에서 DOMAIN_TO_KOREAN 가져오기
sys.path.insert(0, os.path.dirname(__file__))
from monitor import DOMAIN_TO_KOREAN, _extract_media_name


def _strip_html(text):
    return unescape(TAG_RE.sub("", text)).strip()


def collect_naver(keyword, display=100, start=1):
    """네이버 뉴스 API 호출 (start 파라미터로 페이징)"""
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
    """RFC 2822 날짜 → datetime"""
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(pub_date_str)
    except Exception:
        return None


def is_fashion_missha(title, desc):
    """패션 미샤(MICHAA) 제외 필터"""
    text = (title + " " + desc).lower()
    for kw in FASHION_EXCLUDE:
        if kw.lower() in text:
            return True
    # 셀라피바이오 제외
    if "셀라피바이오" in text:
        return True
    return False


def main():
    start_date = datetime(2026, 11, 1, 0, 0, 0, tzinfo=KST)
    end_date = datetime.now(KST)

    print(f"=== 자사 기사 수집: {start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')} ===")

    all_articles = []
    seen_hashes = set()

    for kw in COMPANY_KEYWORDS:
        print(f"\n[키워드] {kw}")
        # 네이버 API는 최대 start=1000까지, display=100
        # 한 달 분량이므로 여러 페이지 수집
        for start_pos in range(1, 1001, 100):
            arts = collect_naver(kw, display=100, start=start_pos)
            if not arts:
                break

            added = 0
            for a in arts:
                # 날짜 필터
                dt = parse_pub_date(a["pub_date"])
                if not dt:
                    continue
                if dt < start_date or dt > end_date:
                    continue

                # 패션 미샤 제외
                if is_fashion_missha(a["title"], a["description"]):
                    continue

                # 중복 제거 (제목 MD5)
                h = hashlib.md5(a["title"].encode()).hexdigest()
                if h in seen_hashes:
                    continue
                seen_hashes.add(h)

                all_articles.append(a)
                added += 1

            print(f"  start={start_pos}: {len(arts)}건 수집, {added}건 추가 (누적 {len(all_articles)}건)")

            # 마지막 기사가 11월 이전이면 중단
            if arts:
                last_dt = parse_pub_date(arts[-1]["pub_date"])
                if last_dt and last_dt < start_date:
                    print(f"  → 11월 이전 도달, 다음 키워드로")
                    break

            time.sleep(0.3)  # API 부하 방지

    # 날짜순 정렬 (최신 먼저)
    all_articles.sort(key=lambda a: a.get("pub_date", ""), reverse=True)

    print(f"\n=== 총 {len(all_articles)}건 수집 완료 ===")

    if not all_articles:
        print("자사 기사가 없습니다.")
        return

    # 엑셀 생성
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "자사 기사"

    header_font_white = Font(name="맑은 고딕", bold=True, size=11, color="FFFFFF")
    header_fill = PatternFill(start_color="E8730C", end_color="E8730C", fill_type="solid")
    cell_font = Font(name="맑은 고딕", size=11)
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    # 타이틀
    ws.merge_cells("A1:F1")
    ws["A1"] = "에이블씨엔씨 자사 기사 — 2026년 11월"
    ws["A1"].font = Font(name="맑은 고딕", bold=True, size=14)

    # 헤더
    headers = ["No.", "매체", "기사 제목", "발행일시", "검색 키워드", "URL"]
    ws.append([])
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=3, column=col, value=h)
        cell.font = header_font_white
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        cell.border = thin_border

    ws.column_dimensions["A"].width = 6
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 65
    ws.column_dimensions["D"].width = 18
    ws.column_dimensions["E"].width = 14
    ws.column_dimensions["F"].width = 55

    for i, a in enumerate(all_articles, 1):
        pub_str = ""
        dt = parse_pub_date(a["pub_date"])
        if dt:
            pub_str = dt.strftime("%Y-%m-%d %H:%M")

        row = [i, a.get("source", ""), a.get("title", ""), pub_str, a.get("search_keyword", ""), a.get("link", "")]
        ws.append(row)
        for col in range(1, len(row) + 1):
            cell = ws.cell(row=ws.max_row, column=col)
            cell.font = cell_font
            cell.border = thin_border
            if col == 6:
                cell.font = Font(name="맑은 고딕", size=11, color="0563C1", underline="single")

    filepath = "/tmp/에이블씨엔씨_자사기사_2026년11월.xlsx"
    wb.save(filepath)
    print(f"\n[엑셀] {len(all_articles)}건 → {filepath}")

    # GitHub Actions 아티팩트 경로로 복사
    output_dir = os.environ.get("GITHUB_WORKSPACE", ".")
    import shutil
    output_path = os.path.join(output_dir, "에이블씨엔씨_자사기사_2026년11월.xlsx")
    shutil.copy(filepath, output_path)
    print(f"[출력] {output_path}")


if __name__ == "__main__":
    main()
