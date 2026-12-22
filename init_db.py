# -*- coding: utf-8 -*-
"""
数据库初始化脚本：读取 sql/init.sql，自动建库、建表并写入测试数据。
运行方式：python init_db.py
"""
import os
import pymysql
import config

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SQL_FILE = os.path.join(BASE_DIR, "sql", "init.sql")


def main():
    with open(SQL_FILE, encoding="utf-8") as f:
        sql_text = f.read()

    # 按分号拆分语句，去掉纯注释行
    statements = []
    for raw in sql_text.split(";"):
        lines = [ln for ln in raw.splitlines() if not ln.strip().startswith("--")]
        stmt = "\n".join(lines).strip()
        if stmt:
            statements.append(stmt)

    conn = pymysql.connect(**config.DB_CONFIG, autocommit=True)
    try:
        with conn.cursor() as cur:
            for stmt in statements:
                cur.execute(stmt)
        print("数据库初始化完成：库 %s，共执行 %d 条语句。" % (config.DB_NAME, len(statements)))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
