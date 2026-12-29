# CLAUDE.md — 경제지표 대시보드

## 프로젝트 요약
정적 페이지(GitHub Pages) + GitHub Actions 매시간 수집. 서버 없음.
- 수집: `scripts/fetch_data.py` (Python 3.12, requests만 사용) → `data/<id>.json`, `data/index.json`
- 화면: `index.html` + `assets/app.js` (Vanilla JS, Chart.js 4 로컬 포함). 빌드 도구 없음
- 지표 정의: `config/indicators.json` (source: yahoo | fred | ecos | manual | kfb_cofix | rone)

## 작업 규칙
- 사용자는 작업 시작 전과 파일 삭제·커밋·푸시 같은 되돌리기 어려운 작업 전에 반드시 먼저 묻고 승인받기를 원함
- 한 지표 실패가 전체 수집을 멈추면 안 됨 (현재 구조 유지)
- 데이터 파일 형식: `{"id": "...", "points": [["YYYY-MM-DD", 값], ...]}` — 바꾸면 app.js도 함께 수정
- 화면 설정은 localStorage(`econ-dash-v1`)에 저장, 접근은 try/catch로 감쌈

## 남은 작업 (우선순위 순)
이 뼈대는 외부 API에 접속할 수 없는 환경에서 작성되어 실데이터로 검증되지 않았음.

1. ~~**실데이터 검증**~~ — 2026-11-21 완료. 16개 지표 전부 OK (FAIL 0).
2. ~~**ECOS 통계코드 확인**~~ — 2026-11-21 완료. 3개 코드 모두 정확함, 수정 불필요.
   - 한국 기준금리: 722Y001("한국은행 기준금리 및 여수신금리") / D / 0101000("한국은행 기준금리") ✅ (2026-11-24 월별→일별 전환: 금통위 결정이 1~3일 안에 반영)
   - 예금은행 대출금리: 121Y006("예금은행 대출금리(신규취급액 기준)") / M / BECBLA01("대출평균", 전체 가중평균) ✅
   - 경제성장률: 200Y102("주요지표(분기지표)") / Q / 10111("GDP(실질, 계절조정, 전기비)") ✅
3. ~~**코픽스 자동 수집**~~ — 2026-11-21 완료. ECOS에 코픽스 통계표 없음(검색 0건) 확인 → 은행연합회 소비자포털(`portal.kfb.or.kr/fingoods/cofix.php`) 공시 표를 `fetch_kfb_cofix()`(정적 HTML, `?BasicYear=` 파라미터)로 직접 수집하도록 구현. source를 `manual` → `kfb_cofix`로 변경, 테스트 결과 71건 정상 수집(최신 2026-10 = 3.62%, 기존 수동 CSV와 일치). `manual/cofix.csv`는 더는 참조되지 않음(그대로 둠, 필요 시 삭제 여부는 별도 확인)
4. ~~**Yahoo 차단 대비**~~ — 2026-11-21 완료. Stooq는 모든 요청에 JS proof-of-work 안티봇이 걸려 있어(`requests`로 불가) 제외. 대신 `indicators.json`에 `"fallback": {...}` 필드를 추가해 Yahoo 실패 시 이미 연동된 FRED/ECOS로 자동 전환하도록 `fetch_data.py`에 `fetch_one()` 구현. 단위·스케일이 일치하는 지표만 적용:
   - dji→FRED DJIA, spx→FRED SP500, ixic→FRED NASDAQCOM, us10y→FRED DGS10, wti→FRED DCOILWTICO (모두 동일 단위, 값 거의 일치 확인)
   - usdkrw→ECOS 731Y001/D/0000001(매매기준율) — Yahoo 실시간가보다 보통 1% 안팎 낮게 나올 수 있음(note 추가)
   - kospi·kosdaq·gold·dxy는 폴백 없음: ECOS/FRED에 있는 후보가 전부 스케일이 달라(지수 기준연도 다름 등) 그대로 꽂으면 차트에 불연속이 생겨 제외. 장애 시 이전 값 유지로 동작(기존 구조)
   - `data/index.json`에 `fallback_used` 필드 추가(평소 false, 폴백 전환 시 true) — app.js는 알 수 없는 필드를 무시하므로 수정 불필요
5. ~~**배포**~~ — 2026-11-21 완료. `hnrkorea/econ-dashboard` (Public) 생성·push, Secrets(ECOS_API_KEY/FRED_API_KEY) 등록, Actions 쓰기권한, Pages 활성화, 수동 실행까지 16/16 성공 확인. https://hnrkorea.github.io/econ-dashboard/

6. ~~**30년 기간**~~ — 2026-11-27. 화면에 30년 버튼 추가, 수집 기간 `YEARS = 30`.
   - Yahoo는 `range=30y`를 지원하지 않아 `period1/period2`로 요청. ECOS는 1회 1만 건 제한이라 페이지 나눠 받음(기준금리 일별 30년 ≈ 1만 66건)
   - `with_history()`: 기존 data 파일의 과거 점을 유지하고, 없으면 config `"backfill"` 소스로 한 번만 채움(매시간 재수집 안 함)
   - 백필: us_fed_rate←FRED DFEDTAR(2008-12 이전), usdkrw←ECOS 731Y001(2003-12 이전), wti←FRED DCOILWTICO(2000-08 이전)
   - 30년보다 짧은 지표(config `history_note`): 코스닥 2000-10, 비트코인 2014-09, 금 선물 2000-08, 한국 기준금리 1999-05, 코픽스 2010, 서울·대구 아파트 실거래지수 2006-01
   - index.json에 `first_date` 추가 → 기간보다 1년 넘게 짧으면 카드에 "데이터 YYYY-MM부터" 표시
   - 화면은 1,500점 넘으면 솎아서 그림(계단형은 값 변화점 유지)

7. **한·미 M2 증가율** — 2026-11-28 추가. config `"transform": "yoy"`로 월별 수준값을 받아 전년동월비(%)로 바꿔 저장(`to_yoy()`), 첫 해 계산을 위해 1년 더 앞에서부터 수집
   - 미국: FRED M2SL(계절조정) / 한국: ECOS 161Y006 / M / BBHA00 "M2(평잔, 원계열)" — 한국은행 발표 증가율과 같은 원계열 전년동월비

8. **네이버 주가** — 2026-12-04 추가. Yahoo `035420.KS`(원, 소수 0자리, 한국 증시 그룹). 데이터 2002-10부터(코스닥 상장, 2008-11 코스피 이전), 2018-10 액면분할 5:1 반영된 수정주가. 폴백 없음(ECOS/FRED에 개별 종목 없음)

9. **한국 수출·수입액(월별)** — 2026-12-13 추가(id `kr_trade`). 한 그래프에 두 선. ECOS 901Y118 "수출입 총괄"(통관기준) / M / T002 수출금액·T004 수입금액, 원단위 천불 → config `"scale": 0.00001`로 억달러. 2000-01부터
   - 여러 계열 지표: config `"lines": [{"label", <소스 필드 덮어쓰기>}, ...]` (`"series"`는 FRED 코드 키라 쓰지 않음). `fetch_multi()`가 계열별로 받아 날짜가 모두 있는 점만 합침
   - 데이터 파일 점 형식이 `["YYYY-MM-DD", v1, v2]`로 확장됨. index.json에 `series_labels`/`last_values`/`prev_values` 추가(`last_value`는 첫 계열)
   - app.js는 `series_labels`가 2개 이상이면 계열별 값 줄·선·표 열을 그림. 색은 `--series-1`(파랑), `--series-2`(주황)

10. **10대 도시 핵심 상권 상가 공실률(분기)** — 2026-12-18 추가(id `retail_vacancy_10`). 한 그래프에 10개 선
   - 출처: 한국부동산원 R-ONE Open API `SttsApiTblData.do`, 통계표 `T249633134845544`(임대동향 지역별 공실률(2024년3분기~)_중대형 상가), 주기 `QY`, 상권은 `CLS_ID`
   - source `rone`(`fetch_rone()`): 인증키 없이도 응답하지만 한 번에 5건만 줘서 연도별(`START_WRTTIME=YYYY01`~`YYYY12`)로 나눠 받음. Secret `REB_API_KEY`가 있으면 한 번에 받음(현재 미등록, 없어도 동작)
   - 상권 선택(인구 상위 10개 시): 서울 명동 520007, 부산 서면/전포 520081, 인천 구월 520106, 대구 동성로중심 520093, 대전 둔산 520125, 광주 금남로/충장로 520113, 수원 인계동 520166, 울산 삼산동 520132, 용인 용인수지 520163, 고양 고양시청 520141
   - 2024년 3분기 표본 개편 이후 표만 사용(이전 표는 상권 구획이 달라 잇지 않음). 2026-12 기준 API 최신은 2026년 2분기
   - GitHub Actions 러너에서 부동산원 서버가 연결을 끊는 경우가 잦음(2026-12-18 첫 수집 3회 연속 실패, 단발 진단 요청은 성공). 재시도 4회 + 요청 간격 1초. 실패해도 `data/retail_vacancy_10.json`을 유지하고, index에 값이 없으면 그 파일에서 최신값을 채움(카드에는 '최근 수집 실패 · 이전 값 표시'). 첫 데이터 파일은 클라우드 작업 환경에서 받아 커밋함
   - 화면: 계열 5개 이상이면 카드가 두 칸 폭(`.card.wide`)이고 값 줄이 격자. 색은 `--series-1`~`--series-8` 고정 순서, 9·10번은 1·2번 색 점선. 점 16개 이하면 관측점 표시

11. **경기 방향 지표 3종** — 2026-12-20 추가. 원/달러 환율(usdkrw)은 이미 있어 제외
   - 경기선행지수 순환변동치(id `kr_cli_cycle`): ECOS 901Y067 / M / I16E (2020=100), 경기 그룹
   - 소비자물가 상승률(id `kr_cpi_yoy`): ECOS 901Y009 / M / 0 총지수(2020=100) → `transform:"yoy"`, 물가 그룹
   - 장단기 금리차(id `kr_term_spread`): ECOS 817Y002 / D 국고채10년 010210000 − 3년 010200000. config `"diff": [A, B]`(각각 소스 필드 덮어쓰기) → `fetch_diff()`가 같은 날짜끼리 A−B 한 계열로 저장

12. **분류 탭 4개** — 2026-12-20 추가. 화면 상단에 `전체 / 증시·원자재 / 금리·환율·통화 / 경기·물가 / 부동산` 탭(선택한 탭은 localStorage `tab`에 저장)
   - 탭 정의는 `assets/app.js`의 `TABS`(그룹 → 탭). 지표는 config `"tab"`(market | rates | economy | realty)이 있으면 그것, 없으면 `group`으로 탭을 정함
   - **새 지표를 추가할 때는 반드시 4개 탭 중 하나에 들어가게 할 것**: 기존 그룹을 쓰거나, 새 그룹이면 config에 `"tab"`을 넣거나 `TABS.groups`에 그룹을 추가. 어느 탭에도 안 맞으면 '전체'에만 보임

13. **원/엔 환율(100엔)** — 2026-12-21 추가(id `jpykrw`, 환율 그룹 → 금리·환율·통화 탭). config에서 usdkrw 바로 다음이라 달러 환율 그래프 밑에 표시
   - Yahoo `JPYKRW=X`(1엔당 원) × config `"scale": 100` → 100엔당 원
   - 폴백·백필: ECOS 731Y001 / D / 0000002 "원/일본엔(100엔)" 매매기준율(이미 100엔당)
   - 폴백에 `"scale"`이 있으면 `fetch_one()`이 폴백 원자료에 `fb.scale / ind.scale`을 곱해, 이후 ind.scale을 곱해도 최종 단위가 맞게 함(`"scale": 1` = 폴백 원자료가 이미 최종 단위). 백필 점에는 ind.scale이 적용되지 않으므로 백필 소스는 최종 단위여야 함

14. **아파트 주간 매매가격지수(서울·대구)** — 2026-12-25 추가(id `seoul_apt_weekly`, `daegu_apt_weekly`, 부동산 탭). 기존 월간 실거래가격지수(ECOS 901Y089)는 발표가 약 2개월 늦어 기준일이 뒤처져 보이므로 매주 발표되는 지수를 위에 추가하고, 월간 카드는 이름에 "월간"을 붙여 유지
   - 출처: R-ONE `T244183132827305` "(주) 매매가격지수", 주기 `WK`, 항목 10001, 지역 서울 50008·대구 50150. 2012-05-07부터, 기준시점 2026.07.06=100
   - `fetch_rone_weekly()`: 최신 구간은 매번 3주 겹쳐 받아 정정을 반영하고, 과거는 실행 1회당 최대 15주씩 이어 받음(키 없는 조회는 1회 5건). Secret `REB_API_KEY`가 있으면 한 번에 받음
   - 기준시점이 바뀌면 저장된 과거 값을 겹치는 주의 비율로 환산하고 로그에 경고를 남김 → config 이름의 기준시점을 고칠 것
   - 시점 ID는 ISO 주차가 아님(`_rone_week_id()` 참고)
   - 부동산원 서버가 느릴 때를 대비해 Actions 제한 시간을 10분 → 20분으로 늘림

15. **코픽스 잔액·신잔액 기준** — 2026-12-30 추가. 기존 `cofix` 카드를 세 선(신규취급액·잔액·신잔액)으로 확장
   - 같은 공시 표의 열을 config `"col"`(new | balance | new_balance)로 고름. 표는 실행 1회에 한 번만 받음(`_kfb_cofix_table()` 캐시)
   - config `"allow_gaps": true`: 첫 계열의 날짜를 모두 쓰고 값이 없는 계열은 `null`로 저장(신잔액 기준은 2019년 도입). 없으면 기존처럼 모든 계열에 값이 있는 날짜만 저장

## 완료 상태
1~5번 전부 완료(2026-11-21). 매시 7분 GitHub Actions가 자동 수집·커밋, GitHub Pages가 서빙. 추가로 필요한 조치가 보이면 이 섹션 위에 새 작업으로 추가.

## 미리보기
`python tools/make_sample_data.py` 후 `python -m http.server` → `/?sample=1`
