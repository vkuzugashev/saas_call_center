/*
 * Веб-телефон на JsSIP (ТЗ п.6.2).
 *
 * Учётка не вводится руками и не лежит в шаблоне: она приходит с
 * /webphone/credentials/<exten>, где фильтруется по tenant_id из сессии.
 * Поэтому JS не знает ни чужих номеров, ни паролей — только свой.
 *
 * Порядок отладки, если не зазвонит (ТЗ п.12 — сначала TLS и DNS, потом JS):
 *   1. WSS_URL резолвится с машины клиента?
 *   2. Сертификат на 8089 валидный (не самоподписанный)?
 *   3. И только потом — JsSIP.
 */
(function () {
  'use strict';

  const log = document.getElementById('log');
  const stateEl = document.getElementById('state');
  const btnHangup = document.getElementById('btn_hangup');
  if (!log) return;

  let ua = null;
  let session = null;

  function say(msg) {
    log.textContent += new Date().toLocaleTimeString() + '  ' + msg + '\n';
    log.scrollTop = log.scrollHeight;
  }

  function setState(text, cls) {
    stateEl.textContent = text;
    stateEl.className = 'badge text-bg-' + cls;
  }

  function cleanup() {
    btnHangup.disabled = true;
    session = null;
  }

  function bindSession(s) {
    session = s;
    ['accepted', 'confirmed', 'progress'].forEach(function (ev) {
      s.on(ev, function () { say(ev); });
    });
    s.on('ended', function () { say('ended'); cleanup(); });
    s.on('failed', function (e) {
      say('failed: ' + (e && e.originator ? e.originator : '?'));
      cleanup();
    });
    const audio = document.getElementById('remote');
    if (audio && s.connection && s.connection.getRemoteStreams) {
      audio.srcObject = s.connection.getRemoteStreams()[0] || null;
    }
    btnHangup.disabled = false;
  }

  document.getElementById('btn_reg').onclick = async function () {
    const exten = document.getElementById('exten').value;
    if (!exten) { say('нет номера в списке'); return; }

    let creds;
    try {
      const r = await fetch('/webphone/credentials/' + encodeURIComponent(exten),
                            {credentials: 'same-origin'});
      if (!r.ok) {
        const body = await r.json().catch(function () { return {}; });
        say('учётка недоступна: ' + (body.error || ('HTTP ' + r.status)));
        return;
      }
      creds = await r.json();
    } catch (e) {
      say('не удалось получить учётку: ' + e);
      return;
    }

    if (ua) { try { ua.stop(); } catch (e) { /* уже остановлен */ } }

    const socket = new JsSIP.WebSocketInterface(creds.ws_uri);
    ua = new JsSIP.UA({
      sockets: [socket],
      uri: 'sip:' + creds.extension + '@' + location.hostname,
      password: creds.password,
      display_name: creds.caller_id,
      // session_timers=false: без поддержки UPDATE у Asterisk звонок
      // сбрасывается по таймеру на середине разговора.
      session_timers: false,
      user_agent: 'scc-webphone',
    });

    ua.on('connecting', function () { setState('подключение…', 'warning'); });
    ua.on('connected', function () {
      setState('зарегистрирован', 'success');
      say('WSS connected');
    });
    ua.on('disconnected', function () { setState('нет связи', 'danger'); });
    ua.on('registered', function () { say('REGISTER ok'); });
    ua.on('unregistered', function () { setState('не подключён', 'secondary'); });
    ua.on('registrationFailed', function (e) {
      setState('ошибка регистрации', 'danger');
      say('registrationFailed: ' + (e.cause || '?') +
          '. Проверьте сертификат на 8089: браузер не примет самоподписанный.');
    });

    ua.on('newRTCSession', function (data) {
      bindSession(data.session);
      if (data.originator === 'remote') {
        const answer = window.confirm('Входящий на ' + creds.extension +
                                      '. Ответить?');
        if (answer) {
          data.session.answer({mediaConstraints: {audio: true, video: false}});
        } else {
          data.session.terminate({status_code: 486, reason_phrase: 'Busy Here'});
        }
      }
    });

    ua.start();
    say('регистрирую ' + creds.extension + ' на ' + creds.ws_uri);
  };

  document.getElementById('btn_unreg').onclick = function () {
    if (ua) { ua.stop(); ua = null; }
    cleanup();
    setState('не подключён', 'secondary');
  };

  document.getElementById('btn_call').onclick = function () {
    if (!ua || !ua.isRegistered()) { say('сначала зарегистрируйтесь'); return; }
    const to = document.getElementById('target').value.trim();
    if (!to) { say('введите номер'); return; }
    try {
      bindSession(ua.call('sip:' + to + '@' + location.hostname, {
        mediaConstraints: {audio: true, video: false},
        rtcOfferConstraints: {offerToReceiveAudio: 1, offerToReceiveVideo: 0},
      }));
      say('звонок ' + to);
    } catch (e) {
      say('ошибка вызова: ' + e);
    }
  };

  btnHangup.onclick = function () {
    if (session) { session.terminate(); }
    cleanup();
  };
})();
