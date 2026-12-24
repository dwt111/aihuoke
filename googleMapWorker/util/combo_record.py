# -*- coding: utf-8 -*-
"""商品(productMixInfo) + 国家 组合的 谷歌补充 状态表 DAO。

职责：
- 记录每个「商品混品信息 + 国家」组合是否已跑过谷歌补充（谷歌补充数据源）。
- 用「30 分钟超时抢占」保证并发下同一组合只被一个 worker 补一次：
    状态 4=抓取中 且 距今 < 30 分钟 → 视为别人正在跑，跳过；
    状态 0=未跑 / 2=失败 / 4 已超时 → 抢占置为抓取中后放行补充。
- 状态 1=已跑(成功) → 视为缓存命中，之后直接跳过谷歌补充。

注意：只围绕 keyword(商品混品信息) + country(国家中文) 唯一键做并发控制，
    不负责把任何 control 字段塞进出库消息。
"""
import json
import os
import threading
from datetime import datetime

import pymysql
from dbutils.pooled_db import PooledDB

# 与 util/saveToMysql.py 同一套数据库
_DB = dict(
    host=os.getenv("OCEANBASE_HOST", "localhost"),
    port=3306,
    user=os.getenv("OCEANBASE_USER", ""),
    passwd=os.getenv("OCEANBASE_PWD", ""),
    db="spider_data",
    charset="utf8mb4",
)
_TABLE = "product_country_record"
_PREEMPT_SECONDS = 30 * 60  # 30 分钟超时抢占

# 状态常量
STATUS_NOT_RUN = 0  # 未跑
STATUS_DONE = 1     # 已跑(成功)，缓存命中
STATUS_FAIL = 2     # 跑失败，可重试
STATUS_RUNNING = 4  # 抓取中

_pool = None
_pool_lock = threading.Lock()
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get_conn():
    global _pool, _pool_lock
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = PooledDB(
                    creator=pymysql,
                    mincached=2,
                    maxcached=10,
                    maxconnections=20,
                    blocking=True,
                    ping=2,
                    **_DB
                )
    return _pool.connection()


def _is_conn_error(e):
    """判断是否为连接断开类错误（2006 server has gone away / 2013 lost connection / SSL EOF）。"""
    code = getattr(e, "args", [None])[0]
    if isinstance(code, int) and code in (2002, 2003, 2006, 2013):
        return True
    msg = str(e)
    return ("gone away" in msg) or ("SSLEOFError" in msg) or ("EOF occurred" in msg)


def _reset_pool():
    """丢弃整个连接池（里面可能全是坏连接），下次 _get_conn 重建。"""
    global _pool
    with _pool_lock:
        _pool = None


def _with_retry(fn):
    """连接断开类错误：丢弃连接池重建后重试一次；其它异常原样抛出。"""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if not _is_conn_error(e):
                raise
            _reset_pool()
            return fn(*args, **kwargs)
    return wrapper


def get_country_zh(country_id):
    """按国家 id 取国家中文名（读取 util/country_id.json）。"""
    try:
        with open(os.path.join(_BASE_DIR, "util", "country_id.json"), "r", encoding="utf8") as f:
            info = json.load(f).get(str(country_id))
        if info:
            return info.get("country_zh", "")
    except Exception:
        pass
    return ""


def _try_acquire_impl(keyword, country, country_code="", force=False):
    """尝试抢占某个组合的执行权。

    返回 True 表示应当执行谷歌补充；False 表示缓存命中或他人正在跑。
    用事务 + SELECT ... FOR UPDATE 保证并发唯一。
    force=True 时忽略「已跑过(DONE)」缓存强制重新抢占——用于该 hs_code
    数据条数不足、需要重爬的场景，避免 DONE 永久挡住重试。
    """
    conn = _get_conn()
    try:
        conn.begin()
        cur = conn.cursor()
        cur.execute(
            "SELECT google_status, update_time FROM {} "
            "WHERE keyword=%s AND country=%s FOR UPDATE".format(_TABLE),
            (keyword, country),
        )
        row = cur.fetchone()
        now = datetime.now()

        if row is None:
            # 全新组合：直接置为抓取中，放行
            cur.execute(
                "INSERT INTO {} "
                "(keyword, country, country_code, google_status, create_time, update_time) "
                "VALUES (%s, %s, %s, %s, %s, %s)".format(_TABLE),
                (keyword, country, country_code, STATUS_RUNNING, now, now),
            )
            conn.commit()
            return True

        status = row[0]
        if status == STATUS_DONE and not force:
            conn.commit()
            return False  # 已跑过，缓存命中，不再补充

        if status == STATUS_RUNNING:
            update_time = row[1]
            if update_time and (now - update_time).total_seconds() < _PREEMPT_SECONDS:
                conn.commit()
                return False  # 别人正在跑（30 分钟内），跳过

        # 0 未跑 / 2 失败 / 4 已超时 → 抢占为抓取中，放行
        cur.execute(
            "UPDATE {} SET google_status=%s, update_time=%s "
            "WHERE keyword=%s AND country=%s".format(_TABLE),
            (STATUS_RUNNING, now, keyword, country),
        )
        conn.commit()
        return True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _mark_status_impl(keyword, country, country_code, status):
    """写回组合状态（成功后置 1，失败置 2）。"""
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE {} SET google_status=%s, update_time=%s "
            "WHERE keyword=%s AND country=%s".format(_TABLE),
            (status, datetime.now(), keyword, country),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _count_available_impl(hs_code, country_code):
    """统计某 hs_code + 国家 已入库的可用条数。

    口径必须与 API 回显完全一致：这里 score >= 0.7 必须用**字面量**比较。
    score 是 float 列，若把 0.7 作为参数传入，MySQL 会按 double 比较，
    float 的 0.7 实际是 0.69999998，会被判成 < 0.7 而漏数（实测 6 条只数出 2 条）。
    """
    if not hs_code or not country_code:
        return 0
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM google_map_data "
            "WHERE input_hs_code=%s AND country_code=%s AND score >= 0.7",
            (str(hs_code), str(country_code)),
        )
        row = cur.fetchone()
        return int(row[0] or 0) if row else 0
    finally:
        conn.close()


def _fetch_available_rows_impl(hs_code, country_code, limit=10):
    """读取某 hs_code + 国家 已入库的可用行（score >= 0.7），按 score 降序。

    口径与 count_available 完全一致（score 用字面量比较，避免 float 精度漏数）。
    返回 list[dict]，字段与入库消息对齐，便于上层直接当「已命中」数据回显。
    """
    if not hs_code or not country_code or limit <= 0:
        return []
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT keyword, trade_date, related_hs_code, input_hs_code, country, "
            "company, address, phone, website FROM google_map_data "
            "WHERE input_hs_code=%s AND country_code=%s AND score >= 0.7 "
            "ORDER BY score desc LIMIT %s",
            (str(hs_code), str(country_code), int(limit)),
        )
        rows = cur.fetchall() or []
    finally:
        conn.close()
    result = []
    for row in rows:
        result.append({
            "keyword": row[5] or row[0] or "",
            "product_name": row[0] or "",
            "trade_date": str(row[1]) if row[1] else "",
            "related_hs_code": row[2] or row[3] or "",
            "input_hs_code": row[3] or "",
            "country": row[4] or "",
            "country_code": str(country_code),
            "company": row[5] or "",
            "address": row[6] or "",
            "phone": row[7] or "",
            "website": row[8] or "",
        })
    return result


# 对外暴露带断线重试的版本：MySQL server has gone away 时重建连接池再试一次，
# 避免一次 SSL EOF 就让整个组合的谷歌补充被跳过
try_acquire = _with_retry(_try_acquire_impl)
mark_status = _with_retry(_mark_status_impl)
count_available = _with_retry(_count_available_impl)
fetch_available_rows = _with_retry(_fetch_available_rows_impl)


if __name__ == "__main__":
    # 冒烟测试
    k = "test_combo_product"
    c = "测试国"
    ok = try_acquire(k, c, "")
    print("acquire:", ok)
    mark_status(k, c, "", STATUS_DONE)
    print("again acquire after done:", try_acquire(k, c, ""))