# -*- coding: utf-8 -*-
"""数据库连接工具：统一创建 pymysql 连接，返回字典游标"""
import pymysql
import config


def get_conn(db_name=config.DB_NAME):
    cfg = dict(config.DB_CONFIG)
    if db_name:
        cfg["database"] = db_name
    return pymysql.connect(**cfg, cursorclass=pymysql.cursors.DictCursor)
