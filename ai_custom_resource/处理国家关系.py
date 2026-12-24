# -*- coding: utf-8 -*-
# @Time : 2026/5/20 16:37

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



with open("国家id对应关系数据.json", "r", encoding="utf8")as f:
	dataList = json.loads(f.read())
	

dicts = {}
for data in dataList:
	name = data["name"]
	enName = data["enName"]
	country_id = data["country_id"]
	dicts[country_id] = {
		"country_zh": name,
		"country_en": enName
	}

with open("country_id.json", "w", encoding="utf8")as f:
	f.write(json.dumps(dicts, ensure_ascii=False, indent=4))