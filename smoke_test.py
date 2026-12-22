# -*- coding: utf-8 -*-
"""模板渲染冒烟测试：不依赖数据库，仅验证页面可渲染、未登录可跳转"""
import app as flask_app

c = flask_app.app.test_client()

print("== 未登录访问 ==")
for p in ["/dashboard", "/stations", "/piles", "/orders", "/faults", "/users"]:
    r = c.get(p)
    print(p, "->", r.status_code)

print("== 管理员会话渲染 ==")
with c.session_transaction() as s:
    s.update(user_id=1, username="admin", real_name="管理员", role="admin")
for p in ["/dashboard", "/stations", "/piles", "/orders", "/faults", "/users", "/login", "/register"]:
    r = c.get(p)
    print(p, "->", r.status_code, "bytes=", len(r.data))

print("== 普通用户访问用户管理页 ==")
with c.session_transaction() as s:
    s.update(user_id=2, username="zhangwei", real_name="张伟", role="user")
r = c.get("/users")
print("/users ->", r.status_code)
