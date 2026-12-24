import os.path
import random
import re
import xlwt
import sys
import json
import time
from DrissionPage import ChromiumPage, ChromiumOptions
from .similarity import score_main
_platform = sys.platform

latitude = {
	"VN": ["13.874386,108.244541,11z", "15.197843,108.244541,4z", "13.700858,108.912632,10z",
	       "11.995961,107.495612,11z", "16.4534975,107.4212111,12z", "15.1538923,108.5304738,11z",
	       "15.5550424,95.2313372,5z",
	       "10.7536469,105.4459955,9z"],  # 越南
	"LU": ["20.780312,101.778651,10z", "18.608304,104.503260,10z", "21.497599,102.262049,10z",
	       "22.099440,101.998377,10z"],  # 老挝
	"KH": ["12.787298,106.889729,10z", "12.680137,106.450276,10z", "13.884538,106.539629,10z",
	       "12.526204,106.539629,10z"],  # 柬埔寨
	"TH": ["13.756331,100.501765,10z", "18.788344,98.985301,10z", "7.008647,100.474687,10z",
	       "15.229961,104.856422,10z"],  # 泰国
	"MM": ["16.866069,96.195099,10z", "21.974733,96.083591,10z", "19.747465,96.078510,10z",
	       "20.146241,94.882162,10z"],  # 缅甸
	"MY": ["3.139003,101.686855,10z", "5.416393,100.332678,10z", "1.553278,110.359213,10z",
	       "5.980408,116.073457,10z"],  # 马来西亚
	"SG": ["1.352083,103.819836,10z", "1.322423,103.974374,10z", "1.383401,103.891447,10z",
	       "1.280095,103.850949,10z"],  # 新加坡
	"ID": ["-6.208763,106.845599,10z", "-7.257472,112.752088,10z", "-8.670458,115.212629,10z",
	       "0.507068,101.447779,10z", "-6.2293796,106.6647026,11z", "-6.903272,107.560755,12z",
	       "-7.2754417,112.6302812,12z",
	       "-4.0127074,119.5969476,13z"],  # 印度尼西亚
	"BN": ["4.903052,114.939821,10z", "4.620671,114.727669,10z", "4.583333,114.183333,10z",
	       "5.033333,115.066667,10z"],  # 文莱
	"PH": ["14.599512,120.984219,10z", "10.315699,123.885437,10z", "7.072151,125.609154,10z",
	       "16.402333,120.596007,10z"],  # 菲律宾
	"TL": ["-8.556856,125.540640,10z", "-8.928611,125.409167,10z", "-9.303056,125.258056,10z",
	       "-8.728611,125.643611,10z"],  # 东帝汶
	"MX": ["30.3846356,-109.5752604", "20.8735921,-102.2038164", "19.3242528,-100.9246442",
	       "18.4583297,-97.448566", "25.6489848,-100.4738142", "29.0832879,-111.3001738,11z",
	       "28.3048635,-116.3126359,6z", "25.05476,-112.6535796,5.93z",
	       "19.3903177,-99.7676221,10z"],  # 墨西哥
	"JP": ["34.6774834,135.174185,11z", "33.6489782,129.6400293,10z", "38.3090123,139.5201333,9z",
	       "42.9841446,140.6240915,10z"],  # 日本
	"PL": ["52.3993061,16.2778576,10z", "51.7718923,18.8567791,10z", "52.2317146,20.4373844,10z",
	       "54.3598796,18.0662352,10z"],  # 波兰
	"DE": ["50.1199815,8.012737,10z", "49.581383,9.5860823,7.66z", "50.9229865,6.5209832,9.7z",
	       "50.9564742,6.3435023,10z"],  # 德国
	"AE": ["23.9085005,52.0275642,8.89z", "23.6747718,53.6975857,17z", "24.3870994,54.2289534,10z",
	       "24.1932167,55.5820525,11z"],  # 阿联酋
	"BR": ["-3.0437955,-60.5911453,10z", "-11.8579145,-76.8874436,5z", "-9.1633774,-58.3906073,6z",
	       "-23.7556707,-73.1805539,4.39z"],  # 巴西
	"TR": ["39.7651897,30.2329698,11z", "39.902232,32.1388622,10z", "38.7222792,34.8462767,10z",
	       "36.9963311,34.6641454,10z"],  # 土耳其
	"US": ["45.0827106,-73.9948936,7z", "40.6963297,-74.6035781,10z", "38.993152,-117.8856988,5z",
	       "44.8089888,-125.5349445,5.3z", "38.8936071,-77.3264221,11z", "40.0013517,-75.7419302,10z"],  # 美国
	"ZA": ["-30.1471514,22.083841,7z", "-29.7735617,25.330301,8z", "-28.723217,24.411348,11z",
	       "-28.4241551,23.3481892,6.9z"],  # 南非
	"IN": ["28.5272978,76.8971246,11z", "19.7278742,60.9909004,4z", "17.4120342,77.7840295,10z",
	       "21.1611204,78.7606419,11z"],  # 印度
	"SA": ["23.8716691,34.4187346,5z", "27.526079,41.5100202,11z", "29.9020873,39.9445546,11z",
	       "24.4712955,39.4527439,11z",
	       "21.4501099,38.5516578,9z", "24.7249979,46.1630455,9z", "26.3478944,43.7586123,11z"]
}
userAgentList = [
	'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/95.0.4638.69 Safari/537.3',
	'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/60.0.3100.0 Safari/537.36',
	'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:95.0) Gecko/20100101 Firefox/95.0'
]

def _resolve_browser_path():
	"""解析浏览器路径：优先环境变量，其次探测常见安装位置，都没有则返回 None。
	多机器部署时各机 Edge/Chrome 安装位置可能不同，避免写死路径导致起不来。"""
	env_path = os.getenv("BROWSER_PATH") or os.getenv("EDGE_PATH")
	if env_path and os.path.exists(env_path):
		return env_path
	for candidate in (
		r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
		r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
		r'C:\Program Files\Google\Chrome\Application\chrome.exe',
		r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
	):
		if os.path.exists(candidate):
			return candidate
	return None


co = ChromiumOptions()
_browser_path = _resolve_browser_path()
if _browser_path:
	co.set_browser_path(_browser_path)
	print("使用浏览器: {}".format(_browser_path))
else:
	print("未探测到 Edge/Chrome，交由 DrissionPage 使用默认浏览器")
# 用随机空闲端口 + 独立用户目录，避免连到 9222 上残留的旧浏览器（那样就不会新起 Edge）
co.auto_port()
co.set_load_mode("none")
# 非 Windows（如香港 Linux 抓取服务）无图形界面，必须无头运行；
# root 运行 Chromium 需要 --no-sandbox，小内存/容器环境加 --disable-dev-shm-usage 防崩
if _platform != "win32":
	co.headless(True)
	co.set_argument('--no-sandbox')
	co.set_argument('--disable-dev-shm-usage')
	co.set_argument('--disable-gpu')
co.set_argument('--disable-extensions')
driver = ChromiumPage(co)


def foreign_agency_proxy():
	entry4 = 'http://{}:{}@us.ipwo.net:7878'.format("eamor123_custom_zone_US",
	                                                "qq123456")  # 美国境内混拨
	entry5 = 'http://{}:{}@as.ipwo.net:7878'.format("eamor123_custom_zone_US",
	                                                "qq123456")  # 欧洲混拨
	entry6 = 'http://{}:{}@eu.ipwo.net:7878'.format("eamor123_custom_zone_US",
	                                                "qq123456")  # 韩国混拨
	# ipList = [entry1, entry2, entry3, entry4, entry5, entry6]
	# ipList = [entry1, entry2, entry3]
	ipList = [entry4, entry5, entry6]
	entry = random.choice(ipList)
	proxy = {
		'http': entry,
		'https': entry,
	}
	return proxy


def searchGoogleMapCompany(driver, searchObj):
	company_ = searchObj["keyword"]
	countryCode = searchObj["country_code"]
	
	latitude_ = latitude.get(countryCode)
	if latitude_:
		latitude__ = random.choice(latitude_)
	else:
		latitude__ = "10.9122486,106.7853199,12z"
	# url = f"https://www.google.com/maps/search/{company_}/@{latitude__}?entry=ttu&gl={countryCode.lower()}"
	# url = f"https://www.google.com/maps/search/{company_}/@{latitude__}?gl={countryCode.lower()}"
	# 国家限定：gl 用 ISO2 偏置搜索结果，避免土耳其公司搜出德国分部这类跨国错配（与 _search_once 口径一致）
	iso2 = _resolve_iso2(str(countryCode or ""))
	url = f"https://www.google.com/maps/search/{company_}"
	if iso2:
		url += "?gl={}".format(iso2.lower())
	
	print(f"Generated URL: {url}")
	
	try:
		driver.get(url)
		time.sleep(2)
	except Exception as e:
		print(f"driver请求页面异常---------------》》》{e}")
		return []
	
	html = driver.html
	
	if "提出修改建议" in html or "Suggest an edit" in html or "情報の修正を提案" in html:
		return html
	
	element_xpath = '//div[@role="main"]/div/div'
	try:
		element = driver.ele("xpath:{}".format(element_xpath), timeout=10)
	except Exception as e:
		print(f"无法定位元素-----------------》》》{e}")
		return []
	
	count = 0
	if "没有其他结果了" in driver.html or "You've reached the end of the list." in driver.html:
		html = driver.html
	else:
		while True:
			try:
				driver.run_js("arguments[0].scrollTop += 3000;", element)
				if "没有其他结果了" in driver.html:
					print("没有其他结果了--------------------------------------------")
					html = driver.html
					break
				elif "You've reached the end of the list." in driver.html:
					print("You've reached the end of the list.--------------------------------------------")
					html = driver.html
					break
				time.sleep(3)
				html = driver.html
				count += 1
				if count >= 1:
					break
			except Exception as e:
				print(f"滚动页面异常-----------------》》》{e}")
				html = driver.html
				break
	html = driver.html
	objList = re.findall('<a class=".*?aria-label="(.*?)".*?href="(.*?)"', html, re.S)
	urlList = []
	
	for index, obj in enumerate(objList):
		if len(obj) == 2:
			url = obj[1]
			if "place" in url:
				dicts = {
					"company": obj[0],
					"detailUrl": obj[1],
					"search_key": company_,
					"search_key_country_code": countryCode
				}
				urlList.append(dicts)
	return urlList


_country_iso2 = None


def _resolve_iso2(country_code):
	"""把 country_id 或 ISO2 统一解析成 ISO2（'296' -> 'AS'，'my' -> 'MY'）。

	latitude 字典与 Google 的 gl 参数都只认 ISO2，传 country_id 会全部落空。
	"""
	global _country_iso2
	if not country_code:
		return ""
	code = str(country_code).strip()
	if len(code) == 2 and code.isalpha():
		return code.upper()
	if _country_iso2 is None:
		path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
		                    "..", "..", "util", "country_id.json")
		try:
			with open(path, "r", encoding="utf8") as f:
				raw = json.load(f)
			_country_iso2 = {k: (v.get("iso2") or "").upper() for k, v in raw.items()}
		except Exception as e:
			print(f"读取 country_id.json 失败------> {e}")
			_country_iso2 = {}
	return _country_iso2.get(code, "")


def _parse_product_mix(productMixInfo):
	"""把 productMixInfo 解析成组合列表。

	格式：`组合1,组合2,...`（**英文逗号**分隔多个组合），
	每组合 = `精简体语种字段@@英语商品@@英语国家名`（组内旧写法 && 也兼容）。

	返回 list[ (lang_field, en_product, en_country) ]：
	- 无字段                -> []
	- 一句话(无分隔符)       -> [("整句", "", "")]
	- 多组合                -> [("段1", "段2", "段3"), ...]，缺段补""
	"""
	if not productMixInfo:
		return []
	# 英文逗号分隔「组合」
	groups = [g.strip() for g in str(productMixInfo).strip().split(",") if g.strip()]
	result = []
	for g in groups:
		# 组内 @@ 分隔三段（兼容旧的 &&）
		sep = "@@" if "@@" in g else ("&&" if "&&" in g else None)
		if sep:
			parts = [p.strip() for p in g.split(sep)]
			lang = parts[0] if len(parts) > 0 else ""
			en_p = parts[1] if len(parts) > 1 else ""
			en_c = parts[2] if len(parts) > 2 else ""
		else:
			# 组内无分隔符：视为一条短语(语种字段)，无英语商品/国家
			lang, en_p, en_c = g, "", ""
		result.append((lang, en_p, en_c))
	return result


def _build_product_row(param, searchword, name, info):
	"""把一条谷歌详情组装成入库消息。"""
	return {
		"keyword": searchword,
		"company": info.get("company") or name,
		"address": info.get("address", ""),
		"phone": info.get("phone", ""),
		"category": info.get("category", ""),
		"website": info.get("website", ""),
		"plus_code": info.get("plus_code", ""),
		"web_code": info.get("web_code", "1"),
		"data_type": "2",  # 2=谷歌地图补充行(区别于特易的1)
		"data_source": "谷歌地图",
		"product_name": searchword,
		"trade_date": param.get("trade_date", ""),
		"related_hs_code": param.get("related_hs_code", param.get("hs_code", "")),
		"input_hs_code": param.get("input_hs_code", param.get("hs_code", "")),
		"country": param.get("country", ""),
		"country_code": param.get("country_code", ""),
		"task_id": param.get("task_id", ""),
		"task_date": param.get("task_date", ""),
	}


def search_product_country(param, limit=10):
	"""商品名+国家 补充爬虫入口。

	直接用后端翻译好的「商品混品信息 productMixInfo」去 Google Maps
	搜索海外采购商，逐家抓取详情，返回可入库的消息（list[dict]）。

	与现有按公司名搜索的 main() 不同：
	- 由 productMixInfo 命中的公司未必与 keyword 强匹配，不调用 score_main 择优；
	- 不做单个公司去重、不设 0.6 相似度门槛，取前 limit 家直接返回。

	productMixInfo 兼容三种形态（_parse_product_mix）：
	- 无字段：不补谷歌（走调用方判断）
	- 一句话：主搜索词=整句
	- &&三段：主搜索词=第1段，并用「商品+国家」做第二级回退
	两级回退：主搜索词搜出 0 条 → 用「商品 + 国家」再搜一次 → 仍 0 条则返回空。
	"""
	global driver
	productMixInfo = param.get("productMixInfo") or param.get("keyword")
	# 组合列表：[(lang_field, en_product, en_country), ...]
	groups = _parse_product_mix(productMixInfo)
	iso2 = _resolve_iso2(str(param.get("country_code", "") or ""))

	def _search_once(searchword):
		from urllib.parse import quote
		company_ = quote(searchword)

		latitude_ = latitude.get(iso2) if iso2 else None
		# 商品名搜索：只用 gl 限定国家。
		# 不加坐标：随机落点可能落在该国无匹配商家的区域(如马来东马)，反而搜出 0 条
		url = "https://www.google.com/maps/search/{}".format(company_)
		if iso2:
			url += "?gl={}".format(iso2.lower())
		print(f"Generated Product-Country URL: {url}")

		try:
			driver.get(url)
			time.sleep(2)
		except Exception as e:
			print(f"driver请求商品搜索页面异常---------------》》》{e}")
			return []

		html = driver.html
		# 详情页判定：谷歌跳到详情页(URL 含 /maps/place/，或页面出现 id="searchbox")。
		# 跳转可能滞后，这里最多等 10 秒；命中就解析当前详情页，不再走结果列表
		detail_html = ""
		for _ in range(10):
			cur = driver.html
			if "/maps/place/" in (driver.url or "") or 'id="searchbox"' in cur:
				detail_html = cur
				break
			time.sleep(1)
		if detail_html:
			info = parseEnterDetailInfo(detail_html) or {}
			# parseEnterDetailInfo 靠退化正则，改版后常全空；用 DOM 兜底抓商家名/地址/电话
			try:
				_enhance_from_dom(driver, info)
			except Exception:
				pass
			name = info.get("company", "").strip()
			if name or info.get("address") or info.get("phone"):
				print(f"命中详情页，直接捕获: {name}")
				return [_build_product_row(param, searchword, name, info)]
			return []
		html = driver.html
		if "提出修改建议" in html or "Suggest an edit" in html or "情報の修正を提案" in html:
			return []

		element_xpath = '//div[@role="main"]/div/div'
		try:
			element = driver.ele("xpath:{}".format(element_xpath), timeout=10)
		except Exception as e:
			print(f"无法定位元素-----------------》》》{e}")
			return []

		count = 0
		if "没有其他结果了" in driver.html or "You've reached the end of the list." in driver.html:
			html = driver.html
		else:
			while True:
				try:
					driver.run_js("arguments[0].scrollTop += 3000;", element)
					if "没有其他结果了" in driver.html:
						html = driver.html
						break
					elif "You've reached the end of the list." in driver.html:
						html = driver.html
						break
					time.sleep(3)
					html = driver.html
					count += 1
					if count >= 1:
						break
				except Exception as e:
					print(f"滚动页面异常-----------------》》》{e}")
					html = driver.html
					break
		html = driver.html

		objList = re.findall('<a class=".*?aria-label="(.*?)".*?href="(.*?)"', html, re.S)
		result = []
		for obj in objList:
			if len(result) >= limit:
				break
			if len(obj) == 2 and "place" in obj[1]:
				item = {
					"company": obj[0],
					"detailUrl": obj[1],
				}
				try:
					detail_html = getDetailContent(driver, item)
					time.sleep(2)
					info = parseEnterDetailInfo(detail_html) if detail_html else {}
				except Exception as e:
					print(f"抓取商品家详情异常------->, {e}")
					info = {}
				result.append(_build_product_row(param, searchword, obj[0], info))
		return result

	# 逐组合搜索：每个组合先以「精简体语种字段」搜，0 条时回退「英语商品 + 英语国家名」。
	# 任一组合命中即返回；全部组合 0 条才返回空（让调用方判"无结果"）。
	rows = []
	for lang_field, en_product, en_country in groups:
		if lang_field:
			print(f"组合搜索(语种): {lang_field}")
			rows = _search_once(lang_field)
		else:
			rows = []
		if rows:
			break
		# 主(语种)词 0 条 → 该组合回退：英语商品 + 英语国家
		fallback = "{} {}".format(en_product, en_country).strip() if en_product else ""
		if fallback and fallback != lang_field:
			print(f"语种词0条，回退英语搜索: {fallback}")
			rows = _search_once(fallback)
			if rows:
				break
	# 没有任何组合信息(无 productMixInfo)：兜底用整句/keyword 搜一次
	if not groups and productMixInfo:
		rows = _search_once(str(productMixInfo))
	return rows


def getDetailContent(driver, param):
	url = param["detailUrl"]
	try:
		driver.get(url)
		time.sleep(2)
		html = driver.html
		return html
	except Exception as e:
		return None
	


def _enhance_from_dom(driver, info):
	"""parseEnterDetailInfo 正则失效时，用 DOM 定位兜底补详情页字段。只补空字段。"""
	try:
		h1 = driver.ele("xpath://h1", timeout=3)
		if h1 and not info.get("company"):
			info["company"] = h1.text.strip()
	except Exception:
		pass
	if not info.get("address"):
		try:
			a = driver.ele("xpath://a[starts-with(@href,'/maps?') or contains(@href,'%AD%】')]",
			               timeout=2)
		except Exception:
			a = None
		if not a:
			try:
				a = driver.ele("xpath://button[contains(@aria-label,'地址') ] | //a[contains(@aria-label,'地址')]",
				               timeout=2)
			except Exception:
				a = None
		try:
			addr = driver.ele("xpath://div[@role='main']//button | //div[@role='main']//a", timeout=2)
		except Exception:
			addr = None
		# 地址项通常是最长的一行，用 aria-label 含「地址」或全角/半角「地址」前缀
		if a and a.get_attribute("aria-label"):
			info["address"] = a.get_attribute("aria-label")
	if not info.get("phone"):
		try:
			ph = driver.ele("xpath://a[starts-with(@data-item-id,'phone:')]", timeout=2)
			if ph:
				info["phone"] = "tel:" + ph.get_attribute("data-item-id")
		except Exception:
			pass
	if not info.get("website"):
		try:
			web = driver.ele("xpath://a[@data-item-id='authority']", timeout=2)
			if web and web.get_attribute("data-value") != "1":
				info["website"] = web.get_attribute("href") or ""
		except Exception:
			pass


def parseEnterDetailInfo(response):
	dicts = {
		"address": "",
		"phone": "",
		"category": "",
		"website": "",
		"plus_code": "",
		"company": "",
		"data_type": "1",
		"web_code": "1"
	}
	company_ = re.findall('<div aria-expanded="false" aria-label="(.*?)" id="searchbox"', response, re.S)
	if company_:
		dicts["company"] = company_[0]
	else:
		title = re.findall('<title>(.*?)</title>', response, re.S)
		if len(title) == 1:
			title = title[0].replace("- Google 地图", "").strip()
			dicts["company"] = title
	
	category = re.findall('jsaction="pane.rating.category">(.*?)</button>', response, re.S)
	# print(category)
	if category:
		dicts["category"] = category[0]
	else:
		category = re.findall('category">(.*?)</', response, re.S)
		if category:
			dicts["category"] = category[0]
	
	address = re.findall('aria-label="地址: (.*?)"', response, re.S)
	# print(address)
	if address:
		dicts["address"] = address[0]
	
	website = re.findall('aria-label="网站: (.*?)"', response, re.S)
	website_ = re.findall('data-item-id="authority".*?href="(.*?)"', response, re.S)
	# print(website)
	# print(website_)
	if website and website_:
		if website[0] in website_[0]:
			dicts["website"] = website_[0]
		elif website_:
			dicts["website"] = website_[0]
		elif website:
			dicts["website"] = website[0]
	
	phone = re.findall('aria-label="电话: (.*?)"', response, re.S)
	phone_ = re.findall('data-item-id="phone:tel:(.*?)"', response, re.S)
	if phone:
		dicts["phone"] = phone[0]
	
	# print(phone)
	
	plusCode = re.findall('aria-label="Plus Code: (.*?)"', response, re.S)
	# print(plusCode)
	if plusCode:
		dicts["plus_code"] = plusCode[0]
	
	def parseWebCode(response):
		dataJson = re.findall('APP_INITIALIZATION_STATE=(.*?)window\.APP_FLAGS', response, re.S)
		# print(dataJson)
		data = dataJson[0][:-1]
		
		if isinstance(data, str):
			data = json.loads(data)
			# print(data)
			for index, data_ in enumerate(data):
				if index == 3:
					# print(333333)
					for index__, data__ in enumerate(data_):
						# print("当前的索引是 {}".format(index__))
						# print(data__)
						if index__ == 2:
							# print(22222)
							if data__ and ")]}'" in data__:
								data___ = re.findall('\)]}\'(.*?)$', data__, re.S)
								if data___:
									data____ = data___[0]
									
									# 			# print(type(data____))
									if isinstance(data____, str):
										data____ = json.loads(data____)
									# with open("aaaaaa.txt", "w", encoding="utf8") as f:
									#     f.write(json.dumps(data____, ensure_ascii=False, indent=4))
									for index____, ___ in enumerate(data____):
										# print("当前索引是 ==============  {}".format(index____))
										# print(___)
										# print(___)
										# print(json.dumps(___, ensure_ascii=False))
										if index____ == 0:
											for _i, _data in enumerate(___):
												if _i == 1:
													for __i, __data in enumerate(_data):
														for ___i, ___data in enumerate(__data):
															# print("当前的index为 {}".format(___i))
															# print(___i, json.dumps(___data, ensure_ascii=False))
															if ___i == 14:
																# print(___data[-1])
																if not ___data:
																	continue
																for index_l, data_l in enumerate(___data):
																	if _platform == "win32":
																		if index_l == 7 and isinstance(data_l, list) and \
																				dicts["website"] == "":
																			dicts["website"] = data_l[0]
																		if index_l == 11 and isinstance(data_l, str) and \
																				dicts["company"] == "":
																			dicts["company"] = data_l
																		if index_l == 13 and isinstance(data_l,
																		                                list) and dicts[
																			"category"] == "":
																			dicts["category"] = data_l[0]
																		if index_l == 39 and isinstance(data_l,
																		                                str) and address == []:
																			dicts["address"] = data_l
																		if index_l == 178 and isinstance(data_l,
																		                                 list) and \
																				dicts["phone"] == "":
																			if len(data_l) == 1:
																				data_l_0 = data_l[0]
																				if data_l_0 and isinstance(data_l_0,
																				                           list):
																					dicts["phone"] = data_l_0[0]
																		if index_l == 183 and isinstance(data_l,
																		                                 list) and \
																				dicts["plus_code"] == "":
																			if len(data_l) == 3:
																				if len(data_l[-1]) == 4:
																					data_l_1 = data_l[-1]
																					if isinstance(data_l_1[-2], list):
																						dicts["plus_code"] = \
																							data_l_1[-2][0]
																		if index_l == 243 and isinstance(data_l,
																		                                 str) and len(
																			data_l) == 2:
																			return data_l
																	else:
																		if index_l == 11 and isinstance(data_l,
																		                                str) and category == []:
																			dicts["company"] = data_l
																		if index_l == 13 and category == []:
																			if data_l and len(data_l) == 1:
																				dicts["category"] = data_l[0]
																		if index_l == 183 and isinstance(data_l,
																		                                 list) and \
																				dicts["plus_code"] == "":
																			if len(data_l) == 3:
																				if len(data_l[-1]) == 4:
																					data_l_1 = data_l[-1]
																					if isinstance(data_l_1[-2], list):
																						dicts["plus_code"] = \
																							data_l_1[-2][0]
																		if data_l:
																			if isinstance(data_l,
																			              str) and data_l.isupper() and len(
																				data_l) == 2:
																				return data_l
																if ___data:
																	countryCode = ___data[-1]
																	return countryCode
		
		return None
	
	countryCode = parseWebCode(response)
	if countryCode and isinstance(countryCode, str) and len(countryCode) == 2:
		dicts["web_code"] = countryCode
	return dicts


def main(param):
	param["industry_code"] = param.get("industry_code", "")
	global driver
	try:
		response = searchGoogleMapCompany(driver, param)
		time.sleep(2)
		if isinstance(response, str):
			info = parseEnterDetailInfo(response)
			param.update(info)
			return param
		elif isinstance(response, list):
			data = score_main(response)
			if data:
				response = getDetailContent(driver, data)
				time.sleep(2)
				info = parseEnterDetailInfo(response)
				param.update(info)
				return param
	except Exception as e:
		print(f"main函数异常------->, {e}")
		return []
	finally:
		pass


if __name__ == '__main__':
	param = {'keyword': 'CÔNG TY TNHH INFINITE WEALTH LOGISTICS',
	         'product_name': 'PARTS SUITABLE FOR USE SOLELY OR PRINCIPALLY WITH THE MACHINERY OF HEADINGS 84.25 TO 84.30., PARTS FOR BORING OR SINKING MACHINERY OF SUBHEADING 8430.41 OR 8430.49',
	         'trade_date': '2026-03-09', 'related_hs_code': '8431430000', 'input_hs_code': '8431430000',
	         'country': '越南', 'country_code': '220', 'task_id': '584e6bce587da05e4ed391297a8981ab',
	         'task_date': '20260623', 'data_source': '特易海关数据'}
	main(param)
