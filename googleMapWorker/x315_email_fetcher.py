"""格兰德(x315.cn) 企业邮箱补全器。

流程：先过 company_email_cache 缓存 → 未命中再查格兰德 → 结果回写缓存。

格兰德链路（已逆向）：
  登录 POST/GET /cms/phone/phoneLogin?phone=&pwd=   -> {"code":"200","token":"..."}
  搜索 POST   /cms/company/getSearchSource          -> data.detail[].id / entity_name_en
  详情 GET    /searchworld/{id}                     -> 隐藏域 detailContactEmailglStr / detailContactPhoneglStr

用法：
  python -u x315_email_fetcher.py --limit 200
  python -u x315_email_fetcher.py --country 土耳其 --limit 100
  python -u x315_email_fetcher.py --company "UBC KIMYA"      # 单条调试
  python -u x315_email_fetcher.py --retry-failed             # 重跑失败态
  python -u x315_email_fetcher.py --stats                    # 只看缓存统计
"""

import argparse
import difflib
import html as htmlmod
import json
import os
import random
import re
import sys
import threading
import time

import pymysql
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE_DIR, "_out")
os.makedirs(OUT_DIR, exist_ok=True)

DB_CONF = dict(host=os.getenv("TEYI_RDS_HOST", "localhost"), port=3306,
               user=os.getenv("TEYI_RDS_USER", ""), password=os.getenv("TEYI_RDS_PWD", ""),
               database="reptile_data", charset="utf8mb4")

X315_BASES = ["https://m.x315.cn", "https://www.x315.cn"]
X315_BASE = X315_BASES[0]
X315_PHONE = os.getenv("X315_PHONE", "")
X315_PWD = os.getenv("X315_PWD", "")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_local = threading.local()
_token_lock = threading.Lock()


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + str(msg), flush=True)


def connect(retries=6, base_delay=3):
    last = None
    for i in range(retries):
        try:
            return pymysql.connect(connect_timeout=15, read_timeout=90,
                                   write_timeout=90, autocommit=False, **DB_CONF)
        except Exception as e:
            last = e
            time.sleep(base_delay * (i + 1))
    raise last


def name_key(name):
    """公司名归一化：小写、去标点空格，用于缓存去重。"""
    s = (name or "").lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)
    return s[:255]


def get_session():
    """每线程一个 requests.Session，各自登录拿 token。"""
    global X315_BASE
    s = getattr(_local, "s", None)
    if s is not None:
        return s
    with _token_lock:
        s = getattr(_local, "s", None)
        if s is not None:
            return s
        last_err = None
        for base in X315_BASES:
            try:
                sess = requests.Session()
                sess.headers.update({"User-Agent": UA,
                                     "Referer": base + "/searchworld",
                                     "Origin": base})
                sess.get(base + "/", timeout=40)
                r = sess.get(base + "/cms/phone/phoneLogin",
                             params={"phone": X315_PHONE, "pwd": X315_PWD},
                             timeout=40)
                if r.status_code == 403:
                    last_err = "{} 403".format(base)
                    continue
                j = r.json()
                if str(j.get("code")) != "200" or not j.get("token"):
                    last_err = "{} 登录失败 {}".format(base, r.text[:120])
                    continue
                tok = j["token"]
                sess.cookies.set("token", tok, domain=".x315.cn")
                sess.headers.update({"token": tok})
                X315_BASE = base
                _local.s = sess
                log("格兰德登录成功 ({})".format(base))
                return sess
            except Exception as e:
                last_err = "{} {}".format(base, e)
        raise RuntimeError("格兰德全部入口不可用: {}".format(last_err))


def relogin():
    _local.s = None
    return get_session()


def search_company(key, size=3, accurate="B"):
    """返回 data.detail 列表。code 407 表示触发滑块限流（HTTP 223 也带此 body）。"""
    s = get_session()
    payload = {"key": key, "size": size, "start": 1,
               "accurate": accurate, "industry": ""}
    r = s.post(X315_BASE + "/cms/company/getSearchSource", json=payload, timeout=60)
    try:
        j = r.json()
    except Exception:
        if r.status_code == 403:
            raise Banned("主站 403 封禁")
        raise RuntimeError("搜索HTTP {} 非JSON: {}".format(r.status_code, r.text[:120]))
    code = str(j.get("code"))
    if code == "407":
        raise RateLimited("触发滑块限流")
    if code == "111":
        raise RuntimeError("账号已在其他设备登录")
    if code != "200":
        raise RuntimeError("搜索失败 HTTP={} code={} msg={}".format(
            r.status_code, code, j.get("msg")))
    data = j.get("data") or {}
    return data.get("detail") or [], data.get("total") or 0


class RateLimited(Exception):
    pass


class Banned(Exception):
    pass


def _hidden_json(html, el_id):
    m = re.search(r'<input[^>]+id="%s"[^>]+value="([^"]*)"' % re.escape(el_id), html)
    if not m:
        return []
    raw = htmlmod.unescape(m.group(1))
    try:
        v = json.loads(raw)
        return v if isinstance(v, list) else []
    except Exception:
        return []


def fetch_detail(cid):
    """取详情页隐藏域里的邮箱/电话/传真/官网。"""
    s = get_session()
    r = s.get("{}/searchworld/{}".format(X315_BASE, cid), timeout=60)
    if r.status_code == 403:
        raise Banned("详情页 403 封禁")
    if r.status_code != 200:
        raise RuntimeError("详情HTTP {}".format(r.status_code))
    h = r.text

    emails, seen = [], set()
    for it in _hidden_json(h, "detailContactEmailglStr"):
        e = (it.get("email") or "").strip()
        if e and "@" in e and e.lower() not in seen:
            seen.add(e.lower())
            emails.append(e)

    phones, seenp = [], set()
    for it in _hidden_json(h, "detailContactPhoneglStr"):
        p = (it.get("phone") or "").strip()
        if p and p.lower() not in seenp:
            seenp.add(p.lower())
            phones.append(p)

    sites = []
    m = re.search(r'id="webSiteDomainArrStr"[^>]+value="([^"]*)"', h)
    if m:
        try:
            arr = json.loads(htmlmod.unescape(m.group(1)))
            sites = [x for x in arr if x]
        except Exception:
            pass

    fax = ""
    mf = re.search(r'<span\s+class="label">传真</span>\s*<div>\s*<span\s+class="value">([^<]*)</span>', h)
    if mf:
        fax = mf.group(1).strip()

    return {"emails": emails, "phones": phones, "sites": sites, "fax": fax}


# 国家中文名 -> 格兰德 entity_country_code，用于排除跨国错配
COUNTRY_CODE = {
    "中国": "CN", "沙特阿拉伯": "SA", "阿联酋": "AE", "泰国": "TH",
    "马来西亚": "MY", "韩国": "KR", "土耳其": "TR", "印度尼西亚": "ID",
    "越南": "VN", "澳大利亚": "AU", "阿根廷": "AR", "埃及": "EG", "蒙古": "MN",
    "美国": "US", "俄罗斯联邦": "RU", "印度": "IN", "英国": "GB",
    "哈萨克斯坦": "KZ", "厄瓜多尔": "EC", "巴西": "BR", "墨西哥": "MX",
    "乌兹别克斯坦": "UZ", "乌克兰": "UA", "哥斯达黎加": "CR", "秘鲁": "PE",
    "加拿大": "CA", "菲律宾": "PH", "玻利维亚": "BO",
    "加纳": "GH", "德国": "DE", "哥伦比亚": "CO", "巴拿马": "PA", "波兰": "PL",
    "乌干达": "UG", "坦桑尼亚": "TZ", "尼日利亚": "NG", "巴基斯坦": "PK",
    "肯尼亚": "KE", "新加坡": "SG", "孟加拉国": "BD", "斯里兰卡": "LK",
    "智利": "CL", "尼泊尔": "NP", "白俄罗斯": "BY", "法国": "FR", "日本": "JP",
    "埃塞俄比亚": "ET", "亚美尼亚": "AM",
}

NAME_THRESHOLD = 0.80        # 名称相似度下限，低于它一律视为没匹配上


def _sim(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _cand_names(d):
    out = []
    for f in ("entity_name_en", "entity_name_local", "entity_name_trade"):
        raw = d.get(f) or ""
        t = name_key(re.sub(r"<[^>]+>", "", raw))
        if t:
            out.append(t)
    for f in ("entity_name_alias", "entity_name_aliasGl"):
        for raw in (d.get(f) or []):
            t = name_key(re.sub(r"<[^>]+>", "", str(raw)))
            if t:
                out.append(t)
    return out


def pick_best(detail_list, want_name, want_country=None):
    """挑最像的一条。要求名称相似度达标；有国家信息时必须同国，避免跨国错配。"""
    if not detail_list:
        return None
    wn = name_key(want_name)
    want_cc = COUNTRY_CODE.get(want_country or "")

    scored = []
    for d in detail_list:
        cands = _cand_names(d)
        if not cands:
            continue
        s = max(_sim(wn, c) for c in cands)
        cc = (d.get("entity_country_code") or "").upper()
        if want_cc:
            if not cc:
                s *= 0.85
            elif cc != want_cc:
                s *= 0.35
        scored.append((s, d))

    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    best_s, best_d = scored[0]
    if best_s < NAME_THRESHOLD:
        return None
    best_d = dict(best_d)
    best_d["_sim"] = round(best_s, 4)
    return best_d


def build_queries(name):
    """多轮检索串：全名 → 去后缀 → 前 3 词。"""
    base = re.sub(r"\s+", " ", (name or "").strip())
    qs = [base]
    stripped = re.sub(
        r"\b(LTD|LIMITED|LLC|L\.L\.C|INC|CO|COMPANY|CORP|CORPORATION|GMBH|"
        r"S\.?A\.?|S\.?R\.?L|S\.?P\.?A|B\.?V|N\.?V|AG|AS|A\.S|PT|P\.?T|"
        r"SDN\.? ?BHD|BHD|JSC|OJSC|PLC|FZE|FZCO|EST|TRADING|TRADE)\b\.?",
        " ", base, flags=re.I)
    stripped = re.sub(r"\s+", " ", stripped).strip(" -.,\"'")
    if stripped and stripped.lower() != base.lower():
        qs.append(stripped)
    words = stripped.split()
    if len(words) > 3:
        qs.append(" ".join(words[:3]))
    seen, out = set(), []
    for q in qs:
        k = q.lower()
        if q and k not in seen:
            seen.add(k)
            out.append(q)
    return out


def lookup(name, country=None, use_cache=True, conn=None, allow_relogin=True):
    """单公司查询：缓存优先，未命中查格兰德，结果回写。

    返回 dict: {status, email, phone, website, x315_id, score, from}
      status 1 命中 / 2 查过无邮箱 / 3 失败
    """
    key = name_key(name)
    own = conn is None
    if own:
        conn = connect()

    try:
        cur = conn.cursor(pymysql.cursors.DictCursor)
        if use_cache:
            cur.execute("SELECT * FROM company_email_cache WHERE name_key=%s", (key,))
            row = cur.fetchone()
            if row and row["status"] in (1, 2):
                return {"status": row["status"], "email": row["email"],
                        "phone": row["phone"], "website": row["website"],
                        "x315_id": row["x315_id"], "score": row["match_score"],
                        "from": "cache"}

        try:
            best = None
            for q in build_queries(name):
                infos, total = search_company(q, size=5)
                best = pick_best(infos, name, country)
                if best:
                    break
            if not best:
                res = {"status": 2, "email": None, "phone": None, "website": None,
                       "x315_id": None, "score": None, "from": "x315", "err": None}
            else:
                det = fetch_detail(best["id"])
                res = {
                    "status": 1 if det["emails"] else 2,
                    "email": ",".join(det["emails"]) or None,
                    "phone": ",".join(det["phones"]) or None,
                    "website": (det["sites"][0] if det["sites"] else None),
                    "x315_id": best["id"],
                    "score": best.get("score"),
                    "from": "x315", "err": None,
                }
        except RateLimited as e:
            res = {"status": 3, "email": None, "phone": None, "website": None,
                   "x315_id": None, "score": None, "from": "x315", "err": "rate_limited"}
            log("限流: {}".format(name))
        except Banned:
            res = {"status": 0, "email": None, "phone": None, "website": None,
                   "x315_id": None, "score": None, "from": "x315", "err": "banned_403"}
            log("主站 403 封禁，停止补全")
            raise
        except Exception as e:
            msg = str(e)[:480]
            res = {"status": 3, "email": None, "phone": None, "website": None,
                   "x315_id": None, "score": None, "from": "x315", "err": msg}
            if allow_relogin and ("401" in msg or "登录" in msg or "token" in msg.lower()):
                try:
                    relogin()
                except Exception:
                    pass

        cur.execute(
            """INSERT INTO company_email_cache
               (company_name,name_key,country_zh,email,phone,website,x315_id,
                match_score,status,source,retry,last_error)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'x315',%s,%s)
               ON DUPLICATE KEY UPDATE
                 company_name=VALUES(company_name),
                 country_zh=COALESCE(VALUES(country_zh),country_zh),
                 email=VALUES(email), phone=VALUES(phone), website=VALUES(website),
                 x315_id=VALUES(x315_id), match_score=VALUES(match_score),
                 status=VALUES(status),
                 retry=IF(VALUES(status)=3,retry+1,retry),
                 last_error=VALUES(last_error)""",
            (name[:255], key, country, res["email"], res["phone"], res["website"],
             res["x315_id"], res["score"], res["status"],
             0 if res["status"] != 3 else 1, res["err"]))
        conn.commit()
        return res
    finally:
        if own:
            conn.close()


def iter_targets(conn, country=None, limit=None, retry_failed=False, only_missing=True):
    """从 teyi_importer_company 取待补邮箱的公司（按国家+公司名去重）。"""
    cur = conn.cursor(pymysql.cursors.SSCursor)
    where = ["1=1"]
    args = []
    if country:
        where.append("country_zh=%s")
        args.append(country)
    if only_missing:
        where.append("email_status=0")
    sql = ("SELECT country_zh, company_name FROM teyi_importer_company "
           "WHERE {} GROUP BY country_zh, company_name ORDER BY country_zh, company_name"
           .format(" AND ".join(where)))
    cur.execute(sql, args)
    n = 0
    for country_zh, company_name in cur:
        if limit and n >= limit:
            break
        n += 1
        yield country_zh, company_name
    cur.close()


def stats(conn):
    cur = conn.cursor()
    cur.execute("SELECT status, COUNT(*) FROM company_email_cache GROUP BY status")
    rows = cur.fetchall()
    label = {0: "待查", 1: "命中", 2: "无邮箱", 3: "失败"}
    print("=== company_email_cache ===")
    for st, c in rows:
        print("  {:>2} {:<6} {:>9,}".format(st, label.get(st, "?"), c))
    cur.execute("SELECT COUNT(*) FROM company_email_cache WHERE status=1 AND email IS NOT NULL")
    print("  有邮箱: {:,}".format(cur.fetchone()[0]))
    cur.execute("SELECT country_zh, COUNT(*) c FROM company_email_cache "
                "WHERE status=1 GROUP BY country_zh ORDER BY c DESC LIMIT 15")
    print("=== 命中 Top15 国家 ===")
    for c, n in cur.fetchall():
        print("  {:<12} {:>8,}".format(c or "-", n))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--country", default=None)
    ap.add_argument("--company", default=None)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--sleep", type=float, default=0.4)
    args = ap.parse_args()

    conn = connect()

    if args.stats:
        stats(conn)
        conn.close()
        return

    if args.company:
        r = lookup(args.company, args.country, use_cache=not args.no_cache, conn=conn)
        log(json.dumps(r, ensure_ascii=False))
        conn.close()
        return

    ok = miss = fail = 0
    rl_streak = 0
    t0 = time.time()
    targets = list(iter_targets(conn, args.country, args.limit,
                                retry_failed=args.retry_failed))
    log("待查 {} 家".format(len(targets)))

    for i, (czh, cname) in enumerate(targets, 1):
        try:
            r = lookup(cname, czh, use_cache=not args.no_cache, conn=conn)
        except Banned:
            log("检测到主站 403 封禁，立即停止。已完成 命中{} 无{} 败{}".format(ok, miss, fail))
            break
        if r["status"] == 1:
            ok += 1
            mark = "✓ " + (r["email"] or "")[:50]
        elif r["status"] == 2:
            miss += 1
            mark = "· 无邮箱"
        else:
            fail += 1
            mark = "✗ " + (r.get("err") or "")[:60]
        log("[{}/{}] {} {} | {} | 命中{} 无{} 败{}".format(
            i, len(targets), czh, cname[:38], mark, ok, miss, fail))

        if r.get("err") == "rate_limited":
            rl_streak += 1
            if rl_streak >= 2:
                log("连续 {} 次触发滑块验证，立即熔断退出，避免 IP 被封。"
                    "请换 IP 或稍后重试。已完成 命中{} 无{} 败{}".format(
                        rl_streak, ok, miss, fail))
                break
            time.sleep(60)
        else:
            rl_streak = 0
            time.sleep(args.sleep + random.uniform(0, 0.3))

    log("完成：命中 {} 无邮箱 {} 失败 {} 耗时 {:.0f}s".format(
        ok, miss, fail, time.time() - t0))
    stats(conn)
    conn.close()


if __name__ == "__main__":
    main()
