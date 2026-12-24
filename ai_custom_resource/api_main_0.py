# -*- coding: utf-8 -*-
# @Time : 2025/2/25 11:06

import json
import hashlib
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
# 缓存 TTL：1 小时（超过即视为失效，允许用户重新触发抓取，避免长期空缓存）
CACHE_TTL_SECONDS = 86400


def load_task_cache():
	"""加载缓存文件，并对老格式（字符串值）做迁移兼容"""
	if os.path.exists(TASK_CACHE_FILE):
		with open(TASK_CACHE_FILE, "r", encoding="utf8") as f:
			raw = json.loads(f.read())
		# 老格式：{task_id: "2026-05-22 13:46:13"}
		# 新格式：{task_id: {"created_at": "...", "status": "pending"}}
		migrated = {}
		for tid, val in raw.items():
			if isinstance(val, str):
				migrated[tid] = {"created_at": val, "status": "pending"}
			else:
				migrated[tid] = val
		return migrated
	return {}


def save_task_cache(cache):
	"""保存缓存文件"""
	with open(TASK_CACHE_FILE, "w", encoding="utf8") as f:
		f.write(json.dumps(cache, ensure_ascii=False, indent=4))


def is_cache_expired(cache_item):
	"""判断缓存项是否超过 TTL"""
	try:
		created = datetime.datetime.fromisoformat(cache_item.get("created_at", ""))
		elapsed = (datetime.datetime.now() - created).total_seconds()
		return elapsed > CACHE_TTL_SECONDS
	except (ValueError, TypeError):
		return True  # 时间戳解析失败按过期处理


def make_cache_item(status="pending", code=200):
	"""生成一条新的缓存记录"""
	return {
		"created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
		"status": status,
		"code": code
	}


def _query_db_data(task_id, with_score_filter=True):
	"""查询 DB 返回某个 task_id 的数据。
	返回 dict: {count: int, result: list[dict]}
	with_score_filter: True 时只取 score>=0.7（v2 命中路径用），False 时全量（轮询接口用）
	"""
	sql = "SELECT keyword, trade_date, related_hs_code, input_hs_code, country, company, address, phone, website FROM google_map_data WHERE task_id = %s"
	if with_score_filter:
		sql += " and score >= 0.7"
	sql += " ORDER BY score desc"

	db = SaveMysqlOptimized()
	with db.get_conn() as conn:
		with conn.cursor() as cur:
			count = cur.execute(sql, (task_id,))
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


def _query_db_data_paginated(task_id, page=1, page_size=20, with_score_filter=True):
	"""查询 DB 返回某个 task_id 的分页数据。
	返回 dict: {count: int 总数, result: list[dict] 当前页数据, page, page_size, total_page}
	with_score_filter: True 时只取 score>=0.7
	"""
	if page < 1:
		page = 1
	if page_size < 1:
		page_size = 20
	if page_size > 100:
		page_size = 100  # 保护上限，避免单次返回过多

	# 1. 查 total
	count_sql = "SELECT COUNT(*) FROM google_map_data WHERE task_id = %s"
	if with_score_filter:
		count_sql += " and score >= 0.7"

	# 2. 查当前页数据（score desc 排序，分页用 LIMIT/OFFSET）
	data_sql = (
		"SELECT keyword, trade_date, related_hs_code, input_hs_code, country, "
		"company, address, phone, website FROM google_map_data WHERE task_id = %s"
	)
	if with_score_filter:
		data_sql += " and score >= 0.7"
	offset = (page - 1) * page_size
	data_sql += " ORDER BY score desc LIMIT %s OFFSET %s"

	db = SaveMysqlOptimized()
	with db.get_conn() as conn:
		with conn.cursor() as cur:
			cur.execute(count_sql, (task_id,))
			count = cur.fetchone()[0] or 0

			cur.execute(data_sql, (task_id, page_size, offset))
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


# 接收大集供应商的信息, 并通知到钉钉群
@app.route("/ai/customer/v1", methods=["POST"])
def search_company_product_info_main():
	'''
	{
		"supplier_name": "临沂严选供应链管理有限公司",
		"supplier_id": "666888999",
		"one_cate_name": "五金机械",
		"two_cate_name": "家电五金",
		"three_cate_name": "五角扳手",
        "task_id": "999999999",
        "task_time": "2026-03-05 16:15:29"
	}
	'''
	try:
		params = request.get_data().decode()
		payload = json.loads(params)
		dict_success["task_id"] = payload["task_id"]
		# timestamp, sign = ding_talk_sign()
		# ding_response = ding_talk_ding(timestamp, sign, payload)
		ding_response = "ok"
		if ding_response == "ok":
			logger.info("这是 接收的参数 {}".format(json.dumps(payload, ensure_ascii=False)))
			return dict_success
		else:
			payload["fail"] = "钉钉通知失败----> {}".format(ding_response)
			logger.error("钉钉通知失败---> {}".format(json.dumps(payload, ensure_ascii=False)))
			return dict_success
	except Exception as e:
		dict_error["task_id"] = str(uuid.uuid4())
		dict_error["message"] = "出现异常----> {}".format(e)
		logger.error("接收到请求, 处理错误-----> {}".format(json.dumps(dict_error, ensure_ascii=False)))
		return json.dumps(dict_error, ensure_ascii=False)


def check_param(param):
	task_id = param["task_id"]
	task_time = param["task_time"]
	md5_value = param["md5_value"]
	data = {
		"task_id": task_id,
		"task_time": task_time,
		"md5_value": md5_value,
		"status": "",
		"message": "",
		"data": []
	}
	strs = ""
	md5_value_param = param["md5_value"]
	need_param = ["country_id", "hscode", "task_id", "task_time", "md5_value", "page"]
	for key, val in param.items():
		if key not in need_param:
			data["status"] = 400
			data["message"] = "参数缺失, 请确认参数!"
			return data
		else:
			if key == "md5_value":
				continue
			if val:
				if isinstance(val, str):
					strs += val
				else:
					data["status"] = 400
					data["message"] = "数据类型错误, 请确认参数!"
					return data
			else:
				data["status"] = 400
				data["message"] = "参数缺失, 请确认参数--> {}!".format(key)
				return data
	# print(strs)
	md5_value = hashlib.md5(strs.encode("utf8")).hexdigest()
	if md5_value != md5_value_param:
		data["status"] = 400
		data["message"] = "验签错误, 请确认参数！"
		return data
	return True


def select_hscode(param):
	dicts = {
		# "task_id": param["task_id"],
		# "task_time": param["task_time"],
		# "md5_value": param["md5_value"],
		"status": 500,
		"message": "",
		"all_page": 1,
		"page": "1",
		"data": []
	}
	if test_flag:
		# task_id = param["task_id"]
		# task_time = param["task_time"]
		# md5_value = param["md5_value"]
		data = {
			# "task_id": task_id,
			# "task_time": task_time,
			# "md5_value": md5_value,
			"status": 200,
			"message": "数据拉取成功",
			"all_page": 30,
			"page": "1",
			"data": [
				{
					"company_name": "FAT-SOUM GROUPE",
					"product_name": "",
					"trade_date": "2026-03-10",
					"related_hscode": "40151900",
					"input_hscode": "40151900",
					"country": "布基纳法索"
				},
				{
					"company_name": "DELEGATION DU CICR",
					"product_name": "",
					"trade_date": "2026-04-30",
					"related_hscode": "40151900",
					"input_hscode": "40151900",
					"country": "布基纳法索"
				}
			]
		}
		return data
	else:
		data = teyi_main(param)
		if isinstance(data, str):
			dicts["message"] = data
			return dicts
		return data


# 接收大集供应商的信息, 并通知到钉钉群
@app.route("/hscode/search/v1", methods=["POST"])
def hscode_search_v1():
	params = request.get_data().decode()
	payload = json.loads(params)
	logger.info("这是 接收的参数 \n {}".format(json.dumps(payload, ensure_ascii=False, indent=4)))
	try:
		status = check_param(payload)
		if not isinstance(status, bool):
			return status
		else:
			response = select_hscode(payload)
			logger.info("这是 返回的结果 \n {}".format(json.dumps(response, ensure_ascii=False, indent=4)))
			return json.dumps(response, ensure_ascii=False)
	except Exception as e:
		task_id = payload["task_id"]
		task_time = payload["task_time"]
		md5_value = payload["md5_value"]
		data = {
			"task_id": task_id,
			"task_time": task_time,
			"md5_value": md5_value,
			"status": 500,
			"message": "服务器异常---> {}".format(e),
			"data": []
		}
		logger.error("接收到请求, 处理错误-----> {}".format(json.dumps(dict_error, ensure_ascii=False)))
		return json.dumps(data, ensure_ascii=False)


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
		country_id = payload["country_id"]
		hs_code = payload.get("hs_code", "")
		country_id_ = country_info.get(country_id)
		if not country_id_:
			return json.dumps(dict_error, ensure_ascii=False)

		# 用 country_id + hs_code 生成 md5 作为 task_id
		task_id = hashlib.md5((country_id + hs_code).encode("utf8")).hexdigest()

		# 检查缓存：命中且未过期 → 查数据库返回；命中但已过期 → 剔除后当作未命中重新提交
		cache = load_task_cache()

		# force=1 表示用户主动重提（前端"重新查询"按钮），无论缓存状态都强制剔除并重新提交
		if payload.get("force") == 1:
			logger.info("force=1 强制重提 task_id: {}".format(task_id))
			cache.pop(task_id, None)
			save_task_cache(cache)
		else:
			cache_item = cache.get(task_id)
			
			if cache_item and not is_cache_expired(cache_item):
				logger.info("命中缓存 task_id: {}".format(task_id))
				return hscode_search_result_by_id(task_id)
			elif cache_item:
				# 缓存已过期，剔除并当作未命中
				logger.info("缓存已过期 task_id: {}，重新提交".format(task_id))
				cache.pop(task_id, None)
				save_task_cache(cache)

		# 没有缓存（或已过期）：先查 DB，避免对已有数据重复提交 MQ 重复抓三方
		db_data = _query_db_data(task_id, with_score_filter=True)
		if db_data["count"] > 0:
			# DB 已经有数据 → 补 cache 后直接返回，不再提交 MQ
			cache[task_id] = make_cache_item(status="completed")
			save_task_cache(cache)
			logger.info("DB 已有数据 task_id: {}，跳过 MQ，直接返回".format(task_id))
			return json.dumps({
				"status": 200,
				"message": "已返回结果",
				"count": db_data["count"],
				"task_id": task_id,
				"data": db_data["result"]
			}, ensure_ascii=False)

		# DB 也没数据 → 才提交 MQ 抓取
		payload["task_id"] = task_id
		hs_code_queue_task.delay(payload)
		cache[task_id] = make_cache_item(status="pending")
		save_task_cache(cache)
		logger.info("新增缓存 task_id: {}".format(task_id))

		dict_success["task_id"] = task_id
		return json.dumps(dict_success, ensure_ascii=False)
	except Exception as e:
		logger.error("接收到请求, 处理错误-----> {}".format(str(e)))
		return json.dumps({"status": 500, "message": "服务器异常: {}".format(e)}, ensure_ascii=False)


# HS Code 查询 - v3 分页版（与 v2 同样的缓存/MQ 链路，仅在能直接返回数据时按 page/page_size 切片）
@app.route("/hscode/search/v3", methods=["POST"])
def hscode_search_v3():
	params = request.get_data().decode()
	payload = json.loads(params)

	try:
		logger.info("这是 接收的参数 \n {}".format(json.dumps(payload, ensure_ascii=False, indent=4)))
		country_id = payload["country_id"]
		hs_code = payload.get("hs_code", "")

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

		# 用 country_id + hs_code 生成 md5 作为 task_id
		task_id = hashlib.md5((country_id + hs_code).encode("utf8")).hexdigest()

		# 检查缓存
		cache = load_task_cache()

		# force=1 表示用户主动重提
		if payload.get("force") == 1:
			logger.info("force=1 强制重提 task_id: {}".format(task_id))
			cache.pop(task_id, None)
			save_task_cache(cache)
		else:
			cache_item = cache.get(task_id)
			# print(cache_item)
			# if cache_item:
			# 	logger.info("命中缓存 task_id: {}".format(task_id))
			# 	return hscode_search_result_by_id(task_id)
			if cache_item and not is_cache_expired(cache_item):
				logger.info("命中缓存 task_id: {}，page={}, page_size={}".format(task_id, page, page_size))
				return hscode_search_v3_result_by_id(task_id, page, page_size)
			elif cache_item:
				logger.info("缓存已过期 task_id: {}，重新提交".format(task_id))
				cache.pop(task_id, None)
				save_task_cache(cache)

		# 没命中缓存：先查 DB，避免对已有数据重复提交 MQ
		db_data = _query_db_data_paginated(task_id, page=page, page_size=page_size, with_score_filter=True)
		if db_data["count"] > 0:
			# DB 已有数据 → 补 cache 后按分页返回
			cache[task_id] = make_cache_item(status="completed", code=200)
			save_task_cache(cache)
			logger.info("DB 已有数据 task_id: {}，跳过 MQ，按分页直接返回".format(task_id))
			return json.dumps({
				"status": 200,
				"message": "已返回结果",
				"count": db_data["count"],
				"page": db_data["page"],
				"page_size": db_data["page_size"],
				"total_page": db_data["total_page"],
				"task_id": task_id,
				"data": db_data["result"]
			}, ensure_ascii=False)

		# DB 也没数据 → 才提交 MQ 抓取（异步处理期间分页信息无意义，给默认值即可）
		payload["task_id"] = task_id
		hs_code_queue_task.delay(payload)
		cache[task_id] = make_cache_item(status="pending")
		save_task_cache(cache)
		logger.info("新增缓存 task_id: {}".format(task_id))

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
	country_id = payload.get("country_id", "")
	hs_code = payload.get("hs_code", "")
	dicts = {
		"country_id": country_id,
		"hs_code": hs_code,
		"count": 0
	}
	if country_id and hs_code:
		task_id = hashlib.md5((country_id + hs_code).encode("utf8")).hexdigest()
		count_sql = "SELECT COUNT(*) FROM google_map_data WHERE task_id = %s and score >= 0.7"
		db = SaveMysqlOptimized()
		with db.get_conn() as conn:
			with conn.cursor() as cur:
				cur.execute(count_sql, (task_id,))
				count = cur.fetchone()[0] or 0
		dicts["count"] = count
	return json.dumps(dicts, ensure_ascii=False)
	

def hscode_search_v3_result_by_id(task_id, page=1, page_size=20):
	"""根据 task_id 返回分页查询结果（v3 用）。
	优先级：
	  1. 缓存 status=empty（消费者端已确认第三方无数据）→ status=204, 终态
	  2. DB 有数据 → status=200, 按 page/page_size 返回
	  3. DB 无数据 → status=202, 任务处理中
	"""
	# 边界再保一次（缓存命中后调用，防止调用方传入非法值）
	if page < 1:
		page = 1
	if page_size < 1:
		page_size = 20
	if page_size > 100:
		page_size = 100

	# 终态优先
	cache = load_task_cache()
	cache_item = cache.get(task_id)
	if cache_item and cache_item.get("code") == 204:
		return json.dumps({
			"status": 204,
			"message": "该 HS Code 暂无数据",
			"count": 0,
			"page": page,
			"page_size": page_size,
			"total_page": 0,
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)

	db_data = _query_db_data_paginated(task_id, page=page, page_size=page_size, with_score_filter=True)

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
	else:
		return json.dumps({
			"status": 202,
			"message": "任务处理中，暂无数据，请稍候",
			"count": 0,
			"page": page,
			"page_size": page_size,
			"total_page": 0,
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)


def hscode_search_result_by_id(task_id):
	"""根据 task_id 返回查询结果。
	优先级：
	  1. 缓存 status=empty（消费者端已确认第三方无数据）→ status=204, 终态，无需查 DB
	  2. DB 有数据 → status=200
	  3. DB 无数据 → status=202, 任务处理中
	"""
	# 终态优先：消费者端已通知该查询无数据，直接返回 204，不再查 DB
	cache = load_task_cache()
	cache_item = cache.get(task_id)
	if cache_item and cache_item.get("code") == 204:
		return json.dumps({
			"status": 204,
			"message": "该 HS Code 在第三方暂无数据",
			"count": 0,
			"task_id": task_id,
			"data": []
		}, ensure_ascii=False)
	elif cache_item and cache_item.get("code") == 200:
		# 任务提交了, 但还没执行
		if cache_item.get("status") == "pending":
			return json.dumps({
				"status": 202,
				"message": "任务处理中，暂无数据，请稍候",
				"count": 0,
				"task_id": task_id,
				"data": []
			}, ensure_ascii=False)
		elif cache_item.get("status") == "completed":
			db_data = _query_db_data(task_id, with_score_filter=True)
			count = db_data["count"]
			result = db_data["result"]
			return json.dumps({
				"status": 200,
				"message": "命中缓存，已返回结果",
				"count": count,
				"task_id": task_id,
				"data": result
			}, ensure_ascii=False)


# 根据 task_id 查询数据库，检查任务数据是否已抓取
@app.route("/hscode/search/result", methods=["POST"])
def hscode_search_result():
	try:
		params = request.get_data().decode()
		payload = json.loads(params)
		task_id = payload.get("task_id", "")

		if not task_id:
			return json.dumps({"status": 400, "message": "缺少 task_id", "task_id": "", "data": []}, ensure_ascii=False)

		# 终态优先：消费者端已通知该查询无数据，直接返回 204，不再查 DB
		cache = load_task_cache()
		cache_item = cache.get(task_id)
		if cache_item and cache_item.get("status") == "empty":
			return json.dumps({
				"status": 204,
				"message": "该 HS Code 在第三方暂无数据",
				"count": 0,
				"task_id": task_id,
				"data": []
			}, ensure_ascii=False)

		db_data = _query_db_data(task_id, with_score_filter=True)
		count = db_data["count"]
		result = db_data["result"]

		if count > 0:
			return json.dumps({
				"status": 200,
				"message": "查询成功",
				"count": count,
				"task_id": task_id,
				"data": result
			}, ensure_ascii=False)
		else:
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

