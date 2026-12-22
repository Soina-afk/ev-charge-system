// 公共前端脚本
const App = {
  _toastTimer: null,

  // 统一请求封装
  async api(url, method = "GET", body = null) {
    const opt = { method, headers: {} };
    if (body !== null) {
      opt.headers["Content-Type"] = "application/json";
      opt.body = JSON.stringify(body);
    }
    let resp;
    try {
      resp = await fetch(url, opt);
    } catch (err) {
      App.toast("网络连接失败，请检查服务是否启动", "error");
      throw err;
    }
    if (resp.status === 401) {
      window.location.href = "/login";
      throw new Error("未登录");
    }
    let json;
    try {
      json = await resp.json();
    } catch {
      App.toast("服务器响应异常，请稍后重试", "error");
      throw new Error("响应解析失败");
    }
    return json;
  },

  toast(msg, type = "") {
    const t = document.getElementById("toast");
    if (!t) return;
    if (App._toastTimer) clearTimeout(App._toastTimer);
    t.textContent = msg;
    t.className = "show" + (type === "error" ? " error" : type === "success" ? " success" : "");
    App._toastTimer = setTimeout(() => { t.className = ""; }, 2400);
  },

  // 状态 -> 徽章样式
  badge(status) {
    const map = {
      "空闲": "b-green", "营业": "b-green", "已完成": "b-green", "成功": "b-green",
      "未使用": "b-green", "已维修": "b-teal", "已支付": "b-green",
      "占用": "b-blue", "充电中": "b-blue",
      "故障": "b-red", "待处理": "b-red", "退款": "b-red", "已退款": "b-red",
      "未支付": "b-red",
      "维护": "b-amber", "待支付": "b-amber",
      "已使用": "b-gray", "已过期": "b-gray",
    };
    const cls = map[status] || "b-gray";
    return `<span class="badge ${cls}">${App.esc(status || "-")}</span>`;
  },

  money(v) {
    return Number(v || 0).toFixed(2);
  },

  esc(str) {
    if (str === null || str === undefined) return "";
    return String(str).replace(/[&<>"']/g, s => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[s]));
  },

  clearErrors(scope) {
    const root = typeof scope === "string" ? document.getElementById(scope) : (scope || document);
    if (!root) return;
    root.querySelectorAll(".err-msg").forEach(el => (el.textContent = ""));
  },

  openModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.add("show");
  },

  closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove("show");
  },

  // 登录退出
  async logout() {
    try {
      await App.api("/api/logout", "POST");
    } catch {
      // 忽略网络异常，直接跳转登录页
    }
    sessionStorage.removeItem("unpaidReminded");
    window.location.href = "/login";
  },

  // 页面初始化：菜单高亮 + 角色控制 + 弹窗点击遮罩/ESC关闭
  init() {
    const path = location.pathname;
    document.querySelectorAll(".side-nav a").forEach(a => {
      if (a.getAttribute("href") === path) a.classList.add("active");
    });
    if (window.ME && window.ME.role !== "admin") {
      document.querySelectorAll("[data-admin]").forEach(el => (el.style.display = "none"));
    }
    document.querySelectorAll(".modal-mask").forEach(mask => {
      mask.addEventListener("click", e => {
        if (e.target === mask && mask.id !== "finishModal") {
          mask.classList.remove("show");
        }
      });
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal-mask.show").forEach(m => {
          if (m.id === "finishModal" && typeof closeFinish === "function") closeFinish();
          else m.classList.remove("show");
        });
      }
    });
  }
};

document.addEventListener("DOMContentLoaded", App.init);
