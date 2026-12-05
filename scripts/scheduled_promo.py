"""공식 페이지가 열리기 전에 받은 행사를 시작 시각에 맞춰 적용한다.

변경분은 저장소에 올리지 않고 GitHub 비밀값 PENDING_PROMO에 넣어 둔다. 공개 저장소라서 브랜치에 올리면 미리 공개된다.

  pack   로컬 브랜치의 변경분으로 비밀값 내용을 만든다(표준 출력, base64).
         python3 scripts/scheduled_promo.py pack --ref octflash26 --due 2026-10-28T00:00:00Z \
             --page https://.../a/ --page https://.../b/ --fx 1325.28 2026-10-26 | gh secret set PENDING_PROMO
  apply  워크플로가 15분마다 실행한다. 시작 시각이 지났고 history.yaml에 아직 없는 항목만 적용한다.

이미 있는 항목을 고치는 변경(값이나 문구 수정)은 새 행사 이름이 없으므로 --marker와 --name을 준다.
  --marker  변경분이 history.yaml에 더하는 문자열. 이 문자열이 이미 있으면 적용된 것으로 보고 건너뛴다
  --name    적용 뒤 로그에 쓸 이름

변경분 안의 자리표시자는 적용할 때 채운다.
  __LF_PAGE__, __LF_PAGE_ENC__  --page 목록에서 처음으로 열린 주소(뒤의 것은 URL 인코딩)
                                200이어도 암호 입력 화면이거나 다른 주소로 넘어가면 열리지 않은 것으로 본다
  __USD_KRW__, __FX_DATE__      적용 시점의 Frankfurter 환율. 받지 못하면 --fx 값

실행 기록은 공개다. 적용 전에는 행사 이름, 시각, 내용을 출력하지 않는다.
"""
import argparse
import base64
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

HIST = "data/promo/history.yaml"
UA = {"User-Agent": "Mozilla/5.0 (promo.kuberneteslab.dev promo-schedule)"}


def git(*args, **kw):
    return subprocess.run(["git", *args], check=True, text=True, capture_output=True, **kw).stdout


def pack(a):
    patch = git("diff", f"{a.base}...{a.ref}")
    if not patch:
        sys.exit("변경분이 없다")
    message = git("log", "-1", "--format=%B", a.ref).strip()
    if a.marker:
        added = [l for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++")]
        if not any(a.marker in l for l in added):
            sys.exit("--marker 문자열이 변경분의 추가된 줄에 없다")
        if not a.name:
            sys.exit("--marker를 쓰면 --name도 준다")
        name = a.name
    else:
        names = [l.split('"')[1] for l in patch.splitlines() if l.startswith('+    name: "')]
        if len(names) != 1:
            sys.exit("변경분에서 행사 이름(name)을 하나만 찾아야 한다. 기존 항목 수정이면 --marker와 --name을 준다")
        name = names[0]
    item = {
        "name": name,
        "due": a.due,
        "pages": a.page,
        "fx_fallback": {"usd_krw": a.fx[0], "fx_date": a.fx[1]},
        "message": message,
        "patch": patch,
    }
    if a.marker:
        item["marker"] = a.marker
    print(base64.b64encode(json.dumps([item], ensure_ascii=False).encode()).decode())


def utc(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def first_open(pages):
    for url in pages:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                body = r.read().decode("utf-8", "replace")
                moved = urllib.parse.urlparse(r.url).path.rstrip("/") != urllib.parse.urlparse(url).path.rstrip("/")
                if r.status == 200 and not moved and "post-password-form" not in body:
                    return url
        except Exception:
            pass
    return None


def fx(fallback):
    try:
        with urllib.request.urlopen("https://api.frankfurter.dev/v1/latest?base=USD&symbols=KRW", timeout=30) as r:
            d = json.load(r)
        return str(d["rates"]["KRW"]), d["date"]
    except Exception:
        return str(fallback["usd_krw"]), fallback["fx_date"]


def apply(a):
    raw = os.environ.get("PENDING_PROMO", "").strip()
    if not raw:
        print("예약 없음")
        return
    items = json.loads(base64.b64decode(raw))
    now = utc(os.environ["PROMO_NOW"]) if os.environ.get("PROMO_NOW") else dt.datetime.now(dt.timezone.utc)
    applied = []
    for it in sorted(items, key=lambda x: x["due"]):
        done = it.get("marker") or f'name: "{it["name"]}"'
        if done in open(HIST, encoding="utf-8").read():
            continue
        if now < utc(it["due"]):
            print("대기 중")
            continue
        page = first_open(it["pages"])
        if not page:
            print("행사 페이지가 아직 열리지 않아 다음 실행에서 다시 확인한다")
            continue
        rate, date = fx(it["fx_fallback"])
        patch = (it["patch"]
                 .replace("__LF_PAGE_ENC__", urllib.parse.quote(page, safe=""))
                 .replace("__LF_PAGE__", page)
                 .replace("__USD_KRW__", rate)
                 .replace("__FX_DATE__", date))
        git("apply", "--index", "-", input=patch)
        git("commit", "-q", "-m", it["message"])
        applied.append(it["name"])
        print(f"적용: {it['name']} (페이지 {page}, 환율 {rate} {date})")
    if not applied:
        return
    if a.dry_run:
        print(git("diff", "--stat", f"HEAD~{len(applied)}"))
        return
    git("push", "origin", "HEAD:main")
    subprocess.run(["gh", "workflow", "run", "deploy.yml", "--ref", "main"], check=True)
    print("푸시하고 배포를 실행했다")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    pk = sub.add_parser("pack")
    pk.add_argument("--ref", required=True)
    pk.add_argument("--base", default="origin/main")
    pk.add_argument("--due", required=True)
    pk.add_argument("--page", action="append", required=True)
    pk.add_argument("--fx", nargs=2, required=True, metavar=("USD_KRW", "FX_DATE"))
    pk.add_argument("--marker")
    pk.add_argument("--name")
    ap = sub.add_parser("apply")
    ap.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    pack(a) if a.cmd == "pack" else apply(a)


if __name__ == "__main__":
    main()
