# -*- coding: utf-8 -*-
# @Time : 2026/5/20 15:58


import os
import sys

_platform = sys.platform

# 凭据通过环境变量注入，勿在代码中写明文
user = os.getenv("RABBITMQ_USER", "admin")
pwd = os.getenv("RABBITMQ_PWD", "")
port = "5672"

if _platform == "win32":
	host = os.getenv("RABBITMQ_HOST", "localhost")
elif _platform == "darwin":
	host = os.getenv("RABBITMQ_HOST", "localhost")
else:
	host = os.getenv("RABBITMQ_HOST", "localhost")
