# -*- coding: utf-8 -*-
"""特易采购商 → 公司表 批量拉取

按 中国HS6 × 13国 组合，调 /importer/Search 拉采购商，落 teyi_importer_company。
支持断点续跑（teyi_hs6_task_progress）。接口单次硬上限 20 条，靠 pageIndex 翻到 total 为止。

用法:
  py -3 teyi_company_puller.py                       # 默认: 6位子目 × 13国, 每组合只取1页(20家)
  py -3 teyi_company_puller.py --level hs4           # 4位品目级, 组合数从6.4万降到1.36万
  py -3 teyi_company_puller.py --pages 0             # 每组合翻到 total 为止(全量, 慎用)
  py -3 teyi_company_puller.py --country 越南 --code 392690  # 只跑单个组合,调试用
"""
import argparse
import csv
import json
import math
import os
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import pymysql

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "spiders", "googleMapSearch"))
import supplier_search as ss  # noqa: E402
from supplier_search import get_access_token, search_importers  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DB_CONF = dict(host=os.getenv("TEYI_RDS_HOST", "localhost"), port=3306,
               user=os.getenv("TEYI_RDS_USER", ""), password=os.getenv("TEYI_RDS_PWD", ""),
               database="reptile_data", charset="utf8mb4")

# 首批 13 国 —— 特易 countryId 取自 util/country_id.json
COUNTRIES = [
    ("中国", 43), ("沙特阿拉伯", 176), ("阿联酋", 212), ("泰国", 200),
    ("马来西亚", 124), ("韩国", 105), ("土耳其", 206), ("印度尼西亚", 96),
    ("越南", 220), ("澳大利亚", 11), ("阿根廷", 8), ("埃及", 61), ("蒙古", 136),
]

# 扩容 15 国 —— 按 Search 接口两章(84机械+39塑料)合计体量排序，均为 data/country_probe.json 实测
EXTRA_COUNTRIES = [
    ("美国", 214), ("俄罗斯联邦", 171), ("印度", 94), ("英国", 213),
    ("哈萨克斯坦", 106), ("厄瓜多尔", 60), ("巴西", 27), ("墨西哥", 131),
    ("乌兹别克斯坦", 217), ("乌克兰", 211), ("哥斯达黎加", 50), ("秘鲁", 163),
    ("加拿大", 37), ("菲律宾", 164), ("玻利维亚", 23),
]

# 扩容第二批 20 国 —— 排除已跑 28 国后按两章合计体量排序的前 20 名
BATCH2_COUNTRIES = [
    ("加纳", 77), ("德国", 76), ("哥伦比亚", 46), ("巴拿马", 160), ("波兰", 166),
    ("乌干达", 210), ("坦桑尼亚", 199), ("尼日利亚", 149), ("巴基斯坦", 156),
    ("肯尼亚", 107), ("新加坡", 180), ("孟加拉国", 16), ("斯里兰卡", 188),
    ("智利", 42), ("尼泊尔", 142), ("白俄罗斯", 34), ("法国", 69), ("日本", 103),
    ("埃塞俄比亚", 65), ("亚美尼亚", 9),
]

PAGE_SIZE = 20          # 接口硬上限
_token_lock = threading.Lock()
_headers_cache = {}


def connect(retries=6, base_delay=3):
    """带重试的数据库连接。阿里云 RDS 偶发连接超时，一次失败不该带走整个进程。"""
    last = None
    for i in range(retries):
        try:
            return pymysql.connect(connect_timeout=15, read_timeout=90,
                                   write_timeout=90, autocommit=False, **DB_CONF)
        except Exception as e:
            last = e
            time.sleep(base_delay * (i + 1))
    raise last


def get_headers(force_refresh=False):
    """取 headers。force_refresh 仅在确认 token 失效(1004)时使用。

    特易 OAuth 是单活跃 token：新取一个，旧的立刻失效。所以多个线程同时
    刷新会互相顶掉，这里用一个最小间隔兜底——60 秒内只允许刷新一次，
    其它线程直接复用刚刷好的 headers。
    """
    with _token_lock:
        now = time.time()
        if not force_refresh and "h" in _headers_cache:
            return _headers_cache["h"]
        if force_refresh and "h" in _headers_cache:
            if now - _headers_cache.get("ts", 0) < 60:
                return _headers_cache["h"]
        ss._cached_token = None
        ss._token_expire_at = 0.0
        tok = get_access_token()
        _headers_cache["h"] = {"Authorization": "Bearer {}".format(tok)}
        _headers_cache["ts"] = time.time()
        return _headers_cache["h"]


def load_codes(level):
    """按层级读编码池，并**按类目优先级排序**（可用章全部在前，边缘章在后）。

    接口 hsCode 支持前缀，2位章/4位品目/6位子目都能查。
      level=chapter : 74 个 2 位章
      level=hs4     : 1046 个 4 位品目
      level=hs6     : 4923 个 6 位子目
    返回 [(code, grade, chapter)]，grade 为 '可用'/'边缘'，顺序即抓取优先级。
    """
    if level == "hs6":
        path, col, ln = os.path.join(BASE_DIR, "_out", "hs_level3_子目.csv"), "子目编码", 6
    else:
        path, col, ln = os.path.join(BASE_DIR, "_out", "hs_level2_品目.csv"), \
            "章编码" if level == "chapter" else "品目编码", 2 if level == "chapter" else 4
    out = []
    seen = set()
    with open(path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            code = (row.get(col) or "").strip()
            if len(code) != ln or code in seen:
                continue
            seen.add(code)
            grade = (row.get("分类") or "").strip()
            ch = (row.get("章编码") or "").strip()
            out.append((code, grade, ch))
    out.sort(key=lambda x: (0 if x[1] == "可用" else 1, x[2], x[0]))
    return out


def ensure_progress_table(conn):
    pass


def load_pending(conn, pages_cap, codes, countries):
    """返回待跑组合 [(country_zh, country_id, code, grade, chapter)]。

    已完成/达到页数上限的跳过。顺序为 类目优先：可用章全部在前、边缘章在后，
    同一类目下再按国家展开。
    """
    cur = conn.cursor()
    cur.execute("SELECT country_id, hs6, fetched_page, status FROM teyi_hs6_task_progress")
    done = {}
    for cid, hs6, fp, st in cur.fetchall():
        done[(cid, hs6)] = (fp or 0, st)
    out = []
    for code, grade, ch in codes:
        for zh, cid in countries:
            fp, st = done.get((cid, code), (0, "pending"))
            if st == "done":
                continue
            if pages_cap and fp >= pages_cap:
                continue
            out.append((zh, cid, code, grade, ch))
    return out


def upsert_company(conn, rows, country_zh, hs6, task_date):
    """一条 = 一家公司在一个HS下的业务关系，全部落库，不去重业务关系。

    同时维护两张表：
      teyi_importer_company_hs  业务关系表(主表) —— 每个 (国家,公司,HS) 一条
      teyi_importer_company     公司表(聚合) —— 每个 (国家,公司) 一条，hs6_list 汇总业务
    """
    cur = conn.cursor()
    n_new = 0
    level = len(hs6)
    for rank, r in enumerate(rows, 1):
        tcode = (r.get("TCode") or "").strip()
        name = (r.get("name") or "").strip()
        if not tcode or not name:
            continue
        cid = r.get("countryId") or 0
        rel = r.get("relatedCount") or 0
        tot = r.get("totalCount") or 0
        mtd = r.get("maxTradeDate") or None
        rhc = (r.get("relatedHsCode") or "")[:255]
        prod = (r.get("relatedProduct") or "")[:1000]

        cur.execute(
            """INSERT INTO teyi_importer_company_hs
               (country_id, tcode, hs_code, hs_level, company_name, country_zh,
                related_count, total_count, max_trade_date, related_hs_code,
                related_product, rank_in_hs, task_date)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE
                 company_name = VALUES(company_name),
                 related_count = VALUES(related_count),
                 total_count   = GREATEST(total_count, VALUES(total_count)),
                 max_trade_date = GREATEST(COALESCE(max_trade_date,'1000-01-01'),
                                           COALESCE(VALUES(max_trade_date),'1000-01-01')),
                 related_hs_code = CASE WHEN VALUES(related_hs_code)='' THEN related_hs_code
                                        ELSE VALUES(related_hs_code) END,
                 related_product = CASE WHEN VALUES(related_product)='' THEN related_product
                                        ELSE VALUES(related_product) END,
                 rank_in_hs = VALUES(rank_in_hs),
                 update_time = NOW()""",
            (cid, tcode, hs6, level, name, country_zh, rel, tot, mtd, rhc, prod,
             rank, task_date))
        n_new += cur.rowcount

        cur.execute(
            """INSERT INTO teyi_importer_company
               (tcode, company_name, country_id, country_zh, first_hs6,
                related_count, total_count, max_trade_date,
                related_hs_code, related_product, hs6_list, hit_count, task_date)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s)
               ON DUPLICATE KEY UPDATE
                 company_name = VALUES(company_name),
                 related_count = GREATEST(related_count, VALUES(related_count)),
                 total_count   = GREATEST(total_count, VALUES(total_count)),
                 max_trade_date = GREATEST(COALESCE(max_trade_date,'1000-01-01'),
                                           COALESCE(VALUES(max_trade_date),'1000-01-01')),
                 related_hs_code = CASE WHEN VALUES(related_hs_code) IS NULL
                                        OR VALUES(related_hs_code)='' THEN related_hs_code
                                        ELSE VALUES(related_hs_code) END,
                 related_product = CASE WHEN VALUES(related_product) IS NULL
                                        OR VALUES(related_product)='' THEN related_product
                                        ELSE VALUES(related_product) END,
                 hit_count = CASE
                     WHEN FIND_IN_SET(VALUES(first_hs6), COALESCE(hs6_list,'')) > 0 THEN hit_count
                     ELSE hit_count + 1 END,
                 hs6_list = CASE
                     WHEN hs6_list IS NULL OR hs6_list='' THEN VALUES(first_hs6)
                     WHEN FIND_IN_SET(VALUES(first_hs6), hs6_list) > 0 THEN hs6_list
                     ELSE CONCAT(hs6_list, ',', VALUES(first_hs6)) END,
                 update_time = NOW()""",
            (tcode, name, cid, country_zh, hs6, rel, tot, mtd, rhc, prod, hs6, task_date))
    return n_new


def fetch_one(zh, cid, hs6, start_page, pages_cap, task_date):
    """抓一个 (国家, 编码) 组合，从 start_page 起补到 pages_cap 页；pages_cap=0 表示翻到 total 为止。

    遇到 code=1004(签名验证错误/token 失效) 时强制刷新 token 并重试一次。
    """
    h = get_headers()
    got = 0
    total = 0
    reqs = 0
    page = start_page + 1
    retried = False
    while True:
        if pages_cap and page > pages_cap:
            break
        resp = search_importers(hs_code=hs6, country_id=cid, page_index=page,
                                page_size=PAGE_SIZE, sort_field="relatedCount",
                                sort_type="desc", headers=h)
        reqs += 1
        code = (resp or {}).get("code")
        if code == 1004 and not retried:
            retried = True
            h = get_headers(force_refresh=True)
            continue
        if not resp or code != 200:
            return zh, cid, hs6, page - 1, got, total, "接口失败 code={}".format(
                code), reqs
        data = resp.get("data") or {}
        total = data.get("total") or 0
        rows = data.get("result") or []
        if not rows:
            break
        conn = connect()
        try:
            got += upsert_company(conn, rows, zh, hs6, task_date)
            conn.commit()
        finally:
            conn.close()
        if len(rows) < PAGE_SIZE:
            page += 1
            break
        if pages_cap and page >= pages_cap:
            page += 1
            break
        if page >= math.ceil(total / PAGE_SIZE):
            page += 1
            break
        page += 1
        time.sleep(0.15)
    return zh, cid, hs6, page - 1, got, total, None, reqs


def mark_progress(conn, zh, cid, hs6, fetched_page, fetched_rows, total, status, err):
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO teyi_hs6_task_progress
           (country_id, country_zh, hs6, total_in_teyi, fetched_page, fetched_rows, status, err_msg)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
           ON DUPLICATE KEY UPDATE
             total_in_teyi = GREATEST(total_in_teyi, VALUES(total_in_teyi)),
             fetched_page = VALUES(fetched_page),
             fetched_rows = fetched_rows + VALUES(fetched_rows),
             status = VALUES(status),
             err_msg = VALUES(err_msg)""",
        (cid, zh, hs6, total, fetched_page, fetched_rows, status, (err or "")[:500]))
    conn.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", choices=["chapter", "hs4", "hs6"], default="hs6",
                    help="编码粒度: chapter=74章 hs4=1046品目 hs6=4923子目")
    ap.add_argument("--pages", type=int, default=1,
                    help="每组最多取几页(每页20家)。默认1页，0=不限翻到 total 为止")
    ap.add_argument("--workers", type=int, default=8, help="并发数")
    ap.add_argument("--country", type=str, default=None,
                    help="只跑指定国家中文名，逗号分隔多个，如 美国,印度")
    ap.add_argument("--batch", choices=["base", "extra", "batch2"], default=None,
                    help="国家批次: base=首批13国 extra=扩容15国 batch2=扩容第二批20国")
    ap.add_argument("--code", type=str, default=None, help="只跑指定编码(章/品目/子目)")
    ap.add_argument("--grade", choices=["可用", "边缘", "全部"], default="全部",
                    help="只跑某档类目,默认全部(可用在前)")
    ap.add_argument("--skip-chapter", type=str, default=None,
                    help="跳过指定章，逗号分隔，如 04,07,08 或 15-22")
    ap.add_argument("--dry", action="store_true", help="只统计组合数不实跑")
    args = ap.parse_args()

    codes = load_codes(args.level)
    if args.grade != "全部":
        codes = [c for c in codes if c[1] == args.grade]
    if args.skip_chapter:
        skip = set()
        for part in args.skip_chapter.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                skip.update("%02d" % i for i in range(int(a), int(b) + 1))
            else:
                skip.add("%02d" % int(part))
        before = len(codes)
        codes = [c for c in codes if c[2] not in skip]
        print("跳过章: {}  编码 {} -> {}".format(
            ",".join(sorted(skip)), before, len(codes)))

    pool = COUNTRIES + EXTRA_COUNTRIES + BATCH2_COUNTRIES
    countries = COUNTRIES
    if args.batch == "extra":
        countries = EXTRA_COUNTRIES
    elif args.batch == "batch2":
        countries = BATCH2_COUNTRIES
    elif args.batch == "base":
        countries = COUNTRIES
    elif args.batch is None and args.country is None:
        countries = COUNTRIES
    if args.country:
        want = [x.strip() for x in args.country.split(",") if x.strip()]
        by_name = {n: c for n, c in pool}
        missing = [w for w in want if w not in by_name]
        if missing:
            print("未知国家: {}  可用: {}".format("、".join(missing), "、".join(by_name)))
            return
        countries = [(w, by_name[w]) for w in want]
    if args.code:
        codes = [c for c in codes if c[0] == args.code]

    conn = connect()
    pending = load_pending(conn, args.pages, codes, countries)

    n_usable = sum(1 for c in codes if c[1] == "可用")
    print("粒度: {}  编码数: {} (可用{} / 边缘{})  国家数: {}  组合总数: {}".format(
        args.level, len(codes), n_usable, len(codes) - n_usable,
        len(countries), len(codes) * len(countries)))
    print("本次待跑: {} 个组合 (每组合{})".format(
        len(pending), "不限页，翻到 total 为止" if args.pages == 0 else "最多 {} 页 = {} 家".format(
            args.pages, args.pages * PAGE_SIZE)))
    print("执行顺序: 类目优先 —— 先跑可用章全部，再跑边缘章")
    if args.dry:
        for code, grade, ch in codes[:5]:
            print("  样例: 章{} {} {}".format(ch, grade, code))
        conn.close()
        return

    task_date = datetime.now().strftime("%Y-%m-%d")
    t0 = time.time()
    done_n = 0
    err_n = 0
    tot_rows = 0
    req_n = 0

    def job(item):
        zh, cid, code, grade, ch = item
        start = 0
        try:
            c = connect()
            try:
                cur = c.cursor()
                cur.execute("SELECT fetched_page FROM teyi_hs6_task_progress "
                            "WHERE country_id=%s AND hs6=%s", (cid, code))
                r = cur.fetchone()
                start = r[0] if r else 0
            finally:
                c.close()
        except Exception as e:
            return zh, cid, code, start, 0, 0, "读进度失败 {}".format(e)[:200], 0
        try:
            return fetch_one(zh, cid, code, start, args.pages, task_date)
        except Exception as e:
            return zh, cid, code, start, 0, 0, "抓取异常 {}".format(e)[:200], 0

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(job, it): it for it in pending}
        for i, fu in enumerate(as_completed(futs), 1):
            try:
                zh, cid, hs6, fp, got, total, err, reqs = fu.result()
            except Exception as e:
                err_n += 1
                print("[{}/{}] 异常 {}: {}".format(i, len(pending), futs[fu], e))
                continue
            req_n += reqs
            if err:
                print("[{}/{}] 失败 {}: {}".format(i, len(pending), futs[fu], err))
            try:
                c2 = connect()
                try:
                    mark_progress(c2, zh, cid, hs6, fp, got, total,
                                  "failed" if err else "done", err)
                finally:
                    c2.close()
            except Exception as e:
                err_n += 1
                print("[{}/{}] 写库失败 {}: {}".format(i, len(pending), futs[fu], e))
                continue
            if err:
                err_n += 1
            else:
                done_n += 1
                tot_rows += got
            if i % 20 == 0 or i == len(pending):
                el = time.time() - t0
                it = futs[fu]
                print("[{}/{}] 完 {} 败 {} 关系行 {} 请求 {} | {:.0f}s | 当前 章{} {} {}".format(
                    i, len(pending), done_n, err_n, tot_rows, req_n, el,
                    it[4], it[3], it[2]))

    conn.close()
    print("\n完成: 成功 {} 组合, 失败 {} 组合, 业务关系新增/更新 {} 行, 耗时 {:.0f}s".format(
        done_n, err_n, tot_rows, time.time() - t0))


if __name__ == "__main__":
    main()
