# -*- coding: utf-8 -*-
# @Time : 2023/2/6 11:06


import json
import os
import time
import threading
import requests
from datetime import datetime
from loguru import logger
from . import user, pwd, host, port
from celery import Celery
# from util.empty_callback import callback_empty
from spiders.googleMapSearch.google_map_search import main, search_product_country
from spiders.googleMapSearch.supplier_search import select_hscode, MAX_ROWS
from util import combo_record

# 单个 hs_code + 国家 已入库可用条数不足 MAX_ROWS 时，忽略组合「已补过」缓存强制重爬，
# 避免 DONE 永久挡住重试、页面一直拿不到足够数据

# 香港抓取微服务：设置 GEO_SCRAPE_URL 后，谷歌补充支持「本地限速 + 香港兜底」；
# 留空则仍用本地浏览器抓取（不限速、不兜底），保持向后兼容。
GEO_SCRAPE_URL = (os.getenv("GEO_SCRAPE_URL") or "").strip()
GEO_SCRAPE_TOKEN = (os.getenv("GEO_SCRAPE_TOKEN") or "").strip()
GEO_SCRAPE_TIMEOUT = int(os.getenv("GEO_SCRAPE_TIMEOUT") or "300")

# 任务级谷歌限速：谷歌补充这一步每分钟(默认)只放行 1 个任务；放行的任务先走本地，
# 本地异常/空结果时再走香港兜底（配了 GEO_SCRAPE_URL 时）。冷却期内来的任务整体跳过，
# 避免本地/香港被谷歌当成高频爬访问而封。
GOOGLE_MIN_INTERVAL = float(os.getenv("GOOGLE_MIN_INTERVAL") or "60")
_google_task_lock = threading.Lock()
_google_task_last_ts = 0.0


def _google_task_allowed():
    """任务级闸门（只查询不占用）：距上次谷歌补充结束 >= GOOGLE_MIN_INTERVAL 才允许下一个任务。"""
    with _google_task_lock:
        return time.time() - _google_task_last_ts >= GOOGLE_MIN_INTERVAL


def _google_task_touch():
    """真正占用限速窗口：只有确定要发起谷歌抓取时才调用，避免被跳过的组合白烧窗口。"""
    global _google_task_last_ts
    with _google_task_lock:
        _google_task_last_ts = time.time()

hs_code_queue = Celery('hs_code_queue', broker='amqp://{}:{}@{}:{}/hs_code_queue'.format(user, pwd, host, port))
save_data_queue = Celery('save_data_queue', broker='amqp://{}:{}@{}:{}/save_data'.format(user, pwd, host, port))


def callback_empty(payload):
    # payload = {
    #     "task_id": task_id,
    #     "status": "empty",
    # }
    headers = {
        "Content-Type": "application/json"
    }
    # url = "http://{}:5555/hscode/task/notify".format("10.10.54.64")
    url = "http://{}:5555/hscode/task/notify".format(host)
    print(url)
    response = requests.post(url, data=json.dumps(payload), headers=headers)
    print(response)
    print(response.text)


def country_zh_from_data(allData):
    """从特易返回的第一条数据里取国家中文名，兜底返回空串。"""
    if allData:
        return allData[0].get("country", "")
    return ""


def _remote_google_rows(param, limit):
    """从香港抓取微服务取数。失败/超时会记录并返回空（交给调用方判重试）。"""
    payload = dict(param)
    payload["limit"] = limit
    headers = {"Content-Type": "application/json"}
    if GEO_SCRAPE_TOKEN:
        headers["X-Token"] = GEO_SCRAPE_TOKEN
    url = GEO_SCRAPE_URL.rstrip("/") + "/scrape"
    try:
        resp = requests.post(url, data=json.dumps(payload), headers=headers,
                             timeout=GEO_SCRAPE_TIMEOUT)
        resp.raise_for_status()
        return (resp.json() or {}).get("rows", []) or []
    except Exception as e:
        logger.error("香港谷歌抓取异常--->{}".format(e))
        return []


def _fetch_google_rows(param, limit):
    """谷歌补充取数：本地优先，配了 GEO_SCRAPE_URL 时本地异常/空结果自动走香港兜底。

    任务级限速由调用方(_try_google_supplement)统一控制，这里只管「本地→香港」两级。
    两种方式返回结构一致（list[dict]），调用方无需区分。
    """
    try:
        local = search_product_country(param, limit=limit) or []
    except Exception as e:
        logger.error("本地谷歌抓取异常--->{}".format(e))
        local = []
    if local:
        return local
    # 本地没出结果（异常/空）：有香港就兜底，否则本地空结果原样返回
    if GEO_SCRAPE_URL:
        logger.info("本地未出结果，走香港兜底: {}".format(param.get("productMixInfo", "")))
        return _remote_google_rows(param, limit)
    return local


def _try_google_supplement(param, productMixInfo, country_zh, limit=MAX_ROWS):
    """特易不足 MAX_ROWS 条时，用 商品名+国家 调谷歌地图补充，并将结果直接入库。

    limit 是**剩余额度**（MAX_ROWS - 特易条数），保证单任务总条数不超过 MAX_ROWS。
    每个「productMixInfo + 国家」组合通过 combo_record 抢占，只补充一次：
    - 命中缓存(1) / 他人抓取中(4未超时) → 跳过
    - 抢占成功 → 调 search_product_country, 行直接走 save_data_queue 入库
    """
    if limit <= 0:
        logger.info("已达总条数上限{}，不补谷歌: {}".format(MAX_ROWS, productMixInfo))
        return
    # 任务级限速：谷歌补充这一步每分钟只放行 1 个任务，冷却期内直接跳过（不消费任何爬取通道）
    if not _google_task_allowed():
        logger.info("谷歌补充限速(1个/{}s)冷却中，跳过: {} | {}".format(
            int(GOOGLE_MIN_INTERVAL), productMixInfo, country_zh))
        return
    country_code = str(param.get("country_id", "") or "")
    # 缓存里 country 可能被写成数字国家码（如 "96"），这种脏值不能拿来当组合键
    if country_zh and str(country_zh).strip().isdigit():
        country_zh = ""
    if not country_zh:
        country_zh = combo_record.get_country_zh(country_code)
    if not country_zh:
        country_zh = productMixInfo  # 兜底，组合键不为空

    # 该 hs_code + 国家 已入库可用条数不足 MAX_ROWS：忽略「已补过」缓存强制重爬
    hs_code = param.get("input_hs_code") or param.get("hs_code") or ""
    try:
        existing = combo_record.count_available(hs_code, country_code)
    except Exception as e:
        logger.error("统计已入库条数失败--->{}".format(e))
        existing = 0
    force = existing < MAX_ROWS
    if force:
        logger.info("已入库{}条(<{}), 忽略缓存强制重爬: {} | {}".format(
            existing, MAX_ROWS, productMixInfo, country_zh))

    try:
        if not combo_record.try_acquire(productMixInfo, country_zh, country_code, force=force):
            logger.info("组合已补充/正在补充，跳过谷歌: {} | {}".format(productMixInfo, country_zh))
            return
    except Exception as e:
        logger.error("组合抢占失败--->{}".format(e))
        return

    try:
        _google_task_touch()
        grep = dict(param)
        grep["productMixInfo"] = productMixInfo
        grep["country"] = country_zh
        grep["country_code"] = country_code
        rows = _fetch_google_rows(grep, limit=limit)
        if rows:
            for row in rows:
                res = save_data_queue_task.delay(row)
                logger.info("已投递入库消息 id={} company={}".format(res.id, row.get("company")))
            combo_record.mark_status(productMixInfo, country_zh, country_code, combo_record.STATUS_DONE)
            logger.info("谷歌补充完成: {} | {} 共{}家".format(productMixInfo, country_zh, len(rows)))
        else:
            # 一条都没抓到：绝不能标记「已补充」，否则同组合永远跳过、再也不重试
            combo_record.mark_status(productMixInfo, country_zh, country_code, combo_record.STATUS_FAIL)
            logger.warning("谷歌补充0条，不标记已补充(下次可重试): {} | {}".format(productMixInfo, country_zh))
    except Exception as e:
        logger.error("谷歌补充异常--->{}".format(e))
        combo_record.mark_status(productMixInfo, country_zh, country_code, combo_record.STATUS_FAIL)


@hs_code_queue.task
def hs_code_queue_task(param):
    """队列入口：任务异常时回调 API 清掉 pending 缓存，避免缓存被失败任务毒化。"""
    try:
        return _hs_code_queue_impl(param)
    except Exception as e:
        logger.error("任务异常，回调清缓存: {} -> {}".format(param, e))
        try:
            callback_empty({"task_id": param.get("task_id", ""), "status": "end", "code": 500})
        except Exception as e2:
            logger.error("异常回调失败: {}".format(e2))
        raise


def _hs_code_queue_impl(param):
    logger.info("这是参数---->{}， {}".format(param, len(param.keys())))
    # 消息来自队列，可能被外部接口原样转发：先校验必需字段，
    # 缺字段直接丢弃并记录，避免整个 task 抛 KeyError
    task_id = param.get("task_id")
    if not task_id:
        logger.error("消息缺少 task_id，已丢弃: {}".format(param))
        return
    # task_date 缺失时兜底为当天（部分调用方不传该字段）
    param.setdefault("task_date", datetime.now().strftime("%Y%m%d"))
    payload = {
        "task_id": task_id,
        "status": "",
        "code": ""
    }
    # user_id = param.get("user_id")
    index = param.get("index")
    if index is not None:
        end_flag = param["index"]
        response = main(param)
        if response:
            print(json.dumps(response, ensure_ascii=False, indent=4))
            if "index" in response.keys():
                response.pop("index")
            save_data_queue_task.delay(response)
        if end_flag == "end":
            payload["status"] = "completed"
            payload["code"] = 200
            callback_empty(payload)
    else:
    # if len(param.keys()) in [4, 5, 6, 7] or user_id:
        if not param.get("hs_code") or not param.get("country_id"):
            logger.error("消息缺少 hs_code/country_id，已丢弃: {}".format(param))
            return
        # 根据条件查询特易
        response = select_hscode(param)
        status = response.get("status") if isinstance(response, dict) else None
        allData = response.get("data") if isinstance(response, dict) else None
        if not isinstance(allData, list):
            allData = []
        teyi_count = len(allData)
        # DB 缓存命中标记：数据已在库，无需再走格兰德，也不该再重复跑谷歌
        from_cache = bool(response.get("from_cache")) if isinstance(response, dict) else False
        # 兼容两种写法：老调用方传 productMixInfo，前端传 product_mix_info
        productMixInfo = (param.get("productMixInfo") or param.get("product_mix_info")
                          or param.get("keyword"))

        # 缓存命中且条数已达上限：库里数据完整，跳过谷歌补充与逐条详情抓取，直接回显完成
        if from_cache and teyi_count >= MAX_ROWS:
            logger.info("DB缓存命中{}条(已满)，跳过谷歌: {} | {}".format(
                teyi_count, productMixInfo, param.get("task_id")))
            payload["status"] = "completed"
            payload["code"] = 200
            callback_empty(payload)
            return

        # 单个任务**总**条数上限 MAX_ROWS（特易 + 谷歌合计，不是各算各的）：
        # 特易已满 MAX_ROWS 就到此为止；没满则按剩余额度补谷歌
        if productMixInfo and teyi_count < MAX_ROWS:
            _try_google_supplement(param, productMixInfo, country_zh_from_data(allData),
                                   limit=MAX_ROWS - teyi_count)
        else:
            logger.info("不补谷歌: 特易{}条, 商品名{}".format(
                teyi_count, "有" if productMixInfo else "无"))

        if status == 200:
                if from_cache:
                    # 缓存命中的数据已经在库(含联系方式)：绝不能再逐条投回 hs_code_queue
                    # 让 main() 开浏览器重抓详情——单并发 worker 会被同一批数据反复占满队列。
                    # 谷歌补充已在上面按 remaining 额度尝试过，这里直接标记完成即可。
                    logger.info("DB缓存命中{}条，跳过重复详情抓取: {} | {}".format(
                        teyi_count, productMixInfo, task_id))
                    payload["status"] = "completed"
                    payload["code"] = 200
                    callback_empty(payload)
                elif allData:
                    for index, data in enumerate(allData):
                        if index == len(allData) - 1:
                            data["index"] = "end"
                        else:
                            data["index"] = index
                        hs_code_queue_task.delay(data)
                        logger.info("这是 返回的结果 \n {}".format(json.dumps(response, ensure_ascii=False, indent=4)))
                else:
                    logger.info("查询条件没有数据---> {}".format(task_id))
                    if productMixInfo:
                        # 特易无数据但带了商品混品信息：已触发谷歌补充(可能已入库)，
                        # 回调标记为已完成，让前端去查DB(score>=0.7)取谷歌补充数据；没有则前端自然得204
                        payload["status"] = "completed"
                        payload["code"] = 200
                    else:
                        payload["status"] = "completed"
                        payload["code"] = 204
                    callback_empty(payload)
        elif status == 500:
                # 查询特易时候异常, 没有查到数据， 可以重新提交
                payload["status"] = "end"
                payload["code"] = 500
                callback_empty(payload)
        else:
            payload["status"] = "end"
            payload["code"] = 500
            # 查询特易时候异常, 没有查到数据， 可以重新提交
            callback_empty(payload)
    # else:
    #     end_flag = param["index"]
    #     response = main(param)
    #     if response:
    #         print(json.dumps(response, ensure_ascii=False, indent=4))
    #         if "index" in response.keys():
    #             response.pop("index")
    #         save_data_queue_task.delay(response)
    #     if end_flag == "end":
    #         payload["status"] = "completed"
    #         payload["code"] = 200
    #         callback_empty(payload)


@save_data_queue.task
def save_data_queue_task(param):
    pass
