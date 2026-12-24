# -*- coding: utf-8 -*-
# @Time : 2026/5/20 15:58


from . import user, pwd, host, port
from celery import Celery
hs_code_queue = Celery('hs_code_queue', broker='amqp://{}:{}@{}:{}/hs_code_queue'.format(user, pwd, host, port))


@hs_code_queue.task
def hs_code_queue_task(param):
	pass