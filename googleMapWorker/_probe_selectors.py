# -*- coding: utf-8 -*-
"""只读探针：验证谷歌地图结果页上，旧提取规则还能不能命中真实 DOM。不改业务代码。"""
import re
import time
from DrissionPage import ChromiumPage, ChromiumOptions

co = ChromiumOptions()
co.auto_port()
co.set_load_mode("none")
co.set_argument('--disable-extensions')
driver = ChromiumPage(co)

url = "https://www.google.com/maps/search/Drip%20coffee%20maker%20Turkey?gl=tr"
driver.get(url)
time.sleep(6)

html = driver.html
print("URL:", driver.url)
print("HTML长度:", len(html))

# 1) 结果列表容器是否存在（滚动定位用的就是类似结构）
try:
    feed = driver.run_js("return document.querySelectorAll('div[role=\\'feed\\']').length")
except Exception as e:
    feed = "ERR:{}".format(e)
print("div[role=feed] 数量:", feed)

# 2) 业务代码里的旧正则（google_map_search.py 原样）
old = re.findall('<a class=".*?aria-label="(.*?)".*?href="(.*?)"', html, re.S)
place_old = [o for o in old if len(o) == 2 and "place" in o[1]]
print("旧正则命中: {} 条 (含place: {} 条)".format(len(old), len(place_old)))

# 3) 新版结构 a.hfpxzc（谷歌地图 2023+ 的结果链接类名）
try:
    hf = driver.run_js("return document.querySelectorAll('a.hfpxzc').length")
except Exception as e:
    hf = "ERR:{}".format(e)
print("a.hfpxzc 数量:", hf)

# 4) 用新结构实际取前 3 家看看内容
try:
    sample = driver.run_js(
        "var out=[];"
        "document.querySelectorAll('a.hfpxzc').forEach(function(a,i){"
        "  if(i<3){ out.push((a.getAttribute('aria-label')||'')+' => '+a.href); }"
        "});"
        "return out.join('\\n');")
    print("新结构样例:\n", sample)
except Exception as e:
    print("新结构取样失败:", e)

# 5) 旧 XPath 还能不能定位（滚动用的）
try:
    ele = driver.ele("xpath://div[@role='main']/div/div", timeout=5)
    print("旧XPath定位:", "OK" if ele else "NoneElement(失效)")
except Exception as e:
    print("旧XPath定位: 异常", e)

driver.quit()
print("=== 探针结束 ===")
