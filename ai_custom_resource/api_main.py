# -*- coding: utf-8 -*-
# @Time : 2025/2/25 11:06

import json
import hashlib
import threading
from flask import request, Flask, render_template
# from utils.ding_talk_notification import ding_talk_sign, ding_talk_ding
from loguru import logger
import os
import datetime
import uuid
from supplier_search import teyi_main
from async_task.same_tasks import hs_code_queue_task
from utils.saveToMysql import SaveMysqlOptimized

# 查询缓存文件路径
TASK_CACHE_FILE = os.path.join(os.path.dirname(__file__), "utils", "task_cache.json")
# task_cache.json 是「读-改-写」的共享文件，Flask 为 threaded=True，多请求并发时必须串行化，
# 否则后写的请求会覆盖先写的（丢 sub_ids/last_crawl_at），甚至写出半截 JSON 导致全站 500。
_task_cache_lock = threading.RLock()
# 缓存 TTL（秒）：超过即视为失效，允许重新触发抓取，避免长期空缓存。
# 可通过环境变量 TASK_CACHE_TTL_SECONDS 覆盖；默认 1 小时（原值 86400 与注释"1 小时"矛盾，已修正）
CACHE_TTL_SECONDS = int(os.getenv("TASK_CACHE_TTL_SECONDS", 3600))
# 回显阈值（仅用于"爬取进行中"时提前回显）：按 hsCode 组合查库，条数 > 该值才直接回显
# 注意：爬取已结束（终态）或等待超时时不再受此阈值限制，直接回显已有结果（可能为空），避免永远不给数据
# 可通过环境变量 ECHO_MIN_COUNT 覆盖
ECHO_MIN_COUNT = int(os.getenv("ECHO_MIN_COUNT", 5))
# 单组合总条数上限：与 supplier_search.MAX_ROWS 保持同一口径。
# 缓存条数不到该值就必须继续派发谷歌补充，不能用 ECHO_MIN_COUNT 当"够不够"的标准。
MAX_ROWS = int(os.getenv("HSCode_MAX_ROWS", 5))
# 最长等待时长（秒）：任务提交后超过该时长仍未凑够阈值条数，也直接回显（允许为空），避免一直 202
# 可通过环境变量 ECHO_MAX_WAIT_SECONDS 覆盖，默认 8 分钟
ECHO_MAX_WAIT_SECONDS = int(os.getenv("ECHO_MAX_WAIT_SECONDS", 8 * 60))
# 说明：不再使用"重爬冷却"这种"冷却期内直接吃缓存返回 204"的做法——那会导致没进谷歌就 204。
# 现在针对"前端连续请求"的去抖完全交给 ECHO_MAX_WAIT_SECONDS 等待窗口：
#   本轮抓取仍在进行时，连续请求只会等待(202)，不会重复派发；本轮结束后再请求则重新进入抓取。


def _gc_cache(cache):
	"""清理过期缓存项，避免 task_cache.json 无限膨胀（历史条目会一直堆积，拖慢读写）。

	保留：未过期项；以及 created_at 解析失败的项（无法判断，保守保留）。
	"""
	if not cache:
		return cache
	cleaned = {}
	for tid, item in cache.items():
		if is_cache_expired(item):
			continue
		cleaned[tid] = item
	return cleaned


def load_task_cache():
	"""加载缓存文件，并对老格式（字符串值）做迁移兼容。
	加锁读取；文件损坏（半截 JSON）时备份并重置为空，避免把异常抛给所有请求导致全站 500。"""
	with _task_cache_lock:
		if not os.path.exists(TASK_CACHE_FILE):
			return {}
		try:
			with open(TASK_CACHE_FILE, "r", encoding="utf8") as f:
				raw = json.loads(f.read())
		except (json.JSONDecodeError, ValueError) as e:
			# 文件被写坏：先留证再重置，保证服务可用
			corrupt = "{}.corrupt_{}".format(TASK_CACHE_FILE, _now_str().replace(" ", "_").replace(":", ""))
			try:
				os.replace(TASK_CACHE_FILE, corrupt)
				logger.error("task_cache.json 损坏({})，已备份到 {} 并重置".format(e, corrupt))
			except Exception as _e:
				logger.error("task_cache.json 损坏({})，备份失败: {}".format(e, _e))
			return {}
		# 老格式：{task_id: "2026-05-22 13:46:13"}
		# 新格式：{task_id: {"created_at": "...", "status": "pending"}}
		migrated = {}
		for tid, val in raw.items():
			if isinstance(val, str):
				migrated[tid] = {"created_at": val, "status": "pending"}
			else:
				migrated[tid] = val
		return migrated


def save_task_cache(cache):
	"""保存缓存文件：锁内「合并磁盘既有项 → 清理过期项 → 原子替换」，避免并发丢写与半截文件。"""
	with _task_cache_lock:
		# 并发下别的请求可能已写入了本线程内存中没有的 key，先合并回来，防止覆盖丢失
		if os.path.exists(TASK_CACHE_FILE):
			try:
				with open(TASK_CACHE_FILE, "r", encoding="utf8") as f:
					disk = json.loads(f.read())
				for k, v in disk.items():
					if k not in cache:
						cache[k] = v
			except (json.JSONDecodeError, ValueError):
				pass  # 旧文件坏了就直接用内存版本覆盖
		cache = _gc_cache(cache)
		tmp = "{}.tmp.{}".format(TASK_CACHE_FILE, os.getpid())
		with open(tmp, "w", encoding="utf8") as f:
			f.write(json.dumps(cache, ensure_ascii=False, indent=4))
		os.replace(tmp, TASK_CACHE_FILE)  # 原子替换，读方永远看到完整文件


def is_cache_expired(cache_item):
	"""判断缓存项是否超过 TTL。
	计时基准用 last_crawl_at 优先（与等待窗口同一时钟）：
	长活跃任务只要仍在派发就不会被误判过期；一旦停止派发超过 TTL 才失效。"""
	ts = _item_ref_ts(cache_item)
	if ts is None:
		return True  # 时间戳解析失败按过期处理
	return (datetime.datetime.now() - ts).total_seconds() > CACHE_TTL_SECONDS


def make_cache_item(status="pending", code=200):
	"""生成一条新的缓存记录"""
	return {
		"created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
		"status": status,
		"code": code
	}


def _now_str():
	return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(text):
	try:
		return datetime.datetime.fromisoformat(text)
	except (ValueError, TypeError):
		return None


def _item_ref_ts(item):
	"""取缓存项用于「等待窗口/冷却」计时的时间戳：优先 last_crawl_at（最近一次派发抓取），
	其次 created_at。解析失败返回 None。"""
	if not item:
		return None
	return _parse_dt(item.get("last_crawl_at") or item.get("created_at") or "")


def _since_ref_seconds(item):
	"""距最近一次派发抓取的秒数；无法解析返回 None。"""
	ts = _item_ref_ts(item)
	if ts is None:
		return None
	return (datetime.datetime.now() - ts).total_seconds()


def _in_active_window(item):
	"""是否处于「已派发抓取、仍在等待结果」的窗口内（距上次派发未超过 ECHO_MAX_WAIT_SECONDS）。"""
	sec = _since_ref_seconds(item)
	if sec is None:
		return False
	return sec < ECHO_MAX_WAIT_SECONDS


def _should_dispatch(item, done=False):
	"""是否应当（重新）派发抓取：
	- 无缓存 / 缓存已过期 → 派发；
	- 本轮抓取仍在进行中（子任务尚未全部终态 done）：等待窗口 ECHO_MAX_WAIT_SECONDS 内不重复派发，
	  超出窗口才补派发 —— 这是针对"前端连续请求"的去抖：连续请求只会等待(202)，绝不会被直接 204；
	- 本轮已结束（done，或组合项已终态）→ 立即重新派发进入谷歌抓取。
	  即：没有数据 / 总数不够时，下一次请求绝不"不进谷歌就直接 204"，而是重新进入抓取。"""
	if not item:
		return True
	if is_cache_expired(item):
		return True
	if done or _is_terminal_item(item):
		return True
	return not _in_active_window(item)


def _mark_pending(cache, task_id, old_item=None, hs_codes=None, country_id=None, sub_ids=None):
	"""把组合缓存标记为 pending 并刷新 last_crawl_at（保留原 created_at，避免 TTL 被无限续期）。
	同时记录 hs_codes / country_id / sub_ids，便于前端轮询只带 task_id 时也能判断是否结束。"""
	created = (old_item or {}).get("created_at") or _now_str()
	item = {
		"created_at": created,
		"status": "pending",
		"code": 200,
		"last_crawl_at": _now_str()
	}
	if hs_codes:
		item["hs_codes"] = list(hs_codes)
	if country_id is not None:
		item["country_id"] = str(country_id)
	if sub_ids:
		item["sub_ids"] = list(sub_ids)
	cache[task_id] = item
	return cache[task_id]


def _dispatch_subtasks(payload, hs_codes, country_id, cache, task_id, old_item=None):
	"""把组合拆成每个 hs_code 独立子任务投递（各自边爬边入库），并刷新缓存。
	每次派发都会把对应子任务缓存重置为 pending，避免旧的终态缓存让本轮被误判为"已结束"。
	返回子任务 id 列表。"""
	sub_ids = []
	for code in hs_codes:
		sub_id = hashlib.md5((country_id + code).encode("utf8")).hexdigest()
		sub_ids.append(sub_id)
		sub_payload = dict(payload)
		sub_payload["country_id"] = country_id
		sub_payload["hs_code"] = code
		sub_payload["task_id"] = sub_id
		hs_code_queue_task.delay(sub_payload)
		cache[sub_id] = {
			"created_at": _now_str(),
			"status": "pending",
			"code": 200,
			"last_crawl_at": _now_str()
		}
	_mark_pending(cache, task_id, old_item, hs_codes=hs_codes, country_id=country_id, sub_ids=sub_ids)
	save_task_cache(cache)
	return sub_ids


def _payload_country_id(payload):
	"""从请求体解析国家 id，兼容 camelCase(countryId) 与 snake_case(country_id)。"""
	cid = payload.get("countryId")
	if cid is None or cid == "":
		cid = payload.get("country_id", "")
	if cid is None:
		return ""
	return str(cid).strip()


def _payload_hs_codes(payload):
	"""从请求体解析 hs_code 列表，兼容 camelCase(hsCode) / hs_codes / hs_code，支持逗号分隔与数组。"""
	raw = payload.get("hsCode")
	if raw is None:
		raw = payload.get("hs_codes")
	if raw is None:
		raw = payload.get("hs_code", "")
	if raw is None:
		return []
	if isinstance(raw, (list, tuple, set)):
		items = [str(x) for x in raw]
	else:
		items = str(raw).split(",")
	codes = []
	for c in items:
		c = c.strip()
		if c and c not in codes:
			codes.append(c)
	return codes


def _hscode_candidates(hs_codes):
	"""构造 input_hs_code 的匹配候选：
	- 多个 hs_code 时，先加「组合串」候选（兼容整串入库的历史数据）
	- 再加每个单独的 hs_code 候选
	"""
	cands = []
	if len(hs_codes) > 1:
		cands.append(",".join(hs_codes))
	for c in hs_codes:
		if c not in cands:
			cands.append(c)
	return cands


def _build_where(task_id=None, hs_codes=None, country_id=None):
	"""构造 WHERE 子句。
	- hs_codes 非空：按 `input_hs_code IN (组合串/各个 hs_code)`（可加 country_code 限定）
	- 否则退化到 `task_id = %s`
	返回 (where_sql, params)
	"""
	if hs_codes:
		cands = _hscode_candidates(hs_codes)
		placeholders = ",".join(["%s"] * len(cands))
		where = "input_hs_code IN ({})".format(placeholders)
		params = list(cands)
		if country_id:
			where += " and country_code = %s"
			params.append(str(country_id))
		return where, params
	if task_id:
		return "task_id = %s", [task_id]
	return "1 = 0", []


def _query_db_data(task_id=None, with_score_filter=False, hs_codes=None, country_id=None):
	"""查询 DB 数据。优先按 hsCode 组合（input_hs_code IN ...）查，其次按 task_id 查。
	返回 dict: {count: int, result: list[dict]}
	with_score_filter: True 时只取 score>=0.7
	"""
	where_sql, params = _build_where(task_id=task_id, hs_codes=hs_codes, country_id=country_id)
	sql = (
		"SELECT keyword, trade_date, related_hs_code, input_hs_code, country, "
		"company, address, phone, website FROM google_map_data WHERE " + where_sql
	)
	if with_score_filter:
		sql += " and score >= 0.7"
	sql += " ORDER BY score desc"

	db = SaveMysqlOptimized()
	with db.get_conn() as conn:
		with conn.cursor() as cur:
			count = cur.execute(sql, params)
			rows = cur.fetchall()

	result = []
	for row in rows:
		result.append({
			"keyword": row[0] or "",
			"trade_date": str(row[1]) if row[1] else "",
			"related_hs_code": row[2] or "",
			"input_hs_code": row[3] or "",
			"country": row[4] or "",
			"company": row[5] or "",
			"address": row[6] or "",
			"phone": row[7] or "",
			"website": row[8] or ""
		})
	return {"count": count, "result": result}


def _query_db_data_paginated(task_id=None, page=1, page_size=20, with_score_filter=False, hs_codes=None, country_id=None):
	"""查询 DB 分页数据。优先按 hsCode 组合查，其次按 task_id 查。
	返回 dict: {count, result, page, page_size, total_page}
	"""
	if page < 1:
		page = 1
	if page_size < 1:
		page_size = 20
	if page_size > 100:
		page_size = 100  # 保护上限，避免单次返回过多

	where_sql, params = _build_where(task_id=task_id, hs_codes=hs_codes, country_id=country_id)

	# 1. 查 total
	count_sql = "SELECT COUNT(*) FROM google_map_data WHERE " + where_sql
	if with_score_filter:
		count_sql += " and score >= 0.7"

	# 2. 查当前页数据（score desc 排序，分页用 LIMIT/OFFSET）
	data_sql = (
		"SELECT keyword, trade_date, related_hs_code, input_hs_code, country, "
		"company, address, phone, website FROM google_map_data WHERE " + where_sql
	)
	if with_score_filter:
		data_sql += " and score >= 0.7"
	offset = (page - 1) * page_size
	data_sql += " ORDER BY score desc LIMIT %s OFFSET %s"
	data_params = list(params) + [page_size, offset]

	db = SaveMysqlOptimized()
	with db.get_conn() as conn:
		with conn.cursor() as cur:
			cur.execute(count_sql, params)
			count = cur.fetchone()[0] or 0

			cur.execute(data_sql, data_params)
			rows = cur.fetchall()

	result = []
	for row in rows:
		result.append({
			"keyword": row[0] or "",
			"trade_date": str(row[1]) if row[1] else "",
			"related_hs_code": row[2] or "",
			"input_hs_code": row[3] or "",
			"country": row[4] or "",
			"company": row[5] or "",
			"address": row[6] or "",
			"phone": row[7] or "",
			"website": row[8] or ""
		})

	total_page = (count + page_size - 1) // page_size if count > 0 else 0
	return {
		"count": count,
		"result": result,
		"page": page,
		"page_size": page_size,
		"total_page": total_page
	}


def _is_terminal_item(item):
	"""判断单条缓存是否终态（爬取已结束）。"""
	if not item:
		return False
	if item.get("code") in (204, 500):
		return True
	if item.get("status") in ("completed", "empty", "end"):
		return True
	return False


def _is_combo_done(cache, country_id, hs_codes, task_id, sub_ids=None):
	"""判断一次组合查询是否已结束：
	- 组合任务自身缓存已是终态，或
	- 该组合拆出的每个子 hsCode 子任务都已是终态（消费者端按子任务回调）
	sub_ids 优先（缓存里记录了派发时的子任务 id，前端轮询只带 task_id 时也能判断）；
	没有 sub_ids 时按 hs_codes 现算子任务 id。
	结束时意味着"还能拿到的数据都已经在库里了"，此时不应再受 ECHO_MIN_COUNT 限制。
	"""
	if _is_terminal_item(cache.get(task_id)):
		return True
	ids = sub_ids
	if not ids:
		if not hs_codes:
			return False
		ids = [hashlib.md5((country_id + code).encode("utf8")).hexdigest() for code in hs_codes]
	if not ids:
		return False
	for sub_id in ids:
		if not _is_terminal_item(cache.get(sub_id)):
			return False
	return True


def _elapsed_seconds(cache_item):
	"""返回缓存项从创建到现在的秒数；解析失败返回 None。"""
	if not cache_item:
		return None
	try:
		created = datetime.datetime.fromisoformat(cache_item.get("created_at", ""))
	except (ValueError, TypeError):
		return None
	return (datetime.datetime.now() - created).total_seconds()


def _is_wait_timeout(cache, task_id):
	"""判断本次抓取轮次是否已超过 ECHO_MAX_WAIT_SECONDS 仍未凑够数据。
	以「本轮派发时间(last_crawl_at)」为基准，而不是首次创建的 created_at：否则长生命周期的组合
	在多次重派发之后仍会被旧的 created_at 判定为已超时，导致刚重新派发就立刻回 204。
	超时后强制回显（允许为空），避免客户端一直停在 202。
	"""
	if not cache or not task_id:
		return False
	sec = _since_ref_seconds(cache.get(task_id))
	if sec is None:
		return False
	return sec >= ECHO_MAX_WAIT_SECONDS


def _echo_message(count, timed_out):
	"""根据回显原因生成提示文案。"""
	if count > 0:
		return "已返回结果"
	if timed_out:
		return "等待超时，暂无数据"
	return "任务已结束，暂无数据"


def _echo_if_enough(hs_codes, country_id, task_id, cache=None, page=None, page_size=None,
                    require_enough=False):
	"""按 hsCode 组合实时查库回显。**只在确实有数据时回显**，条件（满足其一即可）：
	  1. 爬取进行中：条数 > ECHO_MIN_COUNT（提前回显已有数据）
	  2. 爬取已结束（终态）或等待超时：只要有数据（count > 0）就回显
	无数据一律返回 None，交由调用方决定继续等待(202)还是给最终结果(204)。
	注意：这里**不再写缓存**，避免把"暂无数据"写成永久 204 毒化后续请求。
	page 为 None 走不分页，否则走分页返回。
	require_enough=True（提交入口用）：即使爬取已结束，条数 <= ECHO_MIN_COUNT 也不回显，
	返回 None 让调用方重新派发抓取 —— 对应"总数不够下一次不走缓存、还是要谷歌爬"。
	"""
	if not hs_codes:
		return None

	if cache is None:
		cache = load_task_cache()

	done = _is_combo_done(cache, country_id, hs_codes, task_id,
	                      sub_ids=(cache.get(task_id) or {}).get("sub_ids"))
	timed_out = _is_wait_timeout(cache, task_id)

	if page is None:
		db_data = _query_db_data(with_score_filter=False, hs_codes=hs_codes, country_id=country_id)
		if db_data["count"] <= 0:
			# 本轮已结束/超时仍无任何数据：回显空结果，避免前端一直拿不到任何结果
			if not (done or timed_out):
				return None
			logger.info("hsCode 组合无数据(done={}, timeout={})，回显空结果 task_id={}".format(
				done, timed_out, task_id))
			return json.dumps({
				"status": 204,
				"message": "暂无数据",
				"count": 0,
				"task_id": task_id,
				"data": []
			}, ensure_ascii=False)
		# 只要库里查得到数据就直接回显（按 score 降序），不再等凑够阈值/跳过后续补抓
		logger.info("hsCode 组合命中 {} 条(done={}, timeout={}), 直接回显 task_id={}".format(
			db_data["count"], done, timed_out, task_id))
		return json.dumps({
			"status": 200,
			"message": _echo_message(db_data["count"], timed_out),
			"count": db_data["count"],
			"task_id": task_id,
			"data": db_data["result"]
		}, ensure_ascii=False)

	db_data = _query_db_data_paginated(page=page, page_size=page_size, with_score_filter=False,
	                                   hs_codes=hs_codes, country_id=country_id)
	if db_data["count"] <= 0:
		# 本轮已结束/超时仍无任何数据：回显空结果，避免前端一直拿不到任何结果
		if not (done or timed_out):
			return None
		logger.info("hsCode 组合无数据(done={}, timeout={})，回显空结果 task_id={}".format(
			done, timed_out, task_id))
		return json.dumps({
			"status": 204,
			"message": "暂无数据",
			"count": 0,
			"page": db_data["page"],
			"page_size": db_data["page_size"],
			"total_page": db_data["total_page"],
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)
	# 只要库里查得到数据就直接回显（按 score 降序），不再等凑够阈值/跳过后续补抓
	logger.info("hsCode 组合命中 {} 条(done={}, timeout={}), 直接回显 task_id={}".format(
		db_data["count"], done, timed_out, task_id))
	return json.dumps({
		"status": 200,
		"message": _echo_message(db_data["count"], timed_out),
		"count": db_data["count"],
		"page": db_data["page"],
		"page_size": db_data["page_size"],
		"total_page": db_data["total_page"],
		"task_id": task_id,
		"data": db_data["result"]
	}, ensure_ascii=False)


def _maybe_redispatch_after_echo(payload, hs_codes, country_id, cache, task_id, echo):
	"""已有数据即直接回显：不再因为条数不足去补派抓取（格兰德/谷歌补充都可跳过）。"""
	try:
		count = json.loads(echo).get("count", 0)
	except (ValueError, TypeError):
		return
	if count > 0:
		logger.info("已回显{}条数据，跳过重新派发 task_id={}".format(count, task_id))
		return


app = Flask(__name__)

dict_success = {
	"code": "0",
	"message": "收到请求，任务已提交，待处理"
}

dict_error = {
	"code": "1",
	"message": "未查询到国家id, 请确认国家信息!"
}

# test_flag = True
test_flag = False

with open("utils/country_id.json", "r", encoding="utf8") as f:
	country_info = json.loads(f.read())


# 页面首页 - HS Code 查询页面
@app.route("/", methods=["GET"])
def index_page():
	countries = sorted(country_info.items(), key=lambda x: x[1]["country_zh"])
	return render_template("index.html", countries=countries)


@app.route("/hscode/search/v2", methods=["POST"])
def hscode_search_v2():
	params = request.get_data().decode()
	payload = json.loads(params)

	try:
		logger.info("这是 接收的参数 \n {}".format(json.dumps(payload, ensure_ascii=False, indent=4)))
		country_id = _payload_country_id(payload)
		hs_codes = _payload_hs_codes(payload)
		hs_code = ",".join(hs_codes)
		country_id_ = country_info.get(country_id)
		if not country_id_:
			return json.dumps(dict_error, ensure_ascii=False)

		# 用 country_id + hs_code 生成 md5 作为 task_id（仅用于启动/缓存标识，请求端不传）
		task_id = hashlib.md5((country_id + hs_code).encode("utf8")).hexdigest()

		cache = load_task_cache()

		# force=1 表示用户主动重提（前端"重新查询"按钮），无论缓存状态都强制剔除并重新提交
		if payload.get("force") == 1:
			logger.info("force=1 强制重提 task_id: {}".format(task_id))
			cache.pop(task_id, None)
			_dispatch_subtasks(payload, hs_codes, country_id, cache, task_id)
		else:
			# 先按 hsCode 组合实时查库：有数据且"足够"（> 阈值）直接回显，不看 task_id
			# require_enough=True：总数不够时不回显，往下走会重新派发谷歌抓取（而不是吃缓存）
			echo = _echo_if_enough(hs_codes, country_id, task_id, cache, require_enough=True)
			if echo:
				_maybe_redispatch_after_echo(payload, hs_codes, country_id, cache, task_id, echo)
				return echo

			cache_item = cache.get(task_id)
			if cache_item and is_cache_expired(cache_item):
				# 缓存已过期，剔除并当作未命中
				logger.info("缓存已过期 task_id: {}，重新提交".format(task_id))
				cache.pop(task_id, None)
				save_task_cache(cache)
				cache_item = None

			# 关键：无数据 / 条数不够时，下一次请求必须重新进入抓取（去抖：冷却窗口内不重复派发，
			# 避免前端连续请求把队列打爆；冷却结束后会再次抓取，而不是直接 204）
			# 注意：组合项本身一直是 pending，这里必须结合"子任务是否已全部终态(done)"来判断本轮是否结束
			done = _is_combo_done(cache, country_id, hs_codes, task_id,
			                     sub_ids=(cache_item or {}).get("sub_ids"))
			if _should_dispatch(cache_item, done=done):
				# 本轮已结束但库中原始数据不足 MAX_ROWS → 继续重派发补谷歌；只有 >= MAX_ROWS 才跳过
				_skip = False
				if done:
					try:
						_raw = _query_db_data(with_score_filter=False, hs_codes=hs_codes, country_id=country_id)
						if (_raw or {}).get("count", 0) >= MAX_ROWS:
							_skip = True
							logger.info("本轮已结束且库中已有{}条可用数据(>= {})，跳过重新派发 task_id={}".format(_raw.get("count"), MAX_ROWS, task_id))
					except Exception as _e:
						logger.error("检查原始数据条数异常，按原逻辑继续: {}".format(_e))
				if not _skip:
					_dispatch_subtasks(payload, hs_codes, country_id, cache, task_id, cache_item)
					logger.info("派发抓取 task_id: {}，已拆分 {} 个子任务".format(task_id, len(hs_codes)))
			else:
				logger.info("冷却/等待窗口内，不重复派发 task_id: {}".format(task_id))

		dict_success["task_id"] = task_id
		return json.dumps(dict_success, ensure_ascii=False)
	except Exception as e:
		logger.error("接收到请求, 处理错误-----> {}".format(str(e)))
		return json.dumps({"status": 500, "message": "服务器异常: {}".format(e)}, ensure_ascii=False)


# HS Code 查询 - v3 分页版（与 v2 同样的链路，仅在能直接返回数据时按 page/page_size 切片）
@app.route("/hscode/search/v3", methods=["POST"])
def hscode_search_v3():
	params = request.get_data().decode()
	payload = json.loads(params)

	try:
		logger.info("这是 接收的参数 \n {}".format(json.dumps(payload, ensure_ascii=False, indent=4)))
		country_id = _payload_country_id(payload)
		hs_codes = _payload_hs_codes(payload)
		hs_code = ",".join(hs_codes)

		# 解析分页参数（带边界保护）
		try:
			page = int(payload.get("page", 1))
		except (ValueError, TypeError):
			page = 1
		if page < 1:
			page = 1

		try:
			page_size = int(payload.get("page_size", 20))
		except (ValueError, TypeError):
			page_size = 20
		if page_size < 1:
			page_size = 20
		if page_size > 100:
			page_size = 100  # 上限保护，避免单次返回过多

		country_id_ = country_info.get(country_id)
		if not country_id_:
			return json.dumps(dict_error, ensure_ascii=False)

		# 用 country_id + hs_code 生成 md5 作为 task_id（仅用于启动/缓存标识）
		task_id = hashlib.md5((country_id + hs_code).encode("utf8")).hexdigest()

		# 检查缓存
		cache = load_task_cache()

		# force=1 表示用户主动重提
		if payload.get("force") == 1:
			logger.info("force=1 强制重提 task_id: {}".format(task_id))
			cache.pop(task_id, None)
			_dispatch_subtasks(payload, hs_codes, country_id, cache, task_id)
		else:
			# 先按 hsCode 组合实时查库：有数据且"足够"（> 阈值）直接回显
			# require_enough=True：总数不够时不回显，往下走会重新派发谷歌抓取（而不是吃缓存）
			echo = _echo_if_enough(hs_codes, country_id, task_id, cache, page=page, page_size=page_size,
			                       require_enough=True)
			if echo:
				_maybe_redispatch_after_echo(payload, hs_codes, country_id, cache, task_id, echo)
				return echo

			cache_item = cache.get(task_id)
			if cache_item and is_cache_expired(cache_item):
				logger.info("缓存已过期 task_id: {}，重新提交".format(task_id))
				cache.pop(task_id, None)
				save_task_cache(cache)
				cache_item = None

			# 关键：无数据 / 条数不够时，下一次请求必须重新进入抓取（去抖：冷却窗口内不重复派发）
			# 注意：组合项本身一直是 pending，需结合"子任务是否已全部终态(done)"判断本轮是否结束
			done = _is_combo_done(cache, country_id, hs_codes, task_id,
			                     sub_ids=(cache_item or {}).get("sub_ids"))
			if _should_dispatch(cache_item, done=done):
				# 本轮已结束但库中原始数据不足 MAX_ROWS → 继续重派发补谷歌；只有 >= MAX_ROWS 才跳过
				_skip = False
				if done:
					try:
						_raw = _query_db_data(with_score_filter=False, hs_codes=hs_codes, country_id=country_id)
						if (_raw or {}).get("count", 0) >= MAX_ROWS:
							_skip = True
							logger.info("本轮已结束且库中已有{}条可用数据(>= {})，跳过重新派发 task_id={}".format(_raw.get("count"), MAX_ROWS, task_id))
					except Exception as _e:
						logger.error("检查原始数据条数异常，按原逻辑继续: {}".format(_e))
				if not _skip:
					_dispatch_subtasks(payload, hs_codes, country_id, cache, task_id, cache_item)
					logger.info("派发抓取 task_id: {}，已拆分 {} 个子任务".format(task_id, len(hs_codes)))
			else:
				logger.info("冷却/等待窗口内，不重复派发 task_id: {}".format(task_id))

		dict_success["task_id"] = task_id
		return json.dumps(dict_success, ensure_ascii=False)
	except Exception as e:
		logger.error("接收到请求, 处理错误-----> {}".format(str(e)))
		return json.dumps({"status": 500, "message": "服务器异常: {}".format(e)}, ensure_ascii=False)


@app.route("/hscode/search/count", methods=["POST"])
def hscode_search_count():
	params = request.get_data().decode()
	payload = json.loads(params)
	logger.info("这是 接收的参数 \n {}".format(json.dumps(payload, ensure_ascii=False, indent=4)))
	country_id = _payload_country_id(payload)
	hs_codes = _payload_hs_codes(payload)
	hs_code = ",".join(hs_codes)
	dicts = {
		"country_id": country_id,
		"hs_code": hs_code,
		"count": 0
	}
	if country_id and hs_codes:
		where_sql, wparams = _build_where(hs_codes=hs_codes, country_id=country_id)
		count_sql = "SELECT COUNT(*) FROM google_map_data WHERE " + where_sql
		db = SaveMysqlOptimized()
		with db.get_conn() as conn:
			with conn.cursor() as cur:
				cur.execute(count_sql, wparams)
				count = cur.fetchone()[0] or 0
		dicts["count"] = count
	return json.dumps(dicts, ensure_ascii=False)


def hscode_search_v3_result_by_id(task_id, page=1, page_size=20, hs_codes=None, country_id=None):
	"""根据 task_id / hsCode 组合返回分页查询结果（v3 用）。
	优先级：
	  1. 按 hsCode 组合查库（有数据即回显，> 阈值 / 已结束 / 超时）→ status=200
	  2. 兜底：组合查库只要有数据就返回 → status=200
	  3. 按 task_id 查库有数据 → status=200
	  4. 组合已结束（终态/子任务全部结束）或等待超时 → status=204
	  5. 否则 → status=202 等待
	注意：不再因为历史缓存里的 204/500 就永久短路，保证无数据/条数不足时下一次仍会重新抓取。
	"""
	# 边界再保一次（缓存命中后调用，防止调用方传入非法值）
	if page < 1:
		page = 1
	if page_size < 1:
		page_size = 20
	if page_size > 100:
		page_size = 100

	cache = load_task_cache()
	cache_item = cache.get(task_id)
	# 补齐上下文（前端轮询只带 task_id 时也能按组合查库、判断是否结束）
	if cache_item:
		if not hs_codes:
			hs_codes = cache_item.get("hs_codes") or []
		if not country_id:
			country_id = cache_item.get("country_id") or cache_item.get("countryId") or ""
	sub_ids = (cache_item or {}).get("sub_ids")

	# 1) 组合查库优先回显
	echo = _echo_if_enough(hs_codes, country_id, task_id, cache, page=page, page_size=page_size)
	if echo:
		return echo

	# 2) 兜底：组合只要有数据就返回，避免条数不足被误判为无数据
	if hs_codes:
		db_combo = _query_db_data_paginated(page=page, page_size=page_size, with_score_filter=False,
		                                    hs_codes=hs_codes, country_id=country_id)
		if db_combo["count"] > 0:
			return json.dumps({
				"status": 200,
				"message": "命中缓存，已返回结果",
				"count": db_combo["count"],
				"page": db_combo["page"],
				"page_size": db_combo["page_size"],
				"total_page": db_combo["total_page"],
				"task_id": task_id,
				"data": db_combo["result"]
			}, ensure_ascii=False)

	# 3) task_id 兜底查库（兼容老单任务）
	db_data = _query_db_data_paginated(task_id, page=page, page_size=page_size, with_score_filter=False)
	if db_data["count"] > 0:
		return json.dumps({
			"status": 200,
			"message": "命中缓存，已返回结果",
			"count": db_data["count"],
			"page": db_data["page"],
			"page_size": db_data["page_size"],
			"total_page": db_data["total_page"],
			"task_id": task_id,
			"data": db_data["result"]
		}, ensure_ascii=False)

	# 4) 无数据：已结束或超时 → 204；否则 202
	done = _is_combo_done(cache, country_id, hs_codes, task_id, sub_ids=sub_ids)
	timed_out = _is_wait_timeout(cache, task_id)
	if done or timed_out:
		return json.dumps({
			"status": 204,
			"message": _echo_message(0, timed_out),
			"count": 0,
			"page": page,
			"page_size": page_size,
			"total_page": 0,
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)
	return json.dumps({
		"status": 202,
		"message": "任务还在处理中, 请稍后",
		"count": 0,
		"page": page,
		"page_size": page_size,
		"total_page": 0,
		"task_id": task_id,
		"data": []
	}, ensure_ascii=False)


def hscode_search_result_by_id(task_id, hs_codes=None, country_id=None):
	"""根据 task_id / hsCode 组合返回查询结果（v2 用）。
	优先级：
	  1. 按 hsCode 组合查库（有数据即回显，> 阈值 / 已结束 / 超时）→ status=200
	  2. 兜底：组合查库只要有数据就返回 → status=200
	  3. 按 task_id 查库有数据 → status=200
	  4. 组合已结束（终态/子任务全部结束）或等待超时 → status=204
	  5. 否则 → status=202 等待
	注意：不再因为历史缓存里的 204 就永久短路，保证无数据/条数不足时下一次仍会重新抓取。
	"""
	cache = load_task_cache()
	cache_item = cache.get(task_id)
	# 补齐上下文（前端轮询只带 task_id 时也能按组合查库、判断是否结束）
	if cache_item:
		if not hs_codes:
			hs_codes = cache_item.get("hs_codes") or []
		if not country_id:
			country_id = cache_item.get("country_id") or cache_item.get("countryId") or ""
	sub_ids = (cache_item or {}).get("sub_ids")

	# 1) 组合查库优先回显
	echo = _echo_if_enough(hs_codes, country_id, task_id, cache)
	if echo:
		return echo

	# 2) 兜底：组合只要有数据就返回，避免条数不足被误判为无数据
	if hs_codes:
		db_combo = _query_db_data(with_score_filter=False, hs_codes=hs_codes, country_id=country_id)
		if db_combo["count"] > 0:
			return json.dumps({
				"status": 200,
				"message": "命中缓存，已返回结果",
				"count": db_combo["count"],
				"task_id": task_id,
				"data": db_combo["result"]
			}, ensure_ascii=False)

	# 3) task_id 兜底查库（兼容老单任务）
	db_data = _query_db_data(task_id, with_score_filter=False)
	if db_data["count"] > 0:
		return json.dumps({
			"status": 200,
			"message": "命中缓存，已返回结果",
			"count": db_data["count"],
			"task_id": task_id,
			"data": db_data["result"]
		}, ensure_ascii=False)

	# 4) 无数据：已结束或超时 → 204；否则 202
	done = _is_combo_done(cache, country_id, hs_codes, task_id, sub_ids=sub_ids)
	timed_out = _is_wait_timeout(cache, task_id)
	if done or timed_out:
		return json.dumps({
			"status": 204,
			"message": _echo_message(0, timed_out),
			"count": 0,
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)
	return json.dumps({
		"status": 202,
		"message": "任务处理中，暂无数据，请稍候",
		"count": 0,
		"task_id": task_id,
		"data": []
	}, ensure_ascii=False)


# 根据 task_id / hsCode 查询数据库，检查任务数据是否已抓取
@app.route("/hscode/search/result", methods=["POST"])
def hscode_search_result():
	try:
		params = request.get_data().decode()
		payload = json.loads(params)
		country_id = _payload_country_id(payload)
		hs_codes = _payload_hs_codes(payload)
		task_id = payload.get("task_id", "")

		# 请求端可能只传 hsCode + countryId，这里自算一个 task_id 兜底
		if not task_id and country_id and hs_codes:
			task_id = hashlib.md5((country_id + ",".join(hs_codes)).encode("utf8")).hexdigest()

		if not task_id and not hs_codes:
			return json.dumps({"status": 400, "message": "缺少 task_id", "task_id": "", "data": []}, ensure_ascii=False)

		cache = load_task_cache()
		cache_item = cache.get(task_id) if task_id else None
		# 补齐上下文（前端轮询只带 task_id 时也能按组合查库、判断是否结束）
		if cache_item:
			if not hs_codes:
				hs_codes = cache_item.get("hs_codes") or []
			if not country_id:
				country_id = cache_item.get("country_id") or cache_item.get("countryId") or ""
		sub_ids = (cache_item or {}).get("sub_ids")

		# 1) 组合查库优先回显（有数据即回显）
		echo = _echo_if_enough(hs_codes, country_id, task_id, cache)
		if echo:
			return echo

		# 2) 兜底：组合只要有数据就返回，避免条数不足被误判为无数据
		if hs_codes:
			db_combo = _query_db_data(with_score_filter=False, hs_codes=hs_codes, country_id=country_id)
			if db_combo["count"] > 0:
				return json.dumps({
					"status": 200,
					"message": "查询成功",
					"count": db_combo["count"],
					"task_id": task_id,
					"data": db_combo["result"]
				}, ensure_ascii=False)

		# 3) task_id 兜底查库（兼容老单任务）
		if task_id:
			db_data = _query_db_data(task_id, with_score_filter=False)
			if db_data["count"] > 0:
				return json.dumps({
					"status": 200,
					"message": "查询成功",
					"count": db_data["count"],
					"task_id": task_id,
					"data": db_data["result"]
				}, ensure_ascii=False)

		# 4) 无数据：已结束（子任务全部终态）或等待超时 → 204；否则 202
		done = _is_combo_done(cache, country_id, hs_codes, task_id, sub_ids=sub_ids)
		timed_out = _is_wait_timeout(cache, task_id)
		if done or timed_out:
			return json.dumps({
				"status": 204,
				"message": _echo_message(0, timed_out),
				"count": 0,
				"task_id": task_id,
				"data": []
			}, ensure_ascii=False)

		return json.dumps({
			"status": 202,
			"message": "任务处理中，暂无数据，请稍候",
			"count": 0,
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)
	except Exception as e:
		logger.error("查询结果异常: {}".format(str(e)))
		return json.dumps({"status": 500, "message": "查询异常: {}".format(e), "task_id": "", "data": []}, ensure_ascii=False)


@app.route("/hscode/result/delay", methods=["POST"])
def hscode_result_delay():
	params = request.get_data().decode()
	payload = json.loads(params)
	# print(payload)
	hs_code_queue_task.delay(payload)
	return json.dumps({"ok": "ok"})


# 消费者端回调：第三方无数据时通知 API 把缓存标记为终态，避免后续重复提交
@app.route("/hscode/task/notify", methods=["POST"])
def hscode_task_notify():
	try:
		params = request.get_data().decode()
		payload = json.loads(params)
		logger.info("这是参数---> {}".format(payload))
		task_id = payload.get("task_id", "")
		code = payload.get("code", "")
		status = payload.get("status", "")

		if not task_id:
			return json.dumps({"status": 400, "message": "缺少 task_id"}, ensure_ascii=False)

		# 目前只支持 status=empty（消费者端在第三方无数据时回调）
		# if status != "empty":
		# 	return json.dumps({"status": 400, "message": "不支持的 status: {}".format(status)}, ensure_ascii=False)

		cache = load_task_cache()
		cache_item = cache.get(task_id)
		logger.info(cache_item)
		if not cache_item:
			# 缓存可能已 TTL 过期被剔除，但仍允许消费者端通知（补一个空记录，避免后续再次提交）
			logger.info("notify 收到通知但缓存已不存在 task_id: {}，重新写入 empty 标记".format(task_id))
			cache[task_id] = make_cache_item(status=status)
		else:
			# 保留 created_at，只更新 status 为 empty（终态）
			cache[task_id]["status"] = status
			cache[task_id]["code"] = code

		save_task_cache(cache)
		return json.dumps({"status": 200, "message": "通知成功", "task_id": task_id}, ensure_ascii=False)
	except Exception as e:
		logger.error("notify 处理异常: {}".format(str(e)))
		return json.dumps({"status": 500, "message": "处理异常: {}".format(e)}, ensure_ascii=False)
