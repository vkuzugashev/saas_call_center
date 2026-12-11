window.addEventListener("DOMContentLoaded", () => {
  const messages = document.createElement("ul");
  document.body.appendChild(messages);

  // Токен берём у консоли: tenant_id подписан сервером и берётся из сессии.
  // Ранее WebSocket подключался без аутентификации и получал карточки всех
  // компаний сразу.
  fetch("/ws_token", { credentials: "same-origin" })
    .then((r) => {
      if (!r.ok) throw new Error("ws_token: " + r.status);
      return r.json();
    })
    .then(({ token }) => {
      var host = window.location.host;
      var index = host.lastIndexOf(":");
      if (index != -1) host = host.substring(0, index);

      // Схема следует за страницей: на http-консоли wss подключиться не сможет,
      // на https браузер заблокирует ws как mixed content.
      const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const websocket = new WebSocket(scheme + '://' + host + ':5078/?token=' + token);
      websocket.onmessage = ({ data }) => {
        data = JSON.parse(data);
        console.log(data);
        $("#client_id").val(data.client_id);
        $("#caller").val(data.msisdn);
        $("#rows").empty();
        for (item of data.contracts || []) {
          $("#rows").append(
            `<tr><td>${item.contract}</td><td>${item.status}</td></tr>`
          );
        }
        $("#callModal").modal("show");
      };
      websocket.onclose = (ev) => {
        // 4001 = сервер отклонил токен. Молчать при этом нельзя: оператор
        // будет думать, что всплывашка просто не сработала.
        if (ev.code === 4001) console.error("WS отклонён: нет валидного токена");
      };
    })
    .catch((e) => console.error(e));
});
