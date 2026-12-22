# -*- coding: utf-8 -*-
"""
新能源汽车充电服务管理系统  Flask 后端
运行方式：python app.py ，默认端口 5000
"""
import csv
import hashlib
import hmac
import io
import random
import re
import time
from datetime import datetime, date, timedelta
from decimal import Decimal
from functools import wraps

from flask import Flask, Response, jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash
import pymysql

import config
import db

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=6),
)

VALID_STATION_STATUS = ("营业", "维护")
VALID_PILE_TYPES = ("直流快充", "交流慢充")
VALID_PILE_STATUS = ("空闲", "占用", "故障", "维护")
VALID_ORDER_STATUS = ("充电中", "未支付", "已支付", "已退款")
VALID_PAY_METHODS = ("微信", "支付宝", "余额")

# 登录防爆破记录：username -> [fail_count, lock_until_ts]
_LOGIN_FAILS = {}
MAX_LOGIN_FAILS = 5
LOCK_SECONDS = 300


def get_json():
    """安全读取 JSON 请求体，避免空请求或格式错误触发 400/500"""
    data = request.get_json(force=True, silent=True)
    return data if isinstance(data, dict) else {}


@app.errorhandler(pymysql.err.IntegrityError)
def handle_integrity_error(err):
    if request.path.startswith("/api/"):
        return fail("数据冲突或约束校验失败，请检查输入信息", code=409)
    raise err


@app.errorhandler(pymysql.err.OperationalError)
def handle_db_error(err):
    if request.path.startswith("/api/"):
        return fail("数据库连接异常，请确认 MySQL 服务已启动且 config.py 配置正确", code=500)
    raise err


# ------------------------- 通用工具 -------------------------

def hash_pw(raw):
    """使用加盐 PBKDF2-SHA256 哈希密码（长度 ~102，兼容 VARCHAR(128)）"""
    return generate_password_hash(raw, method="pbkdf2:sha256:600000")


def verify_pw(stored, raw):
    """校验密码：兼容旧版 SHA256 与新版加盐 PBKDF2-SHA256"""
    if not stored or not raw:
        return False
    if stored.startswith("pbkdf2:"):
        return check_password_hash(stored, raw)
    legacy = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return hmac.compare_digest(stored, legacy)


def get_tou_period(dt=None):
    """中国常见分时电价时段（峰/平/谷）"""
    if dt is None:
        dt = datetime.now()
    hour = dt.hour
    if 0 <= hour < 8:
        return "谷时", "00:00-08:00"
    if (12 <= hour < 14) or (18 <= hour < 22):
        return "峰时", "12:00-14:00 / 18:00-22:00"
    return "平时", "08:00-12:00 / 14:00-18:00 / 22:00-24:00"


def calc_tou_unit_price(pile_price, pile_type="直流快充", dt=None):
    """结合充电桩基准电价与峰平谷时段拆分电费与服务费"""
    period, period_range = get_tou_period(dt)
    base = max(0.0, float(pile_price or 0))
    if period == "谷时":
        elec = 0.38
        svc_factor = 0.85
    elif period == "峰时":
        elec = 1.02
        svc_factor = 1.15
    else:
        elec = 0.68
        svc_factor = 1.00
    base_svc = 0.40 if pile_type == "直流快充" else 0.28
    adj = max(0.6, min(1.6, base / 1.10)) if base > 0 else 1.0
    service = round(base_svc * svc_factor * adj, 2)
    elec = round(elec, 2)
    return {
        "period": period,
        "period_range": period_range,
        "elec_price": elec,
        "service_price": service,
        "total_price": round(elec + service, 2),
    }


def query_all(sql, args=()):
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()
    finally:
        conn.close()


def query_one(sql, args=()):
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()
    finally:
        conn.close()


def execute(sql, args=(), last_id=False):
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            conn.commit()
            return cur.lastrowid if last_id else cur.rowcount
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def jsonable(obj):
    """把 pymysql 返回的 Decimal / datetime / date / timedelta 转为 JSON 可序列化类型"""
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, datetime):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, date):
        return obj.strftime("%Y-%m-%d")
    if isinstance(obj, timedelta):
        return str(obj)
    if isinstance(obj, dict):
        return {k: jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [jsonable(x) for x in obj]
    return obj


def ok(data=None, msg="操作成功"):
    return jsonify(code=0, msg=msg, data=jsonable(data))


def fail(msg, code=1):
    return jsonify(code=code, msg=msg), 200


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return jsonify(code=401, msg="未登录，请先登录"), 401
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if session.get("role") != "admin":
            return jsonify(code=403, msg="仅管理员可操作"), 403
        return fn(*args, **kwargs)
    return wrapper


def page_required(fn):
    """页面路由专用：未登录重定向到登录页"""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect("/login")
        return fn(*args, **kwargs)
    return wrapper


@app.context_processor
def inject_user():
    return {"me": {
        "user_id": session.get("user_id"),
        "username": session.get("username"),
        "real_name": session.get("real_name"),
        "role": session.get("role"),
    }}


# ------------------------- 页面路由 -------------------------

@app.route("/")
def index():
    if "user_id" in session:
        return redirect("/dashboard")
    return redirect("/login")


@app.route("/login")
def login_page():
    if "user_id" in session:
        return redirect("/dashboard")
    return render_template("login.html")


@app.route("/register")
def register_page():
    return render_template("register.html")


@app.route("/dashboard")
@page_required
def dashboard_page():
    return render_template("dashboard.html")


@app.route("/me")
@page_required
def me_page():
    return render_template("me.html")


@app.route("/stations")
@page_required
def stations_page():
    return render_template("stations.html")


@app.route("/piles")
@page_required
def piles_page():
    return render_template("piles.html")


@app.route("/orders")
@page_required
def orders_page():
    return render_template("orders.html")


@app.route("/payments")
@page_required
def payments_page():
    return render_template("payments.html")


@app.route("/faults")
@page_required
def faults_page():
    return render_template("faults.html")


@app.route("/users")
@page_required
def users_page():
    if session.get("role") != "admin":
        return redirect("/dashboard")
    return render_template("users.html")


# ------------------------- 认证接口 -------------------------

@app.route("/api/register", methods=["POST"])
def api_register():
    body = get_json()
    username = (body.get("username") or "").strip()
    password = (body.get("password") or "").strip()
    real_name = (body.get("real_name") or "").strip()
    phone = (body.get("phone") or "").strip()

    if not username or not password or not real_name or not phone:
        return fail("用户名、密码、姓名、手机号均不能为空")
    if len(username) < 3:
        return fail("用户名长度不能少于 3 位")
    if len(password) < 6:
        return fail("密码长度不能少于 6 位")
    if not re.match(r"^1[3-9][0-9]{9}$", phone):
        return fail("手机号格式不正确")

    dup = query_one("SELECT user_id FROM sys_user WHERE username=%s OR phone=%s",
                    (username, phone))
    if dup:
        return fail("用户名或手机号已被注册")

    execute(
        "INSERT INTO sys_user (username, password, real_name, phone, role, balance) "
        "VALUES (%s, %s, %s, %s, 'user', 0.00)",
        (username, hash_pw(password), real_name, phone),
    )
    return ok(msg="注册成功，请登录")


@app.route("/api/login", methods=["POST"])
def api_login():
    body = get_json()
    username = (body.get("username") or "").strip()
    password = (body.get("password") or "").strip()
    if not username or not password:
        return fail("用户名和密码不能为空")

    now_ts = time.time()
    rec = _LOGIN_FAILS.get(username)
    if rec and rec[1] > now_ts:
        wait_min = max(1, int((rec[1] - now_ts + 59) // 60))
        return fail("密码错误次数过多，账号已临时锁定，请 %d 分钟后再试" % wait_min)

    user = query_one("SELECT * FROM sys_user WHERE username=%s", (username,))
    if not user or not verify_pw(user["password"], password):
        cnt = (rec[0] + 1) if rec and rec[1] <= now_ts else 1
        if cnt >= MAX_LOGIN_FAILS:
            _LOGIN_FAILS[username] = [0, now_ts + LOCK_SECONDS]
            return fail("连续错误 %d 次，账号已临时锁定 5 分钟" % MAX_LOGIN_FAILS)
        _LOGIN_FAILS[username] = [cnt, 0]
        return fail("用户名或密码错误（剩余尝试 %d 次）" % (MAX_LOGIN_FAILS - cnt))

    _LOGIN_FAILS.pop(username, None)
    # 若仍是旧版 SHA256 哈希，登录成功后自动无感升级为加盐 PBKDF2
    if not user["password"].startswith("pbkdf2:"):
        execute("UPDATE sys_user SET password=%s WHERE user_id=%s",
                (hash_pw(password), user["user_id"]))

    session.clear()
    session.permanent = True
    session["user_id"] = user["user_id"]
    session["username"] = user["username"]
    session["real_name"] = user["real_name"]
    session["role"] = user["role"]
    return ok({"user_id": user["user_id"], "username": user["username"],
               "real_name": user["real_name"], "role": user["role"]}, "登录成功")


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return ok(msg="已退出登录")


@app.route("/api/me")
@login_required
def api_me():
    return ok({"user_id": session.get("user_id"), "username": session.get("username"),
               "real_name": session.get("real_name"), "role": session.get("role")})


@app.route("/api/me/profile")
@login_required
def api_me_profile():
    auto_finish_due_orders()
    uid = session["user_id"]
    user = query_one(
        "SELECT user_id, username, real_name, phone, role, balance "
        "FROM sys_user WHERE user_id=%s", (uid,))
    coupon_unused = query_one(
        "SELECT COUNT(*) AS cnt FROM coupon WHERE user_id=%s AND status='未使用'",
        (uid,))["cnt"]
    charging_cnt = query_one(
        "SELECT COUNT(*) AS cnt FROM charge_order WHERE user_id=%s AND status='充电中'",
        (uid,))["cnt"]
    unpaid_cnt = query_one(
        "SELECT COUNT(*) AS cnt FROM charge_order WHERE user_id=%s AND status='未支付'",
        (uid,))["cnt"]
    order_cnt = query_one(
        "SELECT COUNT(*) AS cnt FROM charge_order WHERE user_id=%s", (uid,))["cnt"]
    return ok({
        "username": user["username"],
        "real_name": user["real_name"],
        "phone": user["phone"],
        "role": user["role"],
        "balance": float(user["balance"]),
        "coupon_unused": coupon_unused,
        "charging_cnt": charging_cnt,
        "unpaid_cnt": unpaid_cnt,
        "order_cnt": order_cnt,
    })


@app.route("/api/me/coupons")
@login_required
def api_me_coupons():
    rows = query_all(
        "SELECT * FROM coupon WHERE user_id=%s "
        "ORDER BY FIELD(status,'未使用','已使用','已过期'), expire_time",
        (session["user_id"],))
    return ok(rows)


@app.route("/api/me/profile", methods=["PUT"])
@login_required
def api_me_profile_update():
    b = get_json()
    real_name = (b.get("real_name") or "").strip()
    phone = (b.get("phone") or "").strip()
    if not real_name:
        return fail("真实姓名不能为空")
    if len(real_name) > 20:
        return fail("真实姓名不能超过 20 个字符")
    if not re.match(r"^1[3-9][0-9]{9}$", phone):
        return fail("手机号格式不正确")
    dup = query_one(
        "SELECT user_id FROM sys_user WHERE phone=%s AND user_id!=%s",
        (phone, session["user_id"]))
    if dup:
        return fail("该手机号已被其他账号绑定")
    execute(
        "UPDATE sys_user SET real_name=%s, phone=%s WHERE user_id=%s",
        (real_name, phone, session["user_id"]))
    session["real_name"] = real_name
    return ok({"real_name": real_name, "phone": phone}, "个人资料已更新")


@app.route("/api/me/password", methods=["PUT"])
@login_required
def api_me_password_update():
    b = get_json()
    old_pw = (b.get("old_password") or "").strip()
    new_pw = (b.get("new_password") or "").strip()
    if not old_pw or not new_pw:
        return fail("原密码和新密码均不能为空")
    if len(new_pw) < 6:
        return fail("新密码长度不能少于 6 位")
    if old_pw == new_pw:
        return fail("新密码不能与原密码相同")
    user = query_one("SELECT password FROM sys_user WHERE user_id=%s", (session["user_id"],))
    if not user or not verify_pw(user["password"], old_pw):
        return fail("原密码不正确")
    execute(
        "UPDATE sys_user SET password=%s WHERE user_id=%s",
        (hash_pw(new_pw), session["user_id"]))
    return ok(msg="密码修改成功，请妥善保管新密码")


@app.route("/api/me/recharge", methods=["POST"])
@login_required
def api_me_recharge():
    b = get_json()
    amount = round(_safe_float(b.get("amount")), 2)
    method = b.get("method") or "微信"
    if method not in ("微信", "支付宝"):
        return fail("仅支持微信或支付宝充值")
    if amount < 1 or amount > 5000:
        return fail("单次充值金额须在 1.00 ~ 5000.00 元之间")
    execute(
        "UPDATE sys_user SET balance = balance + %s WHERE user_id=%s",
        (amount, session["user_id"]))
    new_bal = query_one(
        "SELECT balance FROM sys_user WHERE user_id=%s", (session["user_id"],))["balance"]
    return ok({"balance": float(new_bal)}, "通过%s充值 ¥%.2f 成功" % (method, amount))


@app.route("/api/pricing/current")
@login_required
def api_pricing_current():
    fast = calc_tou_unit_price(1.20, "直流快充")
    slow = calc_tou_unit_price(0.80, "交流慢充")
    return ok({
        "period": fast["period"],
        "period_range": fast["period_range"],
        "elec_price": fast["elec_price"],
        "fast": fast,
        "slow": slow,
        "schedule": [
            {"period": "谷时", "time": "00:00-08:00", "elec_price": 0.38, "tip": "夜间充电最省钱"},
            {"period": "平时", "time": "08:00-12:00 / 14:00-18:00 / 22:00-24:00", "elec_price": 0.68, "tip": "日常标准电价"},
            {"period": "峰时", "time": "12:00-14:00 / 18:00-22:00", "elec_price": 1.02, "tip": "用电高峰时段"},
        ],
    })


# ------------------------- 充电站接口 -------------------------

@app.route("/api/stations")
@login_required
def api_stations():
    keyword = request.args.get("keyword", "").strip()
    city = request.args.get("city", "").strip()
    # 多条件筛选：名称/地址模糊 + 城市精确匹配；子查询统计桩数量
    sql = (
        "SELECT s.*, ("
        "  SELECT COUNT(*) FROM pile p WHERE p.station_id = s.station_id"
        ") AS pile_count, ("
        "  SELECT COUNT(*) FROM pile p WHERE p.station_id = s.station_id AND p.status = '空闲'"
        ") AS free_count "
        "FROM station s "
        "WHERE (%s = '' OR s.name LIKE %s OR s.address LIKE %s) "
        "  AND (%s = '' OR s.city = %s) "
        "ORDER BY s.station_id"
    )
    like = "%" + keyword + "%"
    rows = query_all(sql, ("", like, like, "", city)) if not keyword and not city else \
        query_all(sql, (keyword, like, like, city, city))
    return ok(rows)


@app.route("/api/stations", methods=["POST"])
@login_required
@admin_required
def api_station_add():
    b = get_json()
    name, address = (b.get("name") or "").strip(), (b.get("address") or "").strip()
    city, operator = (b.get("city") or "").strip(), (b.get("operator") or "").strip()
    open_time, status = b.get("open_time") or "00:00:00", b.get("status") or "营业"
    if not name or not address or not city:
        return fail("站点名称、地址、所在城市不能为空")
    if status not in VALID_STATION_STATUS:
        return fail("站点状态不合法")
    execute(
        "INSERT INTO station (name, address, city, operator, open_time, status) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (name, address, city, operator, open_time, status),
    )
    return ok(msg="站点新增成功")


@app.route("/api/stations/<int:station_id>", methods=["PUT"])
@login_required
@admin_required
def api_station_update(station_id):
    b = get_json()
    name, address = (b.get("name") or "").strip(), (b.get("address") or "").strip()
    city, operator = (b.get("city") or "").strip(), (b.get("operator") or "").strip()
    open_time, status = b.get("open_time") or "00:00:00", b.get("status") or "营业"
    if not name or not address or not city:
        return fail("站点名称、地址、所在城市不能为空")
    if status not in VALID_STATION_STATUS:
        return fail("站点状态不合法")
    if not query_one("SELECT station_id FROM station WHERE station_id=%s", (station_id,)):
        return fail("站点不存在")
    execute(
        "UPDATE station SET name=%s, address=%s, city=%s, operator=%s, "
        "open_time=%s, status=%s WHERE station_id=%s",
        (name, address, city, operator, open_time, status, station_id),
    )
    return ok(msg="站点修改成功")


@app.route("/api/stations/<int:station_id>", methods=["DELETE"])
@login_required
@admin_required
def api_station_delete(station_id):
    cnt = execute("DELETE FROM station WHERE station_id=%s", (station_id,))
    if cnt == 0:
        return fail("站点不存在")
    return ok(msg="站点删除成功")


# ------------------------- 充电桩接口 -------------------------

@app.route("/api/piles")
@login_required
def api_piles():
    station_id = request.args.get("station_id", "").strip()
    status = request.args.get("status", "").strip()
    # 多表连接：桩 JOIN 站点；多条件筛选：站点 + 状态
    sql = (
        "SELECT p.*, s.name AS station_name "
        "FROM pile p JOIN station s ON p.station_id = s.station_id "
        "WHERE (%s = '' OR p.station_id = %s) "
        "  AND (%s = '' OR p.status = %s) "
        "ORDER BY p.pile_id"
    )
    rows = query_all(sql, (station_id, station_id, status, status))
    now = datetime.now()
    for r in rows:
        tou = calc_tou_unit_price(r["price_per_kwh"], r["pile_type"], now)
        r["tou_period"] = tou["period"]
        r["elec_price"] = tou["elec_price"]
        r["service_price"] = tou["service_price"]
        r["current_price"] = tou["total_price"]
    return ok(rows)


@app.route("/api/piles/options")
@login_required
def api_pile_options():
    rows = query_all(
        "SELECT p.pile_id, p.pile_no, p.pile_type, p.power_kw, p.price_per_kwh, "
        "p.status, p.station_id, s.name AS station_name, s.status AS station_status "
        "FROM pile p JOIN station s ON p.station_id = s.station_id "
        "ORDER BY s.station_id, p.pile_id")
    now = datetime.now()
    for r in rows:
        tou = calc_tou_unit_price(r["price_per_kwh"], r["pile_type"], now)
        r["tou_period"] = tou["period"]
        r["elec_price"] = tou["elec_price"]
        r["service_price"] = tou["service_price"]
        r["current_price"] = tou["total_price"]
    return ok(rows)


@app.route("/api/piles", methods=["POST"])
@login_required
@admin_required
def api_pile_add():
    b = get_json()
    station_id = b.get("station_id")
    pile_no = (b.get("pile_no") or "").strip()
    pile_type = b.get("pile_type")
    power_kw = _safe_float(b.get("power_kw"))
    status = b.get("status") or "空闲"
    price = _safe_float(b.get("price_per_kwh"))
    install_date = b.get("install_date") or None
    if not station_id or not pile_no or not pile_type or power_kw <= 0 or price <= 0:
        return fail("所属站点、桩编号、类型、功率、电价不能为空且须大于 0")
    if pile_type not in VALID_PILE_TYPES:
        return fail("充电类型不合法")
    if status not in VALID_PILE_STATUS:
        return fail("桩状态不合法")
    if not query_one("SELECT station_id FROM station WHERE station_id=%s", (station_id,)):
        return fail("所属站点不存在")
    dup = query_one("SELECT pile_id FROM pile WHERE pile_no=%s", (pile_no,))
    if dup:
        return fail("桩编号已存在")
    execute(
        "INSERT INTO pile (station_id, pile_no, pile_type, power_kw, status, "
        "price_per_kwh, install_date) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (station_id, pile_no, pile_type, power_kw, status, price, install_date),
    )
    return ok(msg="充电桩新增成功")


@app.route("/api/piles/<int:pile_id>", methods=["PUT"])
@login_required
@admin_required
def api_pile_update(pile_id):
    b = get_json()
    station_id = b.get("station_id")
    pile_no = (b.get("pile_no") or "").strip()
    pile_type = b.get("pile_type")
    power_kw = _safe_float(b.get("power_kw"))
    status = b.get("status") or "空闲"
    price = _safe_float(b.get("price_per_kwh"))
    install_date = b.get("install_date") or None
    if not station_id or not pile_no or not pile_type or power_kw <= 0 or price <= 0:
        return fail("所属站点、桩编号、类型、功率、电价不能为空且须大于 0")
    if pile_type not in VALID_PILE_TYPES:
        return fail("充电类型不合法")
    if status not in VALID_PILE_STATUS:
        return fail("桩状态不合法")
    if not query_one("SELECT pile_id FROM pile WHERE pile_id=%s", (pile_id,)):
        return fail("充电桩不存在")
    if not query_one("SELECT station_id FROM station WHERE station_id=%s", (station_id,)):
        return fail("所属站点不存在")
    dup = query_one("SELECT pile_id FROM pile WHERE pile_no=%s AND pile_id!=%s", (pile_no, pile_id))
    if dup:
        return fail("桩编号已存在")
    execute(
        "UPDATE pile SET station_id=%s, pile_no=%s, pile_type=%s, power_kw=%s, "
        "status=%s, price_per_kwh=%s, install_date=%s WHERE pile_id=%s",
        (station_id, pile_no, pile_type, power_kw, status, price, install_date, pile_id),
    )
    return ok(msg="充电桩修改成功")


@app.route("/api/piles/<int:pile_id>", methods=["DELETE"])
@login_required
@admin_required
def api_pile_delete(pile_id):
    cnt = execute("DELETE FROM pile WHERE pile_id=%s", (pile_id,))
    if cnt == 0:
        return fail("充电桩不存在")
    return ok(msg="充电桩删除成功")


# ------------------------- 订单接口 -------------------------

@app.route("/api/orders")
@login_required
def api_orders():
    auto_finish_due_orders()
    status = request.args.get("status", "").strip()
    keyword = request.args.get("keyword", "").strip()
    # 四表连接：订单-用户-充电桩-站点，左连车辆；多条件筛选
    sql = (
        "SELECT o.*, u.real_name, u.username, p.pile_no, p.power_kw, p.price_per_kwh, "
        "s.name AS station_name, v.plate_no, v.battery_capacity "
        "FROM charge_order o "
        "JOIN sys_user u ON o.user_id = u.user_id "
        "JOIN pile p ON o.pile_id = p.pile_id "
        "JOIN station s ON p.station_id = s.station_id "
        "LEFT JOIN vehicle v ON o.vehicle_id = v.vehicle_id "
        "WHERE (%s = '' OR o.status = %s) "
        "  AND (%s = '' OR u.real_name LIKE %s OR o.order_no LIKE %s)"
    )
    args = [status, status, keyword, "%" + keyword + "%", "%" + keyword + "%"]
    if session.get("role") != "admin":
        sql += " AND o.user_id = %s"
        args.append(session["user_id"])
    sql += " ORDER BY o.create_time DESC"
    return ok(query_all(sql, tuple(args)))


@app.route("/api/orders/<int:order_id>")
@login_required
def api_order_detail(order_id):
    auto_finish_due_orders()
    row = query_one(
        "SELECT o.*, u.real_name, u.username, p.pile_no, p.pile_type, p.power_kw, p.price_per_kwh, "
        "s.name AS station_name, v.plate_no, v.brand, v.model, v.battery_capacity "
        "FROM charge_order o "
        "JOIN sys_user u ON o.user_id = u.user_id "
        "JOIN pile p ON o.pile_id = p.pile_id "
        "JOIN station s ON p.station_id = s.station_id "
        "LEFT JOIN vehicle v ON o.vehicle_id = v.vehicle_id "
        "WHERE o.order_id = %s", (order_id,))
    if not row:
        return fail("订单不存在")
    if session.get("role") != "admin" and row["user_id"] != session["user_id"]:
        return fail("无权查看该订单")
    tou = calc_tou_unit_price(row["price_per_kwh"], row["pile_type"], _parse_dt(row["start_time"]))
    energy = float(row["energy_kwh"] or 0)
    amount = float(row["amount"] or 0)
    if energy > 0 and amount > 0:
        elec_fee = round(min(amount, energy * tou["elec_price"]), 2)
        service_fee = round(max(0.0, amount - elec_fee), 2)
    else:
        elec_fee, service_fee = 0.0, 0.0
    row["tou_period"] = tou["period"]
    row["elec_price"] = tou["elec_price"]
    row["service_price"] = tou["service_price"]
    row["current_price"] = tou["total_price"]
    row["elec_fee"] = elec_fee
    row["service_fee"] = service_fee
    row["payments"] = query_all(
        "SELECT pay_id, pay_method, pay_amount, pay_time, status "
        "FROM payment WHERE order_id=%s ORDER BY pay_time DESC", (order_id,))
    return ok(row)


@app.route("/api/orders", methods=["POST"])
@login_required
def api_order_add():
    b = get_json()
    pile_id = b.get("pile_id")
    vehicle_id = b.get("vehicle_id") or None
    if not pile_id:
        return fail("请选择充电桩")

    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT p.*, s.status AS station_status "
                "FROM pile p JOIN station s ON p.station_id = s.station_id "
                "WHERE p.pile_id=%s FOR UPDATE", (pile_id,))
            pile = cur.fetchone()
            if not pile:
                conn.rollback()
                return fail("充电桩不存在")
            if pile["station_status"] != "营业":
                conn.rollback()
                return fail("该充电站当前维护中，暂不可下单")
            if pile["status"] != "空闲":
                conn.rollback()
                return fail("该充电桩当前不可用（状态：%s）" % pile["status"])

            if vehicle_id:
                cur.execute(
                    "SELECT vehicle_id FROM vehicle WHERE vehicle_id=%s AND user_id=%s",
                    (vehicle_id, session["user_id"]))
                if not cur.fetchone():
                    conn.rollback()
                    return fail("所选车辆不存在或不属于当前账号")

            cur.execute("UPDATE pile SET status='占用' WHERE pile_id=%s AND status='空闲'", (pile_id,))
            if cur.rowcount != 1:
                conn.rollback()
                return fail("该充电桩刚刚被占用，请重新选择")

            order_no = "NO" + datetime.now().strftime("%Y%m%d%H%M%S") + str(random.randint(100, 999))
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cur.execute(
                "INSERT INTO charge_order (order_no, user_id, pile_id, vehicle_id, "
                "start_time, status) VALUES (%s, %s, %s, %s, %s, '充电中')",
                (order_no, session["user_id"], pile_id, vehicle_id, now))
            new_id = cur.lastrowid
        conn.commit()
        return ok({"order_id": new_id, "order_no": order_no}, "下单成功，开始充电")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _safe_float(v, default=0.0):
    try:
        if v is None or v == "":
            return default
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return default


DEFAULT_CAPACITY_KWH = 50.0
MAX_CHARGING_MIN = 720


def _parse_dt(value):
    if isinstance(value, datetime):
        return value
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _charging_calc(start_time, power_kw, capacity, now):
    start = _parse_dt(start_time) or now
    seconds = max(0, (now - start).total_seconds())
    capacity = float(capacity or 0) or DEFAULT_CAPACITY_KWH
    full_seconds = capacity / power_kw * 3600 if power_kw > 0 else seconds
    effective = min(seconds, full_seconds)
    duration_min = max(1, -(-effective // 60))
    energy = round(min(power_kw * effective / 3600, capacity), 2)
    return int(duration_min), energy


def auto_finish_due_orders():
    now = datetime.now()
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT o.order_id, o.start_time, o.pile_id, p.power_kw, p.price_per_kwh, p.pile_type, "
                "v.battery_capacity "
                "FROM charge_order o JOIN pile p ON o.pile_id = p.pile_id "
                "LEFT JOIN vehicle v ON o.vehicle_id = v.vehicle_id "
                "WHERE o.status = '充电中'")
            rows = cur.fetchall()
            changed = False
            for row in rows:
                start = _parse_dt(row["start_time"])
                if start is None:
                    continue
                elapsed_min = (now - start).total_seconds() / 60
                power = float(row["power_kw"])
                capacity = float(row["battery_capacity"] or 0) or DEFAULT_CAPACITY_KWH
                full = power * elapsed_min / 60 >= capacity - 0.01
                if not full and elapsed_min < MAX_CHARGING_MIN:
                    continue
                duration_min, energy = _charging_calc(row["start_time"], power, capacity, now)
                tou = calc_tou_unit_price(row["price_per_kwh"], row.get("pile_type") or "直流快充", start)
                amount = round(energy * tou["total_price"], 2)
                stamp = now.strftime("%Y-%m-%d %H:%M:%S")
                cur.execute(
                    "UPDATE charge_order SET end_time=%s, duration_min=%s, energy_kwh=%s, "
                    "amount=%s, status='未支付' WHERE order_id=%s AND status='充电中'",
                    (stamp, duration_min, energy, amount, row["order_id"]))
                if cur.rowcount == 1:
                    cur.execute(
                        "UPDATE pile SET status='空闲' WHERE pile_id=%s AND status='占用'",
                        (row["pile_id"],))
                    changed = True
        if changed:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.route("/api/orders/<int:order_id>/finish", methods=["PUT"])
@login_required
def api_order_finish(order_id):
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM charge_order WHERE order_id=%s FOR UPDATE", (order_id,))
            order = cur.fetchone()
            if not order:
                conn.rollback()
                return fail("订单不存在")
            if session.get("role") != "admin" and order["user_id"] != session["user_id"]:
                conn.rollback()
                return fail("无权操作该订单")
            if order["status"] != "充电中":
                conn.rollback()
                return fail("该订单已结束，无需重复操作")
            cur.execute("SELECT * FROM pile WHERE pile_id=%s", (order["pile_id"],))
            pile = cur.fetchone()
            if not pile:
                conn.rollback()
                return fail("关联充电桩不存在")
            capacity = None
            if order["vehicle_id"]:
                cur.execute("SELECT battery_capacity FROM vehicle WHERE vehicle_id=%s",
                            (order["vehicle_id"],))
                vehicle = cur.fetchone()
                capacity = vehicle["battery_capacity"] if vehicle else None
            now = datetime.now()
            duration_min, energy = _charging_calc(
                order["start_time"], float(pile["power_kw"]), capacity, now)
            tou = calc_tou_unit_price(pile["price_per_kwh"], pile["pile_type"], _parse_dt(order["start_time"]))
            elec_fee = round(energy * tou["elec_price"], 2)
            service_fee = round(energy * tou["service_price"], 2)
            amount = round(elec_fee + service_fee, 2)
            stamp = now.strftime("%Y-%m-%d %H:%M:%S")
            cur.execute(
                "UPDATE charge_order SET end_time=%s, duration_min=%s, energy_kwh=%s, "
                "amount=%s, status='未支付' WHERE order_id=%s AND status='充电中'",
                (stamp, duration_min, energy, amount, order_id))
            cur.execute(
                "UPDATE pile SET status='空闲' WHERE pile_id=%s AND status='占用'",
                (order["pile_id"],))
        conn.commit()
        return ok({
            "amount": amount,
            "elec_fee": elec_fee,
            "service_fee": service_fee,
            "tou_period": tou["period"],
            "energy_kwh": energy,
            "duration_min": duration_min,
        }, "充电结束，订单待支付")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.route("/api/orders/<int:order_id>/pay", methods=["PUT"])
@login_required
def api_order_pay(order_id):
    b = get_json()
    method = b.get("pay_method") or "余额"
    coupon_id = b.get("coupon_id") or None
    verify_password = (b.get("password") or "").strip()
    scan_confirmed = bool(b.get("scan_confirmed"))
    if method not in VALID_PAY_METHODS:
        return fail("不支持的支付方式")
    if method == "余额":
        if not verify_password:
            return fail("使用余额支付时，请输入登录密码确认授权")
        user_row = query_one("SELECT password FROM sys_user WHERE user_id=%s", (session["user_id"],))
        if not user_row or not verify_pw(user_row["password"], verify_password):
            return fail("支付验证失败：登录密码不正确")
    else:
        if not scan_confirmed:
            return fail("请先使用%s扫描二维码完成支付" % method)

    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM charge_order WHERE order_id=%s FOR UPDATE", (order_id,))
            order = cur.fetchone()
            if not order:
                conn.rollback()
                return fail("订单不存在")
            if order["user_id"] != session["user_id"]:
                conn.rollback()
                return fail("仅订单本人可支付")
            if order["status"] == "已支付":
                conn.rollback()
                return fail("该订单已支付，无需重复支付")
            if order["status"] != "未支付":
                conn.rollback()
                return fail("当前订单状态不可支付（状态：%s）" % order["status"])

            cur.execute(
                "SELECT COUNT(*) AS cnt FROM payment WHERE order_id=%s AND status='成功'",
                (order_id,))
            if cur.fetchone()["cnt"]:
                cur.execute("UPDATE charge_order SET status='已支付' WHERE order_id=%s", (order_id,))
                conn.commit()
                return ok(msg="支付成功")

            order_amount = float(order["amount"] or 0)
            discount = 0.0
            if coupon_id:
                cur.execute(
                    "SELECT * FROM coupon WHERE coupon_id=%s AND user_id=%s FOR UPDATE",
                    (coupon_id, session["user_id"]))
                cp = cur.fetchone()
                if not cp:
                    conn.rollback()
                    return fail("优惠券不存在")
                if cp["status"] != "未使用":
                    conn.rollback()
                    return fail("该优惠券不可用")
                if cp["expire_time"] < date.today():
                    cur.execute("UPDATE coupon SET status='已过期' WHERE coupon_id=%s", (coupon_id,))
                    conn.commit()
                    return fail("该优惠券已过期")
                if order_amount < float(cp["threshold"]):
                    conn.rollback()
                    return fail("订单金额未满 %.2f 元，暂不可使用该优惠券" % float(cp["threshold"]))
                discount = min(order_amount, float(cp["discount"]))

            pay_amount = round(max(0.0, order_amount - discount), 2)

            if method == "余额" and pay_amount > 0:
                cur.execute(
                    "UPDATE sys_user SET balance = balance - %s "
                    "WHERE user_id=%s AND balance >= %s",
                    (pay_amount, session["user_id"], pay_amount))
                if cur.rowcount != 1:
                    conn.rollback()
                    return fail("账户余额不足（需 ¥%.2f），请先充值或更换支付方式" % pay_amount)

            if coupon_id:
                cur.execute("UPDATE coupon SET status='已使用' WHERE coupon_id=%s", (coupon_id,))

            cur.execute(
                "INSERT INTO payment (order_id, pay_method, pay_amount, status) "
                "VALUES (%s, %s, %s, '成功')",
                (order_id, method, pay_amount))
            pay_id = cur.lastrowid
            cur.execute("UPDATE charge_order SET status='已支付' WHERE order_id=%s", (order_id,))
            cur.execute("SELECT balance FROM sys_user WHERE user_id=%s", (session["user_id"],))
            balance_after = float(cur.fetchone()["balance"])
        conn.commit()
        return ok({
            "pay_id": pay_id,
            "pay_amount": pay_amount,
            "discount": discount,
            "balance_after": balance_after,
        }, "支付成功")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.route("/api/orders/<int:order_id>/refund", methods=["POST"])
@login_required
@admin_required
def api_order_refund(order_id):
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM charge_order WHERE order_id=%s FOR UPDATE", (order_id,))
            order = cur.fetchone()
            if not order:
                conn.rollback()
                return fail("订单不存在")
            if order["status"] != "已支付":
                conn.rollback()
                return fail("仅已支付订单支持退款（当前状态：%s）" % order["status"])
            cur.execute(
                "SELECT * FROM payment WHERE order_id=%s AND status='成功' "
                "ORDER BY pay_id DESC LIMIT 1 FOR UPDATE", (order_id,))
            pay = cur.fetchone()
            refunded_amount = 0.0
            if pay:
                refunded_amount = float(pay["pay_amount"] or 0)
                cur.execute("UPDATE payment SET status='退款' WHERE pay_id=%s", (pay["pay_id"],))
                if pay["pay_method"] == "余额" and refunded_amount > 0:
                    cur.execute(
                        "UPDATE sys_user SET balance = balance + %s WHERE user_id=%s",
                        (refunded_amount, order["user_id"]))
            cur.execute("UPDATE charge_order SET status='已退款' WHERE order_id=%s", (order_id,))
        conn.commit()
        msg = "退款成功"
        if pay and pay["pay_method"] == "余额" and refunded_amount > 0:
            msg = "退款成功，已原路退回 ¥%.2f 至用户账户余额" % refunded_amount
        return ok({"refunded_amount": refunded_amount}, msg)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.route("/api/orders/<int:order_id>/remind", methods=["POST"])
@login_required
@admin_required
def api_order_remind(order_id):
    order = query_one("SELECT * FROM charge_order WHERE order_id=%s", (order_id,))
    if not order:
        return fail("订单不存在")
    if order["status"] != "未支付":
        return fail("该订单当前无需提醒支付")
    return ok(msg="已提醒用户及时支付该订单")


@app.route("/api/orders/<int:order_id>", methods=["PUT"])
@login_required
@admin_required
def api_order_update(order_id):
    b = get_json()
    status = b.get("status")
    if status not in VALID_ORDER_STATUS:
        return fail("订单状态不合法")
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM charge_order WHERE order_id=%s FOR UPDATE", (order_id,))
            order = cur.fetchone()
            if not order:
                conn.rollback()
                return fail("订单不存在")
            cur.execute("UPDATE charge_order SET status=%s WHERE order_id=%s", (status, order_id))
            if order["status"] == "充电中" and status != "充电中":
                cur.execute(
                    "UPDATE pile SET status='空闲' WHERE pile_id=%s AND status='占用'",
                    (order["pile_id"],))
        conn.commit()
        return ok(msg="订单状态已更新")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.route("/api/orders/<int:order_id>", methods=["DELETE"])
@login_required
@admin_required
def api_order_delete(order_id):
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM charge_order WHERE order_id=%s FOR UPDATE", (order_id,))
            order = cur.fetchone()
            if not order:
                conn.rollback()
                return fail("订单不存在")
            cur.execute("DELETE FROM charge_order WHERE order_id=%s", (order_id,))
            if order["status"] == "充电中":
                cur.execute(
                    "UPDATE pile SET status='空闲' WHERE pile_id=%s AND status='占用'",
                    (order["pile_id"],))
        conn.commit()
        return ok(msg="订单删除成功")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ------------------------- 故障与维修接口 -------------------------

@app.route("/api/faults")
@login_required
def api_faults():
    status = request.args.get("status", "").strip()
    # 多表连接：故障-桩-站点-用户，左连维修记录；条件筛选处理状态
    sql = (
        "SELECT f.*, p.pile_no, s.name AS station_name, u.real_name, "
        "m.worker_name, m.fix_content, m.cost AS repair_cost, m.finish_time "
        "FROM fault_report f "
        "JOIN pile p ON f.pile_id = p.pile_id "
        "JOIN station s ON p.station_id = s.station_id "
        "JOIN sys_user u ON f.user_id = u.user_id "
        "LEFT JOIN maintenance m ON m.maint_id = ("
        "  SELECT MAX(m2.maint_id) FROM maintenance m2 WHERE m2.report_id = f.report_id"
        ") "
        "WHERE (%s = '' OR f.status = %s) "
        "ORDER BY f.report_time DESC"
    )
    return ok(query_all(sql, (status, status)))


@app.route("/api/faults", methods=["POST"])
@login_required
def api_fault_add():
    b = get_json()
    pile_id = b.get("pile_id")
    description = (b.get("description") or "").strip()
    if not pile_id or not description:
        return fail("请选择故障桩并填写故障描述")
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pile_id FROM pile WHERE pile_id=%s", (pile_id,))
            if not cur.fetchone():
                conn.rollback()
                return fail("所选充电桩不存在")
            cur.execute(
                "INSERT INTO fault_report (pile_id, user_id, description, status) "
                "VALUES (%s, %s, %s, '待处理')",
                (pile_id, session["user_id"], description))
            cur.execute("UPDATE pile SET status='故障' WHERE pile_id=%s", (pile_id,))
        conn.commit()
        return ok(msg="故障上报成功")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.route("/api/faults/<int:report_id>/repair", methods=["PUT"])
@login_required
@admin_required
def api_fault_repair(report_id):
    b = get_json()
    worker = (b.get("worker_name") or "").strip()
    content = (b.get("fix_content") or "").strip()
    cost = _safe_float(b.get("cost"))
    if not worker or not content:
        return fail("维修人员和维修内容不能为空")
    conn = db.get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM fault_report WHERE report_id=%s FOR UPDATE", (report_id,))
            fault = cur.fetchone()
            if not fault:
                conn.rollback()
                return fail("上报记录不存在")
            if fault["status"] == "已维修":
                conn.rollback()
                return fail("该故障已维修完成，无需重复处理")
            cur.execute("UPDATE fault_report SET status='已维修' WHERE report_id=%s", (report_id,))
            cur.execute(
                "INSERT INTO maintenance (report_id, worker_name, fix_content, cost) "
                "VALUES (%s, %s, %s, %s)",
                (report_id, worker, content, cost))
            cur.execute(
                "UPDATE pile SET status='空闲' WHERE pile_id=%s AND status='故障'",
                (fault["pile_id"],))
        conn.commit()
        return ok(msg="维修完成，已生成维修记录")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ------------------------- 用户、车辆与统计接口 -------------------------

@app.route("/api/users")
@login_required
@admin_required
def api_users():
    keyword = request.args.get("keyword", "").strip()
    role = request.args.get("role", "").strip()
    like = "%" + keyword + "%"
    # 聚合查询：按用户分组统计绑定车辆数、订单数与累计消费
    rows = query_all(
        "SELECT u.user_id, u.username, u.real_name, u.phone, u.role, u.balance, "
        "u.create_time, "
        "(SELECT COUNT(*) FROM vehicle v WHERE v.user_id = u.user_id) AS vehicle_cnt, "
        "(SELECT COUNT(*) FROM charge_order o WHERE o.user_id = u.user_id) AS order_cnt, "
        "(SELECT COALESCE(SUM(o.amount), 0) FROM charge_order o "
        " WHERE o.user_id = u.user_id AND o.status='已支付') AS total_spent "
        "FROM sys_user u "
        "WHERE (%s = '' OR u.username LIKE %s OR u.real_name LIKE %s OR u.phone LIKE %s) "
        "  AND (%s = '' OR u.role = %s) "
        "ORDER BY u.user_id",
        (keyword, like, like, like, role, role))
    return ok(rows)


@app.route("/api/users/<int:user_id>", methods=["PUT"])
@login_required
@admin_required
def api_user_admin_update(user_id):
    b = get_json()
    user = query_one("SELECT * FROM sys_user WHERE user_id=%s", (user_id,))
    if not user:
        return fail("用户不存在")

    updates = []
    args = []

    if "role" in b and b["role"]:
        new_role = b["role"]
        if new_role not in ("user", "admin"):
            return fail("角色不合法")
        if user_id == session["user_id"] and new_role != "admin":
            return fail("不能取消当前登录管理员自身的权限")
        updates.append("role=%s")
        args.append(new_role)

    if b.get("balance_delta") not in (None, ""):
        try:
            delta = round(float(b["balance_delta"]), 2)
        except (TypeError, ValueError):
            return fail("余额调整金额格式不正确")
        if float(user["balance"]) + delta < 0:
            return fail("调整后余额不能为负数")
        updates.append("balance = balance + %s")
        args.append(delta)

    if b.get("new_password"):
        npw = str(b["new_password"]).strip()
        if len(npw) < 6:
            return fail("重置密码长度不能少于 6 位")
        updates.append("password=%s")
        args.append(hash_pw(npw))

    if not updates:
        return fail("未提交需要修改的内容")

    args.append(user_id)
    execute("UPDATE sys_user SET " + ", ".join(updates) + " WHERE user_id=%s", tuple(args))
    return ok(msg="用户信息已更新")


@app.route("/api/vehicles/mine")
@login_required
def api_my_vehicles():
    return ok(query_all(
        "SELECT * FROM vehicle WHERE user_id=%s ORDER BY vehicle_id",
        (session["user_id"],)))


@app.route("/api/vehicles", methods=["POST"])
@login_required
def api_vehicle_add():
    b = get_json()
    plate_no = (b.get("plate_no") or "").strip().upper()
    brand = (b.get("brand") or "").strip()
    model = (b.get("model") or "").strip()
    cap = _safe_float(b.get("battery_capacity"), 50.0)
    if not plate_no or not brand:
        return fail("车牌号和品牌不能为空")
    if len(plate_no) < 6 or len(plate_no) > 10:
        return fail("车牌号长度须在 6~10 位之间")
    if cap <= 0 or cap > 200:
        return fail("电池容量须在 0~200 kWh 之间")
    if query_one("SELECT vehicle_id FROM vehicle WHERE plate_no=%s", (plate_no,)):
        return fail("该车牌号已被绑定")
    new_id = execute(
        "INSERT INTO vehicle (user_id, plate_no, brand, model, battery_capacity) "
        "VALUES (%s, %s, %s, %s, %s)",
        (session["user_id"], plate_no, brand, model, cap),
        last_id=True)
    return ok({"vehicle_id": new_id}, "车辆绑定成功")


@app.route("/api/vehicles/<int:vehicle_id>", methods=["PUT"])
@login_required
def api_vehicle_update(vehicle_id):
    row = query_one("SELECT * FROM vehicle WHERE vehicle_id=%s", (vehicle_id,))
    if not row or (row["user_id"] != session["user_id"] and session.get("role") != "admin"):
        return fail("车辆不存在或无权操作")
    b = get_json()
    plate_no = (b.get("plate_no") or "").strip().upper()
    brand = (b.get("brand") or "").strip()
    model = (b.get("model") or "").strip()
    cap = _safe_float(b.get("battery_capacity"), 50.0)
    if not plate_no or not brand:
        return fail("车牌号和品牌不能为空")
    if cap <= 0 or cap > 200:
        return fail("电池容量须在 0~200 kWh 之间")
    if query_one("SELECT vehicle_id FROM vehicle WHERE plate_no=%s AND vehicle_id!=%s",
                 (plate_no, vehicle_id)):
        return fail("该车牌号已被其他车辆占用")
    execute(
        "UPDATE vehicle SET plate_no=%s, brand=%s, model=%s, battery_capacity=%s "
        "WHERE vehicle_id=%s",
        (plate_no, brand, model, cap, vehicle_id))
    return ok(msg="车辆信息已更新")


@app.route("/api/vehicles/<int:vehicle_id>", methods=["DELETE"])
@login_required
def api_vehicle_delete(vehicle_id):
    row = query_one("SELECT * FROM vehicle WHERE vehicle_id=%s", (vehicle_id,))
    if not row or (row["user_id"] != session["user_id"] and session.get("role") != "admin"):
        return fail("车辆不存在或无权操作")
    execute("DELETE FROM vehicle WHERE vehicle_id=%s", (vehicle_id,))
    return ok(msg="车辆已解绑")


@app.route("/api/stats")
@login_required
def api_stats():
    auto_finish_due_orders()
    total_users = query_one("SELECT COUNT(*) AS cnt FROM sys_user")["cnt"]
    total_stations = query_one("SELECT COUNT(*) AS cnt FROM station")["cnt"]
    total_piles = query_one("SELECT COUNT(*) AS cnt FROM pile")["cnt"]
    total_orders = query_one("SELECT COUNT(*) AS cnt FROM charge_order")["cnt"]
    revenue = query_one(
        "SELECT COALESCE(SUM(amount),0) AS s FROM charge_order WHERE status='已支付'")["s"]
    energy = query_one(
        "SELECT COALESCE(SUM(energy_kwh),0) AS s FROM charge_order")["s"]
    free_piles = query_one(
        "SELECT COUNT(*) AS cnt FROM pile WHERE status='空闲'")["cnt"]
    pending_faults = query_one(
        "SELECT COUNT(*) AS cnt FROM fault_report WHERE status='待处理'")["cnt"]
    maint_cost = query_one(
        "SELECT COALESCE(SUM(cost),0) AS s FROM maintenance")["s"]
    station_stats = query_all(
        "SELECT s.station_id, s.name, s.status, COUNT(p.pile_id) AS pile_cnt, "
        "SUM(CASE WHEN p.status='空闲' THEN 1 ELSE 0 END) AS free_cnt "
        "FROM station s LEFT JOIN pile p ON s.station_id = p.station_id "
        "GROUP BY s.station_id, s.name, s.status ORDER BY s.station_id")
    order_status_stats = query_all(
        "SELECT status, COUNT(*) AS cnt FROM charge_order GROUP BY status")
    daily_revenue = query_all(
        "SELECT DATE(start_time) AS day, COALESCE(SUM(amount),0) AS revenue, "
        "COUNT(*) AS cnt FROM charge_order WHERE status='已支付' "
        "GROUP BY DATE(start_time) ORDER BY day DESC LIMIT 7")
    daily_revenue.reverse()
    return ok({
        "total_users": total_users,
        "total_stations": total_stations,
        "total_piles": total_piles,
        "total_orders": total_orders,
        "revenue": float(revenue),
        "energy": float(energy),
        "free_piles": free_piles,
        "pending_faults": pending_faults,
        "maint_cost": float(maint_cost),
        "station_stats": station_stats,
        "order_status_stats": order_status_stats,
        "daily_revenue": daily_revenue,
        "pricing": calc_tou_unit_price(1.20, "直流快充"),
    })


@app.route("/api/payments")
@login_required
def api_payments():
    status = request.args.get("status", "").strip()
    method = request.args.get("method", "").strip()
    keyword = request.args.get("keyword", "").strip()
    like = "%" + keyword + "%"
    sql = (
        "SELECT pm.pay_id, pm.order_id, pm.pay_method, pm.pay_amount, pm.pay_time, pm.status, "
        "o.order_no, o.user_id, u.real_name, u.username, s.name AS station_name, p.pile_no "
        "FROM payment pm "
        "JOIN charge_order o ON pm.order_id = o.order_id "
        "JOIN sys_user u ON o.user_id = u.user_id "
        "JOIN pile p ON o.pile_id = p.pile_id "
        "JOIN station s ON p.station_id = s.station_id "
        "WHERE (%s = '' OR pm.status = %s) "
        "  AND (%s = '' OR pm.pay_method = %s) "
        "  AND (%s = '' OR o.order_no LIKE %s OR u.real_name LIKE %s)"
    )
    args = [status, status, method, method, keyword, like, like]
    if session.get("role") != "admin":
        sql += " AND o.user_id = %s"
        args.append(session["user_id"])
    sql += " ORDER BY pm.pay_time DESC, pm.pay_id DESC"
    return ok(query_all(sql, tuple(args)))


@app.route("/api/coupons/issue", methods=["POST"])
@login_required
@admin_required
def api_coupon_issue():
    b = get_json()
    target = b.get("user_id")
    title = (b.get("title") or "").strip()
    discount = round(_safe_float(b.get("discount")), 2)
    threshold = round(_safe_float(b.get("threshold")), 2)
    expire_time = (b.get("expire_time") or "").strip()
    if not title:
        return fail("优惠券名称不能为空")
    if discount <= 0 or discount > 500:
        return fail("优惠金额须在 0.01 ~ 500 元之间")
    if threshold < 0:
        return fail("使用门槛不能为负数")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", expire_time):
        return fail("过期日期格式不正确（YYYY-MM-DD）")

    if target == "all":
        users = query_all("SELECT user_id FROM sys_user WHERE role='user'")
        if not users:
            return fail("暂无普通用户可发放")
        conn = db.get_conn()
        try:
            with conn.cursor() as cur:
                for u in users:
                    cur.execute(
                        "INSERT INTO coupon (user_id, title, discount, threshold, status, expire_time) "
                        "VALUES (%s, %s, %s, %s, '未使用', %s)",
                        (u["user_id"], title, discount, threshold, expire_time))
            conn.commit()
            return ok({"count": len(users)}, "已向全部 %d 位普通用户发放优惠券" % len(users))
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        user = query_one("SELECT user_id, real_name FROM sys_user WHERE user_id=%s", (target,))
        if not user:
            return fail("目标用户不存在")
        execute(
            "INSERT INTO coupon (user_id, title, discount, threshold, status, expire_time) "
            "VALUES (%s, %s, %s, %s, '未使用', %s)",
            (user["user_id"], title, discount, threshold, expire_time))
        return ok(msg="已向「%s」发放优惠券：%s" % (user["real_name"], title))


@app.route("/api/orders/export")
@login_required
@admin_required
def api_orders_export():
    auto_finish_due_orders()
    status = request.args.get("status", "").strip()
    keyword = request.args.get("keyword", "").strip()
    like = "%" + keyword + "%"
    rows = query_all(
        "SELECT o.order_no, u.real_name, u.username, s.name AS station_name, p.pile_no, "
        "COALESCE(v.plate_no, '-') AS plate_no, o.start_time, o.end_time, "
        "o.duration_min, o.energy_kwh, o.amount, o.status "
        "FROM charge_order o "
        "JOIN sys_user u ON o.user_id = u.user_id "
        "JOIN pile p ON o.pile_id = p.pile_id "
        "JOIN station s ON p.station_id = s.station_id "
        "LEFT JOIN vehicle v ON o.vehicle_id = v.vehicle_id "
        "WHERE (%s = '' OR o.status = %s) "
        "  AND (%s = '' OR u.real_name LIKE %s OR o.order_no LIKE %s) "
        "ORDER BY o.create_time DESC",
        (status, status, keyword, like, like))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["订单号", "用户姓名", "用户名", "充电站", "桩编号", "车牌号",
                     "开始时间", "结束时间", "时长(分钟)", "电量(kWh)", "金额(元)", "状态"])
    for r in rows:
        writer.writerow([
            r["order_no"], r["real_name"], r["username"], r["station_name"], r["pile_no"],
            r["plate_no"], r["start_time"] or "", r["end_time"] or "",
            r["duration_min"], r["energy_kwh"], r["amount"], r["status"]
        ])
    data = "\ufeff" + buf.getvalue()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=charge_orders_{stamp}.csv"},
    )


if __name__ == "__main__":
    # host=0.0.0.0 监听局域网所有网卡，同一 WiFi/局域网内的其他电脑可用 http://本机IP:5000 访问
    app.run(host="0.0.0.0", port=5000, debug=True)
