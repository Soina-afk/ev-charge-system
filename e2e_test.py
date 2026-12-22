# -*- coding: utf-8 -*-
"""端到端联调测试：连接真实 MySQL，走通登录-查询-下单-结束-支付-删除流程"""
import app as flask_app

c = flask_app.app.test_client()

def show(label, res):
    print(f"{label} -> {res.status_code}", res.get_json())

# 1. 未登录拦截
r = c.get("/api/stats")
print("未登录 /api/stats ->", r.status_code)

# 2. 管理员登录
r = c.post("/api/login", json={"username": "admin", "password": "admin123"})
show("管理员登录", r)

# 3. 统计接口
r = c.get("/api/stats")
show("统计 stats", r)

# 4. 站点列表 + 条件筛选
r = c.get("/api/stations")
print("站点列表 数量:", len(r.get_json()["data"]))
r = c.get("/api/stations?keyword=人民公园&city=新乡")
print("站点筛选(人民公园/新乡):", [x["name"] for x in r.get_json()["data"]])

# 5. 充电桩列表 + 状态筛选
r = c.get("/api/piles")
print("桩列表 数量:", len(r.get_json()["data"]))
r = c.get("/api/piles?status=空闲")
print("空闲桩数量:", len(r.get_json()["data"]))

# 6. 订单列表、详情
r = c.get("/api/orders")
print("订单列表 数量:", len(r.get_json()["data"]))
r = c.get("/api/orders/1")
show("订单详情#1", r)

# 7. 故障、用户
r = c.get("/api/faults")
print("故障列表 数量:", len(r.get_json()["data"]))
r = c.get("/api/users")
print("用户列表 数量:", len(r.get_json()["data"]))

# 8. 普通用户登录，订单只能看到本人
c2 = flask_app.app.test_client()
r = c2.post("/api/login", json={"username": "zhangwei", "password": "user1234"})
print("普通用户登录:", r.get_json()["msg"])
r = c2.get("/api/orders")
own = [o["order_no"] for o in r.get_json()["data"]]
print("本人订单:", own)

# 9. 完整闭环：下单 -> 结束充电 -> 支付 -> 删除
r = c2.get("/api/piles/options")
free = [p for p in r.get_json()["data"] if p["status"] == "空闲"]
print("可选空闲桩:", [p["pile_no"] for p in free])
r = c2.post("/api/orders", json={"pile_id": free[0]["pile_id"], "vehicle_id": 1})
show("新建订单", r)
new_id = r.get_json()["data"]["order_id"]

r = c2.put(f"/api/orders/{new_id}/finish", json={})
show("结束充电", r)
r = c2.put(f"/api/orders/{new_id}/pay", json={"pay_method": "微信"})
show("订单支付", r)

# 管理员删除测试订单
r = c.delete(f"/api/orders/{new_id}")
show("删除订单", r)

# 10. 校验：重复注册
r = c.post("/api/register", json={"username": "admin", "password": "x123456", "real_name": "测试", "phone": "13900000000"})
show("重复注册校验", r)
