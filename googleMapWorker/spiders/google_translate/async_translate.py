# -*- coding: utf-8 -*-
# @Time : 2023/2/6 11:06


import sys
import json

_platform = sys.platform

import re
import requests
import random
from urllib.parse import quote

entry = 'http://{}:{}@proxy.ipidea.io:2336'.format("eamor_test-zone-custom", "qq123456")

proxy = {
        'http': entry,
        'https': entry,
}


uaList = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows; U; Windows NT 6.1; en-us) AppleWebKit/534.50 (KHTML, like Gecko) Version/5.1 Safari/534.50',
    'Mozilla/5.0 (compatible; MSIE 9.0; Windows NT 6.1; Trident/5.0',
    'Mozilla/4.0 (compatible; MSIE 8.0; Windows NT 6.0; Trident/4.0)',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.6; rv:2.0.1) Gecko/20100101 Firefox/4.0.1',
    'Opera/9.80 (Macintosh; Intel Mac OS X 10.6.8; U; en) Presto/2.8.131 Version/11.11',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_7_0) AppleWebKit/535.11 (KHTML, like Gecko) Chrome/17.0.963.56 Safari/535.11',
    'Mozilla/4.0 (compatible; MSIE 7.0; Windows NT 5.1; TencentTraveler 4.0)',
    'Mozilla/4.0 (compatible; MSIE 7.0; Windows NT 5.1; Trident/4.0; SE 2.X MetaSr 1.0; SE 2.X MetaSr 1.0; .NET CLR 2.0.50727; SE 2.X MetaSr 1.0)',
    'Mozilla/4.0 (compatible; MSIE 7.0; Windows NT 5.1; 360SE)',
    'Mozilla/4.0 (compatible; MSIE 7.0; Windows NT 5.1; Avant Browser)',
    'Mozilla/4.0 (compatible; MSIE 7.0; Windows NT 5.1)'
]

async def gethtml():
    url = "https://cn.bing.com/translator"

    payload = {}
    headers = {
        'authority': 'cn.bing.com',
        'accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.9',
        'accept-language': 'en',
        'cache-control': 'no-cache',
        'pragma': 'no-cache',
        'sec-ch-ua': '"Chromium";v="104", " Not A;Brand";v="99", "Google Chrome";v="104"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': '"macOS"',
        'sec-fetch-dest': 'document',
        'sec-fetch-mode': 'navigate',
        'sec-fetch-site': 'none',
        'sec-fetch-user': '?1',
        'upgrade-insecure-requests': '1',
        'user-agent': random.choice(uaList)
        # 'user-agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36',
        # 'Cookie': 'MUID=36413C44C885603800E92803C9E36145; MUIDB=36413C44C885603800E92803C9E36145; _EDGE_S=F=1&SID=108907427206681517851305736069B8; _EDGE_V=1; SRCHD=AF=NOFORM; SRCHUID=V=2&GUID=6F1B7BA250F145C686755DC74ED421B1&dmnchg=1; _SS=SID=108907427206681517851305736069B8; btstkn=g%252BczSfm5WLgViXV7ciXVHnYXGozQLIRZ85klOO4ondkGQ5DCBk0hLCWnAPFb42EJENpzRSHqAmygKOCliU4e50jjvaWXyi2PrOpos2IP6wc%253D; _TTSS_IN=isADRU=1&hist=WyJlbiIsImF1dG8tZGV0ZWN0Il0=; SRCHUSR=DOB=20240319&T=1710831481000&TPC=1710818247000; SRCHHPGUSR=SRCHLANG=en&PV=12.2.1&HV=1710831483&WTS=63846428281; ipv6=hit=1710835083610&t=4; _tarLang=default=lzh; _TTSS_OUT=hist=WyJlbiIsImx6aCJd'
    }

    # response = requests.request("GET", url, headers=headers, data=payload, proxies=proxy)
    response = requests.request("GET", url, headers=headers, data=payload)
    response.encoding = response.apparent_encoding
    return response.text


async def parsePara(response):
    params_AbusePreventionHelper = re.findall('var params_AbusePreventionHelper = (.*?);', response, re.S)
    token = ""
    ts = ""
    if params_AbusePreventionHelper:
        token_ = params_AbusePreventionHelper[0]

        try:
            token = json.loads(token_)[1]
            ts = json.loads(token_)[0]
        except:
            token = ""

    IG = re.findall(',IG:"[0-9A-Z]+"', response, re.S)
    IG_ = ""
    if IG:
        IG_ = IG[0].replace(',IG:"', "").replace('"', "")
    return {
        "token": token,
        "IG": IG_,
        "ts": ts
    }


async def translate(param, text, language):
    url = "https://cn.bing.com/ttranslatev3?isVertical=1&&IG={}&IID=translator.5026".format(param["IG"])

    # if language:
    #     payload = 'fromLang={}&to=en&token={}&key={}&text={}&tryFetchingGenderDebiasedTranslations=true'.format(
    #         language, param["token"], param["ts"], quote(text))
    # else:
    #     payload = 'fromLang=auto-detect&to=en&token={}&key={}&text={}&tryFetchingGenderDebiasedTranslations=true'.format(
    #         param["token"], param["ts"], quote(text))
    payload = 'fromLang=auto-detect&to=en&token={}&key={}&text={}&tryFetchingGenderDebiasedTranslations=true'.format(
        param["token"], param["ts"], quote(text))
    headers = {
        'authority': 'cn.bing.com',
        'accept': '*/*',
        'accept-language': 'en,zh-CN;q=0.9,zh;q=0.8',
        'cache-control': 'no-cache',
        'content-type': 'application/x-www-form-urlencoded',
        'origin': 'https://cn.bing.com',
        'pragma': 'no-cache',
        'referer': 'https://cn.bing.com/translator',
        'sec-ch-ua': '"Chromium";v="104", " Not A;Brand";v="99", "Google Chrome";v="104"',
        'sec-ch-ua-arch': '"x86"',
        'sec-ch-ua-bitness': '"64"',
        'sec-ch-ua-full-version': '"104.0.5112.101"',
        'sec-ch-ua-full-version-list': '"Chromium";v="104.0.5112.101", " Not A;Brand";v="99.0.0.0", "Google Chrome";v="104.0.5112.101"',
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-model': '',
        'sec-ch-ua-platform': '"macOS"',
        'sec-ch-ua-platform-version': '"12.2.1"',
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'user-agent': random.choice(uaList)
        # 'user-agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36',
        # 'Cookie': 'MUID=1A00F856D59D6B601204EB26D4DE6A19; SNRHOP=I=&TS=; SRCHD=AF=NOFORM; SRCHHPGUSR=SRCHLANG=en&PV=12.2.1; SRCHUID=V=2&GUID=F2475D11D9F047E0B0FB9DB2BD231ADE&dmnchg=1; SRCHUSR=DOB=20230817; _EDGE_S=SID=0D73B390446E6D8A061FA7D745246C00; _EDGE_V=1; _SS=SID=0D73B390446E6D8A061FA7D745246C00; btstkn=g%252BczSfm5WLgViXV7ciXVHnYXGozQLIRZ85klOO4ondnXsmilD207LT40lokd2Pd4E%252BfoyffMjsaZZuu3J6lS4w9XUT2EkoYqzFKapPEYd70%253D; MUIDB=1A00F856D59D6B601204EB26D4DE6A19'
    }

    # response = requests.request("POST", url, headers=headers, data=payload, proxies=proxy)
    response = requests.request("POST", url, headers=headers, data=payload)
    response.encoding = response.apparent_encoding
    return response.text


async def parseTranslateResponse(response):
    dicts = {
        "code": "",
        "data": "",
        "msg": ""
    }
    error_dict = {
        "code": "405",
        "data": "",
        "msg": "Unsupported language or engine"
    }
    if isinstance(response, str):
        response = json.loads(response)
    if response:
        # print("response---{}".format(response))
        if isinstance(response, dict):
            code = response.get("code")
            if "ShowCaptcha" in response.keys():
                dicts["code"] = "401"
                dicts["data"] = ""
                dicts["msg"] = "出现验证码"
                return json.dumps(dicts, ensure_ascii=False)
            elif str(code) == "405":
                dicts["code"] = "405"
                dicts["data"] = ""
                dicts["msg"] = "Unsupported language or engine"
                return json.dumps(dicts, ensure_ascii=False)

            else:
                status_code = response.get("statusCode")
                if str(status_code) == "205":
                    dicts["code"] = "205"
                    dicts["data"] = ""
                    dicts["msg"] = "网站返回结果出现异常205"
                    return json.dumps(dicts, ensure_ascii=False)
                elif str(status_code) == "400":
                    dicts["code"] = "400"
                    dicts["data"] = ""
                    dicts["msg"] = "网站返回结果出现异常"
                    return json.dumps(dicts, ensure_ascii=False)
                else:
                    print("出现了其他情况, {}".format(json.dumps(response)))
        elif isinstance(response, list):
            response_ = response[0]
            translations = response_.get("translations", "")
            if translations:
                if isinstance(translations, list):
                    translations_ = translations[0]
                    text = translations_.get("text", "")
                    if text:
                        dicts["code"] = "200"
                        dicts["data"] = text
                        dicts["msg"] = "translate succed"
                        return json.dumps(dicts, ensure_ascii=False)
            return json.dumps(error_dict, ensure_ascii=False)
        else:
            print("出现了其他情况1111111, {}".format(json.dumps(response)))
    # return json.dumps(error_dict, ensure_ascii=False)


import py3langid as langid


async def bingTranslateMain(param):
    html = param.get("html")
    language = langid.classify(html)[0]
    if language == "zh":
        language = "zh-Hans"
    print("这是参数-----{}".format(json.dumps(param, ensure_ascii=False)))

    text = await gethtml()
    print(text)
    param = await parsePara(text)
    response = await translate(param, html, language)
    result = await parseTranslateResponse(response)
    print('result---{}'.format(result))
    return result

