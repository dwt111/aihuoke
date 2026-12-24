# -*- coding: utf-8 -*-
# @Time : 2023/2/6 11:06

import sys
import json
import httpx

from googletrans import Translator

from util import proxy_info


def google_translate(text, target_language='en'):
	count = 0
	while count <= 3:
		try:
			translator = Translator()
			translated_text = translator.translate(text, dest=target_language)
			return translated_text.text
		except Exception as e:
			print(e)
			count += 1
	return None


def google_translate_proxy(text, target_language='en'):
	try:
		translator = Translator()
		with httpx.Client(proxies=proxy_info.foreign_agency_proxy()) as http_client:
			translator.client = http_client
			translated_text = translator.translate(text, dest=target_language)
			return translated_text.text
	except Exception as e:
		print(e)
		return None
	

def google_translate_main(param):
	html = param.get("html")
	language = param.get("language", "en")
	table_name = param.get("table_name", "")
	partition = param.get("partition", "")
	project = param.get("project", "")
	overwrite_ = param.get("overwrite", False)
	overwrite = True if overwrite_ else False
	dicts = {
		"code": "",
		"data": "",
		"msg": "",
		"batch": "翻译",
		"html": html,
		"table_name": table_name,
		"partition": partition,
		"project": project,
		"overwrite": overwrite,
		"source": param.get("source", "")
	}
	# 调用翻译函数进行翻译
	# translated_text = google_translate(html)
	translated_text = google_translate_proxy(html, language)
	if translated_text:
		dicts["code"] = "200"
		dicts["data"] = translated_text
		dicts["msg"] = "translate succed"
		return dicts
	else:
		dicts["code"] = "400"
		dicts["data"] = translated_text
		dicts["msg"] = "网站返回结果出现异常"
		return dicts
	
	
if __name__ == '__main__':
	param = {
		"html": "I love you",
		"language": "zh-CN"
	}
	res = google_translate_main(param)
	print(res)

