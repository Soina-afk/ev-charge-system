# -*- coding: utf-8 -*-
"""一键启动脚本：检查依赖、检测数据库并按需初始化、自动打开浏览器并启动 Flask。"""
import os
import subprocess
import sys
import threading
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def ensure_deps():
    missing = []
    for mod in ("flask", "pymysql"):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        print("检测到缺少依赖：%s，正在自动安装..." % ", ".join(missing))
        req = os.path.join(BASE_DIR, "requirements.txt")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", req])


def _save_password(new_pw):
    cfg_path = os.path.join(BASE_DIR, "config.py")
    with open(cfg_path, encoding="utf-8") as f:
        text = f.read()
    import re
    updated = re.sub(
        r'("password"\s*:\s*)"[^"]*"',
        lambda m: m.group(1) + repr(new_pw).replace("'", '"'),
        text,
        count=1,
    )
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(updated)


def ensure_db():
    import pymysql
    import config

    print("正在连接 MySQL (%s:%s)..." % (config.DB_CONFIG["host"], config.DB_CONFIG["port"]))
    conn = None
    for attempt in range(3):
        try:
            conn = pymysql.connect(**config.DB_CONFIG, connect_timeout=4)
            break
        except pymysql.err.OperationalError as e:
            if e.args and e.args[0] == 1045 and attempt < 2:
                print("\n[提示] config.py 中的 MySQL root 密码与本机不一致。")
                new_pw = input("请输入你本机 MySQL 的 root 密码（输入后自动保存，直接回车退出）: ").strip()
                if not new_pw:
                    return False
                config.DB_CONFIG["password"] = new_pw
                continue
            print("\n[失败] 无法连接到 MySQL 数据库：%s" % e)
            print("请确认：")
            print("  1. 本机 MySQL 服务已启动（Windows 服务中启动 MySQL80）")
            print("  2. config.py 中的用户名和密码与本机 MySQL 一致")
            return False
        except Exception as e:
            print("\n[失败] 无法连接到 MySQL 数据库：%s" % e)
            return False

    if conn is None:
        return False

    if attempt > 0:
        _save_password(config.DB_CONFIG["password"])
        print("密码验证成功，已自动保存到 config.py！")

    try:
        with conn.cursor() as cur:
            cur.execute("SHOW DATABASES LIKE %s", (config.DB_NAME,))
            exists = cur.fetchone() is not None
            if exists:
                cur.execute(
                    "SELECT COUNT(*) FROM information_schema.tables "
                    "WHERE table_schema=%s AND table_name='sys_user'",
                    (config.DB_NAME,),
                )
                has_tables = cur.fetchone()[0] > 0
            else:
                has_tables = False
    finally:
        conn.close()

    if not has_tables:
        print("未检测到完整的 %s 数据库，正在自动执行初始化..." % config.DB_NAME)
        import init_db
        init_db.main()
    else:
        print("数据库连接正常：%s" % config.DB_NAME)
    return True


def open_browser_later(url, delay=1.8):
    def _open():
        time.sleep(delay)
        webbrowser.open(url)
    threading.Thread(target=_open, daemon=True).start()


def main():
    print("=" * 52)
    print("  新能源汽车充电服务管理系统 - 一键启动")
    print("=" * 52)

    ensure_deps()
    if not ensure_db():
        input("\n按回车键退出...")
        sys.exit(1)

    url = "http://127.0.0.1:5000"
    print("\n正在启动服务，浏览器将自动打开：%s" % url)
    print("关闭此窗口即可停止服务。\n")
    open_browser_later(url)

    import app as flask_app
    flask_app.app.run(host="0.0.0.0", port=5000, debug=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    except Exception as exc:
        print("\n启动出错：%s" % exc)
        input("\n按回车键退出...")
        sys.exit(1)
