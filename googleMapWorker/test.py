# -*- coding: utf-8 -*-
# @Time : 2026/8/29 10:49


dicts = {
	"index": 0,
	"data": 1111
}

index = dicts.get("index")

if index is not None:
	print(111)
else:
	print(222)