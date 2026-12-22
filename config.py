# -*- coding: utf-8 -*-
# 数据库连接配置
# 若本机 MySQL 的 root 密码与此处不同，请只修改 PASSWORD 一项即可
DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "password": "YOUR_MYSQL_PASSWORD",
    "charset": "utf8mb4",
}

DB_NAME = "charge_db"

# Flask 会话密钥（用于加密登录会话 cookie）
SECRET_KEY = "charge-system-secret-key-2026"
