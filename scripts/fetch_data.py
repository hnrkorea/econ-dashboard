#!/usr/bin/env python3
"""경제지표 수집 스크립트.

config/indicators.json 의 지표를 순서대로 가져와 data/<id>.json 과 data/index.json 을 씁니다.
한 지표가 실패해도 나머지는 계속 진행하고, 실패한 지표는 이전 데이터를 그대로 둡니다.

환경변수:
  ECOS_API_KEY  한국은행 ECOS 인증키
  FRED_API_KEY  미국 FRED 인증키
  REB_API_KEY   한국부동산원 R-ONE 인증키(선택. 없으면 키 없는 조회를 연도별로 나눠 받음)
"""
import csv
import datetime as dt
import functools
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "indicators.json"
DATA = ROOT / "data"
YEARS = 30  # 화면 최장 기간(30년). 바꾸면 assets/app.js PERIOD_DAYS도 확인
UA = {"User-Agent": "Mozilla/5.0 (econ-dashboard; +https://github.com)"}
TIMEOUT = 20


def start_date(ind=None) -> dt.date:
    """수집 시작일. transform:"yoy" 지표는 첫 해의 전년동월비를 계산하려고 1년 더 앞에서부터 받는다."""
    extra = 400 if ind and ind.get("transform") == "yoy" else 0
    return dt.date.today() - dt.timedelta(days=365 * YEARS + 30 + extra)


# ---------- 소스별 수집기: [(YYYY-MM-DD, float), ...] 를 반환 ----------

def fetch_yahoo(ind):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(ind['symbol'])}"
    # range=30y 같은 값은 Yahoo가 지원하지 않아 period1/period2(유닉스 초)로 기간을 지정
    p1 = int(dt.datetime.combine(start_date(ind), dt.time(), dt.timezone.utc).timestamp())
    p2 = int(time.time()) + 86400
    r = requests.get(url, params={"period1": p1, "period2": p2, "interval": "1d"}, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    meta = res["meta"]
    offset = meta.get("gmtoffset", 0)
    closes = res["indicators"]["quote"][0]["close"]
    points = {}
    for ts, v in zip(res.get("timestamp", []), closes):
        if v is None:
            continue
        d = dt.datetime.fromtimestamp(ts + offset, dt.timezone.utc).date().isoformat()
        points[d] = float(v)
    # 장중 최신가로 오늘 값을 덮어씀 (매시간 갱신의 핵심)
    price, mtime = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if price is not None and mtime:
        d = dt.datetime.fromtimestamp(mtime + offset, dt.timezone.utc).date().isoformat()
        points[d] = float(price)
    return sorted(points.items())


def fetch_fred(ind):
    key = os.environ.get("FRED_API_KEY")
    if not key:
        raise RuntimeError("FRED_API_KEY 없음")
    r = requests.get(
        "https://api.stlouisfed.org/fred/series/observations",
        params={"series_id": ind["series"], "api_key": key, "file_type": "json",
                "observation_start": start_date(ind).isoformat()},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    out = []
    for o in r.json()["observations"]:
        if o["value"] not in (".", ""):
            out.append((o["date"], float(o["value"])))
    return out


def _ecos_period(cycle: str, d: dt.date) -> str:
    if cycle == "D":
        return d.strftime("%Y%m%d")
    if cycle == "M":
        return d.strftime("%Y%m")
    if cycle == "Q":
        return f"{d.year}Q{(d.month - 1) // 3 + 1}"
    return str(d.year)


def _ecos_time_to_date(cycle: str, t: str) -> str:
    if cycle == "D":
        return f"{t[:4]}-{t[4:6]}-{t[6:8]}"
    if cycle == "M":
        return f"{t[:4]}-{t[4:6]}-01"
    if cycle == "Q":
        q = int(t[-1])
        return f"{t[:4]}-{(q - 1) * 3 + 1:02d}-01"
    return f"{t[:4]}-01-01"


def fetch_ecos(ind):
    key = os.environ.get("ECOS_API_KEY")
    if not key:
        raise RuntimeError("ECOS_API_KEY 없음")
    cyc = ind["cycle"]
    s, e = _ecos_period(cyc, start_date(ind)), _ecos_period(cyc, dt.date.today())
    # ECOS는 한 번에 최대 10000건. 30년 일별(예: 기준금리 약 1만 건)은 나눠서 받는다
    out, first, page, total = [], 1, 10000, None
    while total is None or first <= total:
        url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/{first}/{first + page - 1}/"
               f"{ind['stat']}/{cyc}/{s}/{e}/{ind['item']}")
        r = requests.get(url, timeout=TIMEOUT)
        r.raise_for_status()
        j = r.json()
        if "StatisticSearch" not in j:
            raise RuntimeError(f"ECOS 응답 오류: {j.get('RESULT', j)}")
        total = int(j["StatisticSearch"].get("list_total_count", 0))
        for row in j["StatisticSearch"]["row"]:
            v = row.get("DATA_VALUE")
            if v in (None, "", "-"):
                continue
            out.append((_ecos_time_to_date(cyc, row["TIME"]), float(v)))
        first += page
    return sorted(out)


_KFB_COFIX_ROW = re.compile(
    r"<td>\d{4}/\d{2}/\d{2}</td>\s*<td>(\d{4})/(\d{2})</td>"
    r"\s*<td>\s*([\d.]*)\s*</td>\s*<td>\s*([\d.]*)\s*</td>\s*<td>\s*([\d.]*)\s*</td>"
)
_KFB_COFIX_COLS = ("new", "balance", "new_balance")  # 표의 열 순서: 신규취급액·잔액·신잔액기준


@functools.lru_cache(maxsize=1)
def _kfb_cofix_table():
    """은행연합회 공시 표 전체 {날짜: (신규취급액, 잔액, 신잔액)}. 빈 칸은 None.
    세 계열이 같은 표를 쓰므로 실행 1회에 한 번만 받는다."""
    url = "https://portal.kfb.or.kr/fingoods/cofix.php"
    rows = {}
    # 코픽스는 2010년 도입이라 그 이전 연도는 조회하지 않음
    for year in range(max(2010, start_date().year), dt.date.today().year + 1):
        r = requests.get(url, params={"BasicYear": year}, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        # 같은 페이지 아래쪽에 "단기 COFIX" 표가 또 있어 월별 COFIX 표만 잘라서 본다
        table = r.text.split("단기 COFIX 통계", 1)[0]
        for y, m, *vals in _KFB_COFIX_ROW.findall(table):
            rows[f"{y}-{m}-01"] = tuple(float(v) if v else None for v in vals)
        time.sleep(0.3)
    return rows


def fetch_kfb_cofix(ind):
    """전국은행연합회 소비자포털의 COFIX 공시 표를 긁어온다. config "col": new(기본) | balance | new_balance.
    ECOS에는 코픽스 통계표가 없어(2026-11 확인) 월 1회 공시되는 이 페이지를 대신 수집.
    정적 HTML 표이며 ?BasicYear=연도 로 과거 연도를 조회한다."""
    k = _KFB_COFIX_COLS.index(ind.get("col", "new"))
    points = {d: v[k] for d, v in _kfb_cofix_table().items() if v[k] is not None}
    if not points:
        raise RuntimeError("코픽스 공시 표 파싱 결과 0건")
    return sorted(points.items())


def _rone_get(url, params, tries=4, timeout=40):
    """R-ONE은 GitHub Actions에서 연속 요청 중 응답 없이 끊기거나 시간 초과가 간헐적으로 난다
    (2026-12-18 확인, 단발 요청은 정상). 간격을 늘려 재시도한다."""
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except (requests.ConnectionError, requests.Timeout, ValueError) as ex:
            if k == tries - 1:
                raise
            print(f"  R-ONE 재시도 {k + 1}: {str(ex)[:80]}", file=sys.stderr)
            time.sleep(5 * (k + 1))


RONE_URL = "https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do"
RONE_WEEKS = 5          # 인증키 없는 조회의 1회 최대 건수
RONE_BACKFILL_CALLS = 3  # 과거 주간 자료는 실행 1회당 이만큼만 이어 받음(5주 × 3회 = 15주)
RONE_BACKFILL_SEC = 60   # 과거 자료 받기에 쓰는 시간 상한(지표당)


def _rone_week_id(monday: dt.date) -> str:
    """R-ONE 주간 시점 ID(YYYYWW). ISO 주차가 아니라 일요일 시작·1월 1일이 든 주가 1주차
    (실측: 2020-12-28=202101, 2025-12-29=202601, 2026-12-21=202652)."""
    sat = monday + dt.timedelta(days=5)
    return f"{sat.year}{(sat.timetuple().tm_yday - 1) // 7 + 1:02d}"


def _rone_weeks(ind, first: dt.date, last: dt.date, size=RONE_WEEKS, **kw):
    """first~last(월요일) 주간 값을 {조사기준일: 값}으로 반환. 자료가 없는 구간은 {}."""
    params = {"Type": "json", "STATBL_ID": ind["stat"], "DTACYCLE_CD": "WK", "CLS_ID": ind["cls"],
              "ITM_ID": ind["item"], "START_WRTTIME": _rone_week_id(first), "END_WRTTIME": _rone_week_id(last)}
    if os.environ.get("REB_API_KEY"):
        params.update(KEY=os.environ["REB_API_KEY"], pSize=size)
    j = _rone_get(RONE_URL, params, **kw)
    body = j.get("SttsApiTblData")
    if not body:
        res = j.get("RESULT", j)
        if isinstance(res, dict) and res.get("CODE") == "INFO-200":
            return {}
        raise RuntimeError(f"R-ONE 응답 오류: {res}")
    rows = body[1]["row"] if len(body) > 1 else []
    total = int(body[0]["head"][0]["list_total_count"])
    if total > len(rows):  # 잘린 응답을 저장하면 중간 주가 조용히 빠지므로 실패로 처리
        raise RuntimeError(f"R-ONE 주간 응답이 잘림({len(rows)}/{total}건)")
    return {r["WRTTIME_DESC"]: float(r["DTA_VAL"]) for r in rows if r.get("DTA_VAL") is not None}


def fetch_rone_weekly(ind):
    """주간 통계(cycle WK). 저장된 최신 주의 3주 전부터 오늘까지 다시 받고(정정·기준시점 변경 확인용 겹침),
    과거 자료는 ind["start"](YYYY-MM-DD)까지 실행마다 조금씩 거슬러 받아 전체 계열을 반환한다.
    인증키(REB_API_KEY)가 있으면 첫 실행에서 한 번에 받는다."""
    week = dt.timedelta(weeks=1)
    today = dt.date.today()
    this_monday = today - dt.timedelta(days=today.weekday())
    begin = max(dt.date.fromisoformat(ind["start"]), start_date(ind))
    path = DATA / f"{ind['id']}.json"
    old = {}
    if path.exists():
        old = {p[0]: p[1] for p in json.loads(path.read_text(encoding="utf-8"))["points"]}

    # 1) 최신 구간
    has_key = bool(os.environ.get("REB_API_KEY"))
    span = 1000 if has_key else RONE_WEEKS
    if has_key and (not old or dt.date.fromisoformat(min(old)) > begin):
        cur = begin
    elif old:
        cur = dt.date.fromisoformat(max(old)) - 3 * week
    else:
        cur = this_monday - (RONE_WEEKS - 1) * week
    new = {}
    while cur <= this_monday:
        end = min(cur + (span - 1) * week, this_monday)
        new.update(_rone_weeks(ind, cur, end, size=span))
        cur = end + week
        time.sleep(1)
    if not new:
        raise RuntimeError("R-ONE 주간 데이터 0건")

    # 2) 기준시점(=100)이 바뀌면 전 기간이 같은 비율로 달라짐 → 저장된 과거 값을 새 기준으로 환산
    common = [d for d in new if old.get(d)]
    if common:
        k = sum(new[d] / old[d] for d in common) / len(common)
        if abs(k - 1) > 0.002:
            print(f"  경고 {ind['id']}: 기준시점 변경으로 보고 과거 값을 {k:.5f}배 환산. config 이름의 기준시점 확인 필요",
                  file=sys.stderr)
            old = {d: v * k for d, v in old.items()}
    pts = {**old, **new}

    # 3) 과거 구간 이어 받기. 실패해도 최신 값은 살리고 다음 실행에서 계속
    t0 = time.monotonic()
    for _ in range(RONE_BACKFILL_CALLS):
        last = dt.date.fromisoformat(min(pts)) - week
        if has_key or last < begin or time.monotonic() - t0 > RONE_BACKFILL_SEC:
            break
        try:
            got = _rone_weeks(ind, max(begin, last - (RONE_WEEKS - 1) * week), last, tries=2, timeout=20)
        except Exception as ex:  # noqa: BLE001
            print(f"  경고 {ind['id']}: 과거 주간 자료 받기 중단({str(ex)[:80]})", file=sys.stderr)
            break
        if not got:
            break
        pts.update(got)
        time.sleep(1)
    return sorted(pts.items())


def fetch_rone(ind):
    """한국부동산원 R-ONE Open API(SttsApiTblData). config: stat=STATBL_ID, cycle=DTACYCLE_CD(QY·WK 등),
    cls=CLS_ID(지역·상권), item=ITM_ID(선택). 인증키 없이도 응답하지만 한 번에 5건까지만 주므로
    키가 없으면 연도별(분기 4건)로 나눠 받는다. 시점 ID는 YYYYQQ(예: 202602 = 2026년 2분기)."""
    if ind["cycle"] == "WK":
        return fetch_rone_weekly(ind)
    key = os.environ.get("REB_API_KEY")
    url = RONE_URL
    base = {"Type": "json", "STATBL_ID": ind["stat"], "DTACYCLE_CD": ind["cycle"], "CLS_ID": ind["cls"]}
    if ind.get("item"):
        base["ITM_ID"] = ind["item"]
    first_year = max(start_date(ind).year, int(ind.get("start_year", 0)))
    if (DATA / f"{ind['id']}.json").exists():  # 지난 분기는 기존 파일에서 이어 붙이므로(with_history) 최근 2년만 받음
        first_year = max(first_year, dt.date.today().year - 1)
    if key:
        spans = [(first_year, dt.date.today().year)]
        base.update(KEY=key, pSize=1000)
    else:
        spans = [(y, y) for y in range(first_year, dt.date.today().year + 1)]
    out = {}
    for y1, y2 in spans:
        j = _rone_get(url, {**base, "START_WRTTIME": f"{y1}01", "END_WRTTIME": f"{y2}12"})
        body = j.get("SttsApiTblData")
        if not body:
            res = j.get("RESULT", j)
            if isinstance(res, dict) and res.get("CODE") == "INFO-200":  # 해당 기간 데이터 없음
                continue
            raise RuntimeError(f"R-ONE 응답 오류: {res}")
        for row in body[1]["row"] if len(body) > 1 else []:
            t, v = str(row["WRTTIME_IDTFR_ID"]), row.get("DTA_VAL")
            if v is None:
                continue
            if ind["cycle"] == "QY":
                d = f"{t[:4]}-{(int(t[4:]) - 1) * 3 + 1:02d}-01"
            elif ind["cycle"] == "MM":
                d = f"{t[:4]}-{t[4:6]}-01"
            else:
                d = f"{t[:4]}-01-01"
            out[d] = float(v)
        time.sleep(1)
    if not out:
        raise RuntimeError("R-ONE 데이터 0건")
    return sorted(out.items())


def fetch_manual(ind):
    path = ROOT / ind["file"]
    out = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("date") and row.get("value"):
                out.append((row["date"].strip(), float(row["value"])))
    if not out:
        raise RuntimeError(f"{ind['file']} 에 데이터가 없음 (수동 입력 필요)")
    return sorted(out)


FETCHERS = {"yahoo": fetch_yahoo, "fred": fetch_fred, "ecos": fetch_ecos, "manual": fetch_manual,
            "kfb_cofix": fetch_kfb_cofix, "rone": fetch_rone}


def fetch_one(ind):
    """ind['source']로 시도하고 실패하면 ind['fallback'](있다면)으로 재시도한다.
    반환: (points, used_fallback: bool). 기본·폴백 모두 실패하면 두 에러를 묶어 올린다."""
    try:
        return FETCHERS[ind["source"]](ind), False
    except Exception as primary_err:
        fb = ind.get("fallback")
        if not fb:
            raise
        try:
            pts = FETCHERS[fb["source"]](fb)
            if "scale" in fb:  # 폴백 원자료 × fb.scale = 최종 단위. 뒤에서 곱할 ind.scale은 미리 상쇄
                k = fb["scale"] / ind.get("scale", 1)
                pts = [(p[0], *(v * k for v in p[1:])) for p in pts]
            return pts, True
        except Exception as fb_err:
            raise RuntimeError(
                f"{ind['source']} 실패({primary_err}); fallback {fb['source']} 도 실패({fb_err})"
            ) from fb_err


def fetch_multi(ind, key="lines"):
    """config "lines": [{"label":..., <소스 필드 덮어쓰기>}, ...] 지표. 각 계열을 따로 받아
    날짜가 모두 있는 점만 [(date, v1, v2, ...)] 로 합친다(한 그래프에 여러 선).
    "allow_gaps": true면 첫 계열의 날짜를 모두 쓰고, 값이 없는 계열은 None으로 둔다(시작 시점이 다른 계열용)."""
    parts, used = [], False
    for s in ind[key]:
        sub = {k: v for k, v in ind.items() if k not in ("lines", "diff", "fallback")}
        sub.update({k: v for k, v in s.items() if k != "label"})
        pts, fb = fetch_one(sub)
        used = used or fb
        parts.append(dict(pts))
    dates = sorted(parts[0] if ind.get("allow_gaps") else set.intersection(*(set(p) for p in parts)))
    return [(d, *(p.get(d) for p in parts)) for d in dates], used


def fetch_diff(ind):
    """config "diff": [A, B] (각각 소스 필드 덮어쓰기) → 같은 날짜의 A − B 한 계열(예: 장단기 금리차)."""
    pts, used = fetch_multi(ind, key="diff")
    return [(d, a - b) for d, a, b in pts], used


def to_yoy(pts):
    """월별 수준값 → 전년동월대비 증가율(%). 12개월 전 값이 없는 달은 건너뛴다."""
    by_date = dict(pts)
    out = []
    for d, v in pts:
        prev = by_date.get(f"{int(d[:4]) - 1:04d}{d[4:]}")
        if prev:
            out.append((d, (v / prev - 1) * 100))
    return out


TRANSFORMS = {"yoy": to_yoy}


def with_history(ind, pts):
    """새로 받은 pts 앞쪽(더 오래된 구간)을 채운다.
    1) 기존 data/<id>.json 에 이미 있는 더 오래된 점을 그대로 이어 붙임(매시간 재수집 방지,
       폴백 소스가 10년치만 줄 때도 과거가 지워지지 않음)
    2) 그런 점이 없고 config에 "backfill" 소스가 있으면 그 소스에서 pts 시작일 이전 구간을 받아 붙임
    그리고 YEARS 범위 밖은 잘라낸다."""
    cut = start_date().isoformat()
    first = pts[0][0]
    earlier = []
    path = DATA / f"{ind['id']}.json"
    if path.exists():
        try:
            earlier = [tuple(p) for p in json.loads(path.read_text(encoding="utf-8"))["points"] if p[0] < first]
        except Exception as ex:  # noqa: BLE001
            print(f"  경고 {ind['id']}: 기존 파일 읽기 실패({ex})", file=sys.stderr)
    bf = ind.get("backfill")
    if bf and not any(d >= cut for d, _ in earlier):
        try:
            earlier = [p for p in FETCHERS[bf["source"]](bf) if p[0] < first]
            print(f"  백필 {ind['id']}: {bf['source']} {len(earlier)}건 ({earlier[0][0] if earlier else '-'} ~)")
        except Exception as ex:  # noqa: BLE001 - 백필 실패는 본 데이터에 영향 없음, 다음 회차에 재시도
            print(f"  경고 {ind['id']}: 백필 실패({ex})", file=sys.stderr)
    return [p for p in earlier + list(pts) if p[0] >= cut]


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    DATA.mkdir(exist_ok=True)
    index_path = DATA / "index.json"
    old_index = {}
    if index_path.exists():
        old_index = {i["id"]: i for i in json.loads(index_path.read_text(encoding="utf-8")).get("indicators", [])}

    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    entries, failures = [], 0
    for ind in cfg["indicators"]:
        meta = {k: ind.get(k) for k in ("id", "name", "group", "tab", "unit", "decimals", "style", "visible", "source", "note",
                                        "history_note")}
        try:
            if ind.get("lines"):
                pts, used_fallback = fetch_multi(ind)
            elif ind.get("diff"):
                pts, used_fallback = fetch_diff(ind)
            else:
                pts, used_fallback = fetch_one(ind)
            if ind.get("transform"):
                pts = TRANSFORMS[ind["transform"]](pts)
            if ind.get("scale"):  # 단위 환산(예: 천불 → 억달러는 0.00001)
                pts = [(p[0], *(None if v is None else v * ind["scale"] for v in p[1:])) for p in pts]
            if not pts:
                raise RuntimeError("데이터 0건")
            pts = with_history(ind, pts)
            nd = (ind.get("decimals") or 2) + 2  # 파일 크기 절약(표시 자릿수 + 2자리)
            pts = [(p[0], *(None if v is None else round(v, nd) for v in p[1:])) for p in pts]
            (DATA / f"{ind['id']}.json").write_text(
                json.dumps({"id": ind["id"], "points": pts}, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8")
            meta.update(ok=True, error=None, fetched_at=now, last_date=pts[-1][0], last_value=pts[-1][1],
                        prev_value=pts[-2][1] if len(pts) > 1 else None, count=len(pts),
                        fallback_used=used_fallback, first_date=pts[0][0])
            if ind.get("lines"):  # 여러 계열: last_value/prev_value는 첫 계열, 전체는 아래 목록으로
                meta.update(series_labels=[s["label"] for s in ind["lines"]], last_values=list(pts[-1][1:]),
                            prev_values=list(pts[-2][1:]) if len(pts) > 1 else None)
            tag = "OK(F)" if used_fallback else "OK   "
            print(f"{tag} {ind['id']:14s} {len(pts):5d}건  최신 {pts[-1][0]} = {', '.join(map(str, pts[-1][1:]))}")
        except Exception as ex:  # noqa: BLE001 - 지표 하나 실패가 전체를 멈추지 않게
            failures += 1
            prev = old_index.get(ind["id"], {})
            meta.update({k: prev.get(k) for k in ("fetched_at", "last_date", "last_value", "prev_value", "count", "first_date",
                                                  "series_labels", "last_values", "prev_values")})
            path = DATA / f"{ind['id']}.json"
            if not meta.get("last_date") and path.exists():  # 이전 index에 값이 없으면 기존 데이터 파일에서 채움
                try:
                    old_pts = json.loads(path.read_text(encoding="utf-8"))["points"]
                    meta.update(last_date=old_pts[-1][0], last_value=old_pts[-1][1], count=len(old_pts),
                                prev_value=old_pts[-2][1] if len(old_pts) > 1 else None, first_date=old_pts[0][0])
                    if ind.get("lines"):
                        meta.update(series_labels=[s["label"] for s in ind["lines"]], last_values=old_pts[-1][1:],
                                    prev_values=old_pts[-2][1:] if len(old_pts) > 1 else None)
                except Exception:  # noqa: BLE001
                    pass
            meta.update(ok=False, error=str(ex)[:300])
            print(f"FAIL {ind['id']:14s} {ex}", file=sys.stderr)
        entries.append(meta)
        time.sleep(0.3)

    index_path.write_text(json.dumps({"generated_at": now, "indicators": entries}, ensure_ascii=False, indent=1),
                          encoding="utf-8")
    print(f"완료: {len(entries) - failures} 성공 / {failures} 실패")
    # 일부 실패는 정상 종료(0). 전부 실패했을 때만 워크플로를 실패로 표시
    return 1 if failures == len(entries) else 0


if __name__ == "__main__":
    sys.exit(main())
