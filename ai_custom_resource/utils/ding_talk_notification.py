# -*- coding: utf-8 -*-
# @Time : 2026/3/5 15:26
# @Author: Eamor


import json
import requests
import time
import hmac
import hashlib
import base64
import urllib.parse


def ding_talk_sign():
	timestamp = str(round(time.time() * 1000))
	secret = 'YOUR_DINGTALK_SECRET'
	secret_enc = secret.encode('utf-8')
	string_to_sign = '{}\n{}'.format(timestamp, secret)
	string_to_sign_enc = string_to_sign.encode('utf-8')
	hmac_code = hmac.new(secret_enc, string_to_sign_enc, digestmod=hashlib.sha256).digest()
	sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
	return timestamp, sign


def ding_talk_ding(timestamp, sign, param, at_mobiles=None, at_all=None):
	access_token = "YOUR_DINGTALK_ACCESS_TOKEN"
	headers = {'Content-Type': 'application/json'}
	webhook_api = "https://oapi.dingtalk.com/robot/send?access_token={}&timestamp={}&sign={}"\
		.format(access_token, timestamp, sign)
	param["ding"] = "接收供应商AI客资挖掘的请求, 请及时处理～"
	payload = {
		"msgtype": "text",
		"text": {
			"content": param
		},
		"at": {
			"atMobiles": at_mobiles or [],
			"isAtAll": at_all
		}
	}
	response = requests.post(webhook_api, headers=headers, data=json.dumps(payload))
	response_ = json.loads(response.text)
	errmsg = response_["errmsg"]
	return errmsg
