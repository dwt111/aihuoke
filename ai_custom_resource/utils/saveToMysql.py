import hashlib
import os
import threading
import time
import re

import pymysql
from dbutils.pooled_db import PooledDB
import concurrent.futures
from typing import List, Dict
from loguru import logger


class SaveMysqlOptimized(object):
	_instance_lock = threading.Lock()
	_pool = None
	_batch_size = 500  # 批量插入大小
	
	def __new__(cls):
		if not hasattr(cls, "_instance"):
			with cls._instance_lock:
				if not hasattr(cls, "_instance"):
					cls._instance = super().__new__(cls)
					cls._init_pool()
		return cls._instance
	
	@classmethod
	def _init_pool(cls):
		if cls._pool is None:
			cls._pool = PooledDB(
				creator=pymysql,
				mincached=5,
				maxcached=30,  # 增加连接池大小
				maxconnections=50,
				blocking=True,  # 连接池满时等待
				host=os.getenv("OCEANBASE_HOST", "localhost"),
				port=3306,
				user=os.getenv("OCEANBASE_USER", ""),
				passwd=os.getenv("OCEANBASE_PWD", ""),
				db="spider_data",
				charset="utf8mb4",  # 推荐使用utf8mb4
				ping=2
			)
	
	def get_conn(self):
		return self._pool.connection()
	
	def _process_item(self, item: Dict) -> Dict:
		"""处理单个item，计算md5"""
		keys = ["company"]
		vals = []
		for key in keys:
			value = item.get(key, "")
			if not value:
				value = ""
			vals.append(str(value))
		
		all_str = "".join(vals)
		item["md5Value"] = hashlib.md5(all_str.encode("utf-8")).hexdigest()
		
		# 处理布尔值
		for key, val in item.items():
			if val is True:
				item[key] = 1
			elif val is False:
				item[key] = 0
		
		return item
	
	def _generate_insert_sql(self, table_name: str, items: List[Dict]) -> tuple:
		"""生成批量插入SQL"""
		if not items:
			return None, None
		
		# 获取所有字段名
		first_item = items[0]
		key_list = []
		for key in first_item.keys():
			if key == "date":
				key_list.append('`date`')
			else:
				key_list.append(key)
		
		columns = ','.join(key_list)
		placeholders = ','.join(['%s'] * len(key_list))
		
		# 构建批量插入SQL
		insert_sql = f"""
			INSERT IGNORE INTO {table_name} ({columns})
			VALUES ({placeholders})
		"""
		# logger.info(insert_sql)
		# print(insert_sql)
		# print()
		# time.sleep(3)
		# 构建值列表
		values_list = []
		for item in items:
			values = []
			for key in key_list:
				if key == '`date`':
					values.append(item.get('date'))
				else:
					values.append(item.get(key.strip('`')))
			values_list.append(values)
		
		return insert_sql, values_list
	
	def save_google_map_data_batch(self, items: List[Dict]) -> int:
		"""批量保存商品数据"""
		table_name = "google_map_data"
		
		# 处理数据
		processed_items = []
		for item in items:
			processed_items.append(self._process_item(item))
		
		if not processed_items:
			return 0
		
		insert_sql, values_list = self._generate_insert_sql(table_name, processed_items)
		# print(insert_sql)
		# print(values_list)
		try:
			with self.get_conn() as conn:
				with conn.cursor() as cur:
					# 批量插入
					affected_rows = cur.executemany(insert_sql, values_list)
					conn.commit()
					return affected_rows
		except pymysql.err.IntegrityError:
			pass
		except Exception as e:
			logger.error(f"批量落库出现异常--->{e}")
		return 0
	
	def save_google_map_parallel(self, all_items: List[Dict], batch_size: int = None, max_workers: int = 10) -> None:
		"""并行批量保存数据"""
		if batch_size is None:
			batch_size = self._batch_size
		
		# 分批处理
		batches = []
		for i in range(0, len(all_items), batch_size):
			batch = all_items[i:i + batch_size]
			batches.append(batch)
		
		# 使用进程池（CPU密集型任务用进程池）
		# 如果是IO密集型，可以继续用线程池
		with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
			futures = []
			for batch in batches:
				future = executor.submit(self.save_google_map_data_batch, batch)
				futures.append(future)
			
			# 等待所有任务完成
			total_affected = 0
			for future in concurrent.futures.as_completed(futures):
				try:
					affected = future.result()
					total_affected += affected
				except Exception as e:
					logger.error(f"任务执行失败: {e}")
			
			logger.info(f"总共插入 {total_affected} 条数据")

	
if __name__ == "__main__":
	allData = [
		{
			"keyword": "BURKİNA MİNİNG COMPANY SA",
			"product_name": "",
			"trade_date": "2023-07-18",
			"related_hs_code": "40151900",
			"input_hs_code": "40151900",
			"country": "布基纳法索",
			"country_code": "31",
			"task_id": "111111111111",
			"task_date": "20260521",
			"data_source": "特易海关数据",
			"industry_code": "",
			"address": "01 BP 2886 Ouaga 01, Ouagadougou, 布基纳法索 ",
			"phone": "+226 25 37 56 03 ",
			"category": "企业办公场所",
			"website": "http://www.bmsbf.com/",
			"plus_code": "8F9X+3H 瓦加杜古 布基纳法索",
			"company": "Burkina Mining Services",
			"data_type": "1",
			"web_code": "1"
		}
	]
	save_optimized = SaveMysqlOptimized()
	save_optimized.save_google_map_parallel(allData, batch_size=20, max_workers=4)