# -*- coding: utf-8 -*-
# @Time : 2026/3/5 15:08
# @Author: Eamor

import os
import re
import sys
import json
import time
import requests
import datetime
import pandas as pd
from lxml import etree, html

_platform = sys.platform


def getDataContent(page):
	pass


def parseDataContent(response):
	'''
    re.sub('<[^>]+>', "", val)
	text = html.tostring(div, encoding='unicode')
	divList = html_.xpath("//div[starts-with(@id, 'pagetwo')]")
	'''
	if isinstance(response, str):
		response = json.loads(response)


def getDetailContent(info):
	pass


def parseDetailContent(response, info):
	pass


def main():
	resList = []
	for page in range(0, 1):
		print("当前是第 {} 页".format(page))
		response = getDataContent(page)
		data = parseDataContent(response)
		print("当前的数据是 {}".format(json.dumps(data, ensure_ascii=False)))
		print("----------" * 9)
		resList += data
	
	dataList = []
	for data_index, info in enumerate(resList):
		print("当前是第 {} 条, 共 {} 条".format(data_index, len(resList)))
		content = getDetailContent(info)
		res = parseDetailContent(content, info)
		print("当前的数据是 {}".format(json.dumps(res, ensure_ascii=False)))
		print("**********" * 9)
		dataList.append(res)
	
	df = pd.DataFrame(dataList)
	current_dir_path = os.getcwd()
	current_dir_name = os.path.basename(current_dir_path)
	df.to_excel("{}.xlsx".format(current_dir_name))


if __name__ == '__main__':
	main()
