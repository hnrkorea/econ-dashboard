import json, time, requests, socket
from pathlib import Path
UA = {"User-Agent": "Mozilla/5.0 (econ-dashboard; +https://github.com)"}
q = "/r-one/openapi/SttsApiTblData.do?Type=json&STATBL_ID=T249633134845544&DTACYCLE_CD=QY&CLS_ID=520007&START_WRTTIME=202601&END_WRTTIME=202612"
out = {}
try:
    out["dns"] = socket.gethostbyname_ex("www.reb.or.kr")[2]
except Exception as e:
    out["dns"] = str(e)
for name, url, hdr in [
    ("https_ua", "https://www.reb.or.kr" + q, UA),
    ("https_browser", "https://www.reb.or.kr" + q, {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept": "application/json,*/*"}),
    ("http", "http://www.reb.or.kr" + q, UA),
    ("https_root", "https://reb.or.kr" + q, UA),
    ("portal_home", "https://www.reb.or.kr/r-one/portal/main/indexPage.do", UA),
    ("ecos_ctrl", "https://ecos.bok.or.kr/api/StatisticTableList/sample/json/kr/1/1/", UA),
]:
    t = time.time()
    try:
        r = requests.get(url, headers=hdr, timeout=45)
        out[name] = {"status": r.status_code, "sec": round(time.time() - t, 1), "body": r.text[:200]}
    except Exception as e:
        out[name] = {"error": str(e)[:200], "sec": round(time.time() - t, 1)}
Path("data/diag_reb.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(out)
