import json
import os
import threading
import requests
import time
from typing import Optional, Dict, Any, List
from loguru import logger
import math
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIR = os.path.join(BASE_DIR, "log")


def write_log(user_id, hs_code, country_zh, count):
	"""按月往 log/supplier_search_YYYY-MM.log 追加一行查询记录。

	写日志失败不能影响主流程, 所以整个包一层 try。
	"""
	try:
		os.makedirs(LOG_DIR, exist_ok=True)
		now_ = datetime.now()
		path = os.path.join(LOG_DIR, "supplier_search_{}.log".format(now_.strftime("%Y-%m")))
		line = "{} | user_id={} | hs_code={} | country={} | count={}\n".format(
			now_.strftime("%Y-%m-%d %H:%M:%S"), user_id, hs_code, country_zh, count)
		with open(path, "a", encoding="utf8") as f:
			f.write(line)
	except Exception as e:
		print("写日志失败: {}".format(e))


# ============ 格兰德 (x315.cn) 海关数据配置 ============
# 主站 www.x315.cn / en.x315.cn 已被 WAF 封禁, 移动站 m.x315.cn 正常, 故只走移动站
X315_BASE = "https://m.x315.cn"
X315_PHONE = os.getenv("X315_PHONE", "")
X315_PWD = os.getenv("X315_PWD", "")
# 注意: 必须用桌面 Chrome UA, iPhone/移动 UA 会被登录接口拒绝 (返回 500 请登录)
X315_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
		   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TIMEOUT = 30
# 单个任务的**总**条数上限：格兰德 + 谷歌补充合计不超过 MAX_ROWS，到了就停
MAX_ROWS = 10
# 格兰德接口每页固定返回 50 条贸易记录, 需聚合去重后才是公司数
X315_PAGE_SIZE = 50
X315_MAX_PAGE = 3
# 贸易时间范围: 0=全部 C=最近三年 B=最近一年 A=最近半年
X315_DATE_RANGE = "C"

# DB 缓存命中门槛：库内该 hs_code + 国家 已入库可用条数 >= 该值即视为「条数够」，
# 直接回显库内数据，不再调用格兰德
CACHE_HIT_MIN = 5

_session_lock = threading.Lock()
_local = threading.local()


class X315Error(Exception):
	pass


class X315Banned(X315Error):
	pass


class X315RateLimited(X315Error):
	pass


def _new_session() -> requests.Session:
	s = requests.Session()
	s.headers.update({
		"User-Agent": X315_UA,
		"Referer": X315_BASE + "/",
		"Accept": "application/json, text/plain, */*",
	})
	r = s.get(X315_BASE + "/cms/phone/phoneLogin",
			  params={"phone": X315_PHONE, "pwd": X315_PWD}, timeout=TIMEOUT)
	if r.status_code == 403:
		raise X315Banned("格兰德登录接口 403 封禁")
	try:
		j = r.json()
	except Exception:
		raise X315Error("格兰德登录返回非 JSON (HTTP {}): {}".format(r.status_code, r.text[:120]))
	code = str(j.get("code"))
	if code == "407":
		raise X315RateLimited("格兰德登录触发滑块验证")
	if code == "111":
		raise X315Error("格兰德账号已在其他设备登录")
	if code != "200":
		raise X315Error("格兰德登录失败: {}".format(j))
	data = j.get("data") or {}
	tok = data.get("token") or j.get("token")
	if not tok:
		raise X315Error("格兰德登录未返回 token: {}".format(j))
	s.headers.update({"token": tok, "Content-Type": "application/json;charset=utf-8"})
	s.cookies.set("token", tok, domain=".x315.cn")
	return s


def get_session() -> requests.Session:
	"""线程内复用同一个格兰德 session (单设备登录, 不能频繁新建)。"""
	s = getattr(_local, "s", None)
	if s is not None:
		return s
	with _session_lock:
		s = getattr(_local, "s", None)
		if s is None:
			s = _new_session()
			_local.s = s
	return s


def reset_session():
	with _session_lock:
		_local.s = None


def _load_country_iso2(country_id):
	try:
		with open(os.path.join(BASE_DIR, "util", "country_id.json"), "r", encoding="utf8") as f:
			info = json.loads(f.read())
	except Exception as e:
		logger.warning("读取 country_id.json 失败: {}".format(e))
		return None, None
	node = info.get(str(country_id))
	if not node:
		return None, None
	return node.get("iso2"), node.get("country_zh")


def _x315_trade_page(hs_code: str, country_code: str, page_num: int) -> Dict[str, Any]:
	"""调用格兰德 '采购商列表' 接口, 返回原始 json。

	resultType=1 -> 采购商(进口商)列表; resultType=2 -> 供应商(出口商)列表
	"""
	body = {
		"searchText": hs_code,
		"searchType": "1",
		"hsConsigneeCountryCode": country_code or "",
		"hsShipperCountryCode": "",
		"hsCode": "",
		"hsDesc": "",
		"resultType": "1",
		"pageNum": page_num,
		"dateRange": X315_DATE_RANGE,
		"sort": "1D",
		"cgsEx": "",
		"gysEx": "",
		"tradeType": "2",
	}
	s = get_session()
	try:
		r = s.post(X315_BASE + "/cms/cmsCustoms/newVersionTradeList", json=body, timeout=TIMEOUT)
	except Exception as e:
		raise X315Error("格兰德采购商接口请求异常: {}".format(e))
	if r.status_code == 403:
		raise X315Banned("格兰德采购商接口 403 封禁")
	try:
		j = r.json()
	except Exception:
		raise X315Error("格兰德返回非 JSON (HTTP {}): {}".format(r.status_code, r.text[:150]))
	code = str(j.get("code"))
	if code == "407":
		raise X315RateLimited("格兰德触发滑块验证")
	if code == "111":
		reset_session()
		raise X315Error("格兰德账号已在其他设备登录")
	return j


def search_importers(
		importer_tcode: Optional[str] = None,
		prodesc: Optional[str] = None,
		hs_code: Optional[str] = None,
		company_name: Optional[str] = None,
		country_id: Optional[int] = None,
		from_country_id: Optional[int] = None,
		recent_years: Optional[int] = None,
		exclude_company_types: Optional[str] = None,
		page_index: int = 1,
		page_size: int = 10,
		sort_field: str = "relatedCount",
		sort_type: str = "desc",
		headers: dict = None) -> Dict[str, Any]:
	"""按 HS 编码 + 国家 查进口商列表, 数据源为格兰德海关贸易数据。

	返回结构与特易保持一致, 便于 parseResponse 直接复用:
		{"code": 200, "data": {"result": [...], "total": N}}
	"""
	if not hs_code:
		return {"code": 400, "message": "格兰德接口必须提供 hs_code"}

	country_code, _ = _load_country_iso2(country_id) if country_id is not None else (None, None)

	agg: Dict[str, Dict[str, Any]] = {}
	total = 0
	page = 1
	while page <= X315_MAX_PAGE and len(agg) < page_size:
		j = _x315_trade_page(hs_code, country_code, page)
		if str(j.get("code")) != "200":
			if not agg:
				return {"code": j.get("code"), "message": j.get("msg") or "格兰德查询失败", "data": {"result": [], "total": 0}}
			break
		data = j.get("data") or {}
		rows = data.get("detail") or []
		if page == 1:
			total = data.get("totalNum") or 0
		if not rows:
			break
		for it in rows:
			cid = it.get("CONSIGNEE_ID") or it.get("CONSIGNEE_NAME")
			if not cid:
				continue
			name = (it.get("CONSIGNEE_NAME") or "").strip()
			if not name:
				continue
			date_ = it.get("DATE") or ""
			hs_ = it.get("HS_CODE") or ""
			prod_ = it.get("PRODUCT_DESC") or ""
			node = agg.get(cid)
			if node is None:
				agg[cid] = {
					"name": name,
					"relatedProduct": prod_,
					"maxTradeDate": date_,
					"relatedHsCode": hs_,
					"_cnt": 1,
				}
			else:
				node["_cnt"] += 1
				if date_ > node["maxTradeDate"]:
					node["maxTradeDate"] = date_
				if hs_ and hs_ not in (node["relatedHsCode"] or ""):
					node["relatedHsCode"] = (node["relatedHsCode"] + " " + hs_).strip()
		page += 1

	result = sorted(agg.values(), key=lambda x: (x["_cnt"], x["maxTradeDate"]), reverse=True)
	for r in result:
		r.pop("_cnt", None)

	uniq_total = len(result) if not total else max(total, len(result))
	return {"code": 200, "data": {"result": result[:page_size * 2], "total": uniq_total}}


def parseResponse(response, param, country, country_id):
	input_hscode = param["hs_code"]
	if isinstance(response, str):
		response = json.loads(response)

	data = response["data"]
	results = data.get("result")
	if results is None:
		return None, None
	allCount = data["total"]
	all_page = math.ceil(allCount / X315_PAGE_SIZE) if allCount else 1

	allData = []
	for info in results:
		dict_ = {
			"keyword": info["name"],
			"product_name": info["relatedProduct"],
			"trade_date": info["maxTradeDate"],
			"related_hs_code": info["relatedHsCode"] if info["relatedHsCode"] else input_hscode,
			"input_hs_code": input_hscode,
			"country": country,
			"country_code": country_id,
			"task_id": param["task_id"],
			"task_date": param["task_date"],
			"data_source": "格兰德海关数据"
		}
		allData.append(dict_)
	return allData, all_page


def _load_from_db_cache(hs_code, country_id, param, country_zh):
	"""第一级：DB 缓存优先。

	库内该 hs_code + 国家 已入库的可用行(score>=0.7)直接回显，不再调用格兰德。
	返回 (rows, count)：
	- count >= MAX_ROWS：数据已满，连谷歌补充都不需要（same_tasks 会因条数达上限跳过）
	- CACHE_HIT_MIN <= count < MAX_ROWS：回显库内数据，交由 same_tasks 按剩余额度补谷歌
	- count < CACHE_HIT_MIN：视为未命中，返回 (None, count) 让调用方走格兰德
	"""
	try:
		from util import combo_record
	except Exception as e:
		logger.warning("导入 combo_record 失败, 跳过 DB 缓存: {}".format(e))
		return None, 0
	try:
		count = combo_record.count_available(hs_code, country_id)
	except Exception as e:
		logger.warning("统计 DB 缓存条数失败 hs={} country={}: {}".format(hs_code, country_id, e))
		return None, 0
	if count < CACHE_HIT_MIN:
		return None, count

	try:
		rows = combo_record.fetch_available_rows(hs_code, country_id, limit=MAX_ROWS) or []
	except Exception as e:
		logger.warning("读取 DB 缓存行失败 hs={} country={}: {}".format(hs_code, country_id, e))
		return None, count
	if not rows:
		return None, count

	input_hscode = param["hs_code"]
	allData = []
	for r in rows:
		# 缓存行已含联系方式，必须一并带上：否则下游只能重爬谷歌补全，
		# 缓存「省一次抓取」的价值就不存在了
		allData.append({
			"keyword": r.get("keyword") or r.get("company") or "",
			"product_name": r.get("product_name") or "",
			"trade_date": r.get("trade_date") or "",
			"related_hs_code": r.get("related_hs_code") or input_hscode,
			"input_hs_code": input_hscode,
			"country": r.get("country") or country_zh,
			"country_code": country_id,
			"company": r.get("company") or "",
			"address": r.get("address") or "",
			"phone": r.get("phone") or "",
			"website": r.get("website") or "",
			"task_id": param["task_id"],
			"task_date": param["task_date"],
			"data_source": "数据库缓存"
		})
	return allData, count


def teyi_main(param):
	with open(os.path.join(BASE_DIR, "util", "country_id.json"), "r", encoding="utf8")as f:
		country_info = json.loads(f.read())
	dicts = {
		"task_id": param["task_id"],
		"task_date": param["task_date"],
		# "md5_value": param["md5_value"],
		"status": 200,
		"message": "数据拉取成功",
		"data": []
	}
	hs_code = param["hs_code"]
	# 格兰德检索接口只传 HS 编码前 6 位（6 位是全球统一子目，后几位各国细分不同，传全码常查不到）
	query_hs_code = str(hs_code)[:6]
	country_id = param["country_id"]
	country_info = country_info.get(str(country_id))
	if country_info:
		country_zh = country_info["country_zh"]
	else:
		country_zh = country_id

	allData = []
	user_id = param.get("user_id")

	# ===== 第一级：DB 缓存优先，命中够数就直接回显，不调格兰德 =====
	# 注意 hs_code 用**全码**，与入库时 input_hs_code 的口径一致
	cached_rows, cached_count = _load_from_db_cache(hs_code, country_id, param, country_zh)
	if cached_rows:
		dicts["data"] = cached_rows[:MAX_ROWS]
		dicts["from_cache"] = True
		write_log(user_id, hs_code, country_zh, len(dicts["data"]))
		logger.info("DB 缓存命中 hs={} country={} 已入库{}条, 跳过格兰德".format(
			hs_code, country_zh, cached_count))
		return dicts

	try:
		response = search_importers(hs_code=query_hs_code, country_id=country_id,
									page_index=1, page_size=MAX_ROWS)
		if response and str(response.get("code")) == "200":
			allData, all_page = parseResponse(response, param, country_zh, country_id)
			if allData:
				allData = allData[:MAX_ROWS]
				dicts["data"] = allData
			write_log(user_id, hs_code, country_zh, len(allData or []))
			return dicts
		else:
			msg = (response or {}).get("message") or "格兰德无数据返回"
			write_log(user_id, hs_code, country_zh, 0)
			logger.warning("格兰德查询无结果 hs={} country={}: {}".format(query_hs_code, country_zh, msg))
			return dicts
	except X315Banned as e:
		write_log(user_id, hs_code, country_zh, 0)
		logger.error("格兰德 IP 被封: {}".format(e))
		return "格兰德接口被封禁, 请联系管理员！"
	except X315RateLimited as e:
		write_log(user_id, hs_code, country_zh, 0)
		logger.error("格兰德触发滑块限流: {}".format(e))
		return "格兰德接口触发限流, 请稍后重试！"
	except Exception as e:
		write_log(user_id, hs_code, country_zh, 0)
		logger.exception("格兰德查询异常 hs={}: {}".format(query_hs_code, e))
		if allData and len(allData) > 0:
			allData = allData[:MAX_ROWS]
			dicts["data"] = allData
			return dicts
		return None


def select_hscode(param):
	dicts = {
		"status": 500,
		"message": "",
		"all_page": 1,
		"page": "1",
		"data": []
	}

	data = teyi_main(param)
	if isinstance(data, str):
		dicts["message"] = data
		return dicts
	elif isinstance(data, dict):
		return data
	else:
		return None
	

if __name__ == "__main__":
	param = {
		"country_id": "31",
		"hs_code": "40151900",
		"task_id": "1111111111111111",
		"task_time": "20260411090611",
		"page": "1",
		"md5_value": "5f32c707c018f8c067f184b499e01f1f",
		"task_date": "2026-04-11"
	}
	res = teyi_main(param)
	with open("格兰德数据.json", "w", encoding="utf8")as f:
		f.write(json.dumps(res, ensure_ascii=False, indent=4))
