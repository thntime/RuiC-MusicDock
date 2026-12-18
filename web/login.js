/* 登录页：只走公开的登录接口，成功后进入主界面。 */

(() => {
  const form = document.getElementById("loginForm");
  const username = document.getElementById("username");
  const password = document.getElementById("password");
  const submit = document.getElementById("loginSubmit");
  const errorBox = document.getElementById("loginError");
  const notice = document.getElementById("loginNotice");

  function showMessage(node, text) {
    node.textContent = text || "";
    node.hidden = !text;
  }

  async function readJson(response) {
    try {
      return await response.json();
    } catch {
      return {};
    }
  }

  async function redirectIfLoggedIn() {
    try {
      const response = await fetch("/api/auth/me", {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (response.ok) window.location.replace("/");
    } catch {
      /* 状态读取失败不挡登录表单 */
    }
  }

  async function loadStatus() {
    try {
      const response = await fetch("/api/auth/status", {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) return;
      const payload = await readJson(response);
      if (!payload.initialized) {
        showMessage(notice, payload.message || "尚未初始化管理员，请检查服务端配置。");
      }
    } catch {
      /* 状态读取失败不挡登录表单 */
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    showMessage(errorBox, "");
    const name = username.value.trim();
    const secret = password.value;
    if (!name || !secret) {
      showMessage(errorBox, "请输入用户名和密码");
      (name ? password : username).focus();
      return;
    }
    submit.disabled = true;
    submit.textContent = "正在登录…";
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ username: name, password: secret }),
      });
      const payload = await readJson(response);
      if (!response.ok) {
        showMessage(
          errorBox,
          typeof payload.detail === "string" ? payload.detail : "登录失败，请稍后重试"
        );
        password.select();
        return;
      }
      window.location.replace("/");
    } catch {
      showMessage(errorBox, "无法连接服务，请稍后重试");
    } finally {
      submit.disabled = false;
      submit.textContent = "登录";
    }
  });

  redirectIfLoggedIn();
  loadStatus();
})();
