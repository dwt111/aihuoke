import json
import os
import requests
import time
from typing import Optional, Dict, Any
from loguru import logger
import math

APP_ID = os.getenv("TOPEASE_APP_ID", "")
APP_SECRET = os.getenv("TOPEASE_APP_SECRET", "")
BASE_URL = "https://openapi.topease.net"
TIMEOUT = 30

_cached_token: Optional[str] = None
_token_expire_at: float = 0.0


def get_access_token():
	"""获取或刷新 access_token"""
	global _cached_token, _token_expire_at
	
	now = time.time()
	
	# 如果 token 还有效，直接返回
	if _cached_token and now < _token_expire_at:
		return _cached_token
	
	# 获取新 token
	url = f"{BASE_URL}/OAuth/GetAccessToken"
	data = {
		"appId": APP_ID,
		"appSecret": APP_SECRET,
		"grantType": "Bearer"
	}
	count = 0
	while count <= 3:
		try:
			resp = requests.post(url, data=data, timeout=TIMEOUT)
			resp.raise_for_status()
			result = resp.json()
			if result.get("code") != 200:
				raise Exception(f"获取 token 失败: {result}")
			token_data = result.get("data", {})
			_cached_token = token_data.get("access_token")
			expires_in = token_data.get("expires_in", 3600)
			_token_expire_at = now + expires_in - 60  # 提前60秒过期
			return _cached_token
		except:
			count += 1
			time.sleep(2)
	return None
	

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
		headers: dict="headers") -> Dict[str, Any]:
	
	if not any([importer_tcode, prodesc, hs_code, company_name]):
		return {"code": 400, "message": "至少填写一个查询条件"}
	
	url = f"{BASE_URL}/importer/Search"
	data: Dict[str, str] = {}
	
	if importer_tcode:
		data["importerTCode"] = importer_tcode.strip()
	if prodesc:
		data["prodesc"] = prodesc.strip()
	if hs_code:
		data["hsCode"] = hs_code.strip()
	if company_name:
		data["companyName"] = company_name.strip()
	if country_id is not None:
		data["countryId"] = str(country_id)
	if from_country_id is not None:
		data["fromCountryId"] = str(from_country_id)
	if recent_years is not None:
		data["recentYears"] = str(recent_years)
	if exclude_company_types:
		data["excludeCompanyTypes"] = exclude_company_types
	
	data["pageIndex"] = str(page_index)
	data["pageSize"] = str(page_size)
	data["sortField"] = sort_field
	data["sortType"] = sort_type
	# 发送请求
	resp = requests.post(url, data=data, headers=headers, timeout=TIMEOUT)
	resp.raise_for_status()
	return resp.json()


def parseResponse(response, param, country):
	input_hscode = param["hs_code"]
	dicts = {
		# "task_id": param["task_id"],
		# "task_time": param["task_time"],
		# "md5_value": param["md5_value"],
		"status": 200,
		"message": "数据拉取成功",
		"data": []
	}
	if isinstance(response, str):
		response = json.loads(response)
	
	data = response["data"]
	results = data["result"]
	allCount = data["total"]
	all_page = math.ceil(allCount / 20)
	dicts["all_page"] = all_page
	
	allData = []
	for info in results:
		dict_ = {
			"company_name": info["name"],
			"product_name": info["relatedProduct"],
			"trade_date": info["maxTradeDate"],
			"related_hscode": info["relatedHsCode"] if info["relatedHsCode"] else input_hscode,
			"input_hscode": input_hscode,
			"country": country
		}
		allData.append(dict_)
	return allData, all_page


def teyi_main(param):
	with open("utils/country_id.json", "r", encoding="utf8")as f:
		country_info = json.loads(f.read())
	dicts = {
		# "task_id": param["task_id"],
		# "task_time": param["task_time"],
		# "md5_value": param["md5_value"],
		"status": 200,
		"message": "数据拉取成功",
		"data": []
	}
	hs_code = param["hs_code"]
	country_id = param["country_id"]
	country_info = country_info.get(country_id)
	if country_info:
		country_zh = country_info["country_zh"]
	else:
		country_zh = country_id
	
	token = get_access_token()
	if token is None:
		return "token 获取失败, 请联系管理员！"
	# 构建请求参数
	headers = {"Authorization": f"Bearer {token}"}
	response = search_importers(hs_code=hs_code, country_id=country_id, page_index=1, page_size=20, headers=headers)
	allData, all_page = parseResponse(response, param, country_zh)
	if all_page > 1:
		if all_page >= 3:
			all_page = 3
		for page in range(2, all_page+1):
			response = search_importers(hs_code=hs_code, country_id=country_id, page_index=page, page_size=20, headers=headers)
			allData_, all_page = parseResponse(response, param, country_zh)
			allData += allData_
	dicts["data"] = allData
	return dicts
	
	
if __name__ == "__main__":
	param = {
		"country_id": "31",
		"hs_code": "40151900",
		"task_id": "1111111111111111",
		"task_time": "20260411090611",
		"page": "1",
		"md5_value": "5f32c707c018f8c067f184b499e01f1f"
	}
	res = teyi_main(param)
	with open("特意数据.json", "w", encoding="utf8")as f:
		f.write(json.dumps(res, ensure_ascii=False, indent=4))
