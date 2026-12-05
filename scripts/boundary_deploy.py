"""행사 경계 시각이 지나면 배포를 실행한다.

행사 제목, 설명, 배너처럼 기간에 따라 바뀌는 내용은 빌드할 때 정해진다. deploy.yml의 매일 3번 cron은
GitHub 예약 실행이 몇 시간씩 늦어서 행사 시작과 종료 반영이 늦는다. 15분마다 도는 promo-schedule 워크플로가
이 스크립트를 실행해 history.yaml의 show_from, start, end 가운데 마지막 배포 뒤에 지난 시각이 있으면
deploy.yml을 실행한다.

  python3 scripts/boundary_deploy.py            확인하고 필요하면 배포를 실행한다
  python3 scripts/boundary_deploy.py --dry-run  실행하지 않고 판단만 출력한다
  PROMO_NOW=2026-12-05T00:30:00Z ...            현재 시각을 바꿔 확인한다

GH_TOKEN이 필요하다(actions: read, write). PyYAML 없이 동작하도록 시각만 정규식으로 읽는다.
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess

HIST = "data/promo/history.yaml"
KEYS = ("show_from", "start", "end")


def utc(s):
    """날짜만 있으면 UTC 자정으로 읽는다. hugo.toml에 timeZone이 없어서 Hugo도 그렇게 읽는다."""
    if len(s) == 10:
        s += "T00:00:00Z"
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc)


def boundaries():
    val = r'\d{4}-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)?)?'
    pat = re.compile(r'^\s*(?:-\s+)?(' + "|".join(KEYS) + r'):\s*"?(' + val + r')"?\s*$', re.M)
    return sorted({(utc(v), k) for k, v in pat.findall(open(HIST, encoding="utf-8").read())})


def last_deploy():
    """성공했거나 아직 끝나지 않은 deploy.yml 실행 중 가장 늦게 만들어진 시각"""
    out = subprocess.run(
        ["gh", "run", "list", "--workflow", "deploy.yml", "--limit", "20",
         "--json", "createdAt,status,conclusion"],
        check=True, text=True, capture_output=True).stdout
    times = [utc(r["createdAt"]) for r in json.loads(out)
             if r["status"] != "completed" or r["conclusion"] == "success"]
    return max(times) if times else None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    now = utc(os.environ["PROMO_NOW"]) if os.environ.get("PROMO_NOW") else dt.datetime.now(dt.timezone.utc)
    last = last_deploy()
    if last is None:
        print("배포 기록을 찾지 못해 건너뛴다")
        return
    crossed = [(t, k) for t, k in boundaries() if last < t <= now]
    print(f"마지막 배포 {last:%Y-%m-%dT%H:%M:%SZ}, 지금 {now:%Y-%m-%dT%H:%M:%SZ}")
    if not crossed:
        print("마지막 배포 뒤에 지난 행사 경계가 없다")
        return
    for t, k in crossed:
        print(f"지난 경계: {k} {t:%Y-%m-%dT%H:%M:%SZ}")
    if a.dry_run:
        print("dry-run이라 배포를 실행하지 않는다")
        return
    subprocess.run(["gh", "workflow", "run", "deploy.yml", "--ref", "main"], check=True)
    print("배포를 실행했다")


if __name__ == "__main__":
    main()
