/* Forgot-password and reset-password flows. */
(function () {
  'use strict';

  var API_BASE = window.FORELI_API_BASE ||
    (window.location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '');

  var form = document.querySelector('form[data-auth-mode]');
  if (!form) return;

  if (window.location.hostname.indexOf('github.io') !== -1) {
    var card = document.querySelector('.auth-card');
    if (card) {
      var notice = document.createElement('div');
      notice.className = 'auth-notice';
      notice.textContent = 'Static preview — the Foreli backend is not hosted here yet. See the README for deployment.';
      card.insertBefore(notice, form);
    }
  }

  var mode = form.getAttribute('data-auth-mode'); // 'forgot' | 'reset'
  var errorBox = document.getElementById('authError');
  var resultBox = document.getElementById('authResult');
  var submitBtn = form.querySelector('button[type="submit"]');

  function showError(message) { errorBox.textContent = message; errorBox.hidden = false; }
  function clearError() { errorBox.textContent = ''; errorBox.hidden = true; }
  function showResult(message) { resultBox.textContent = message; resultBox.hidden = false; }

  form.querySelectorAll('[data-toggle-password]').forEach(function (toggle) {
    toggle.addEventListener('click', function () {
      var input = toggle.closest('.password-wrap').querySelector('input');
      var showing = input.type === 'text';
      input.type = showing ? 'password' : 'text';
      toggle.textContent = showing ? 'Show' : 'Hide';
    });
  });

  function extractError(data) {
    var d = data && data.detail;
    if (!d) return 'Request failed. Please try again.';
    if (typeof d === 'string') return d;
    if (Array.isArray(d) && d.length && d[0].msg) return d[0].msg;
    return 'Request failed. Please try again.';
  }

  function post(path, body) {
    return fetch(API_BASE + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(body),
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error(extractError(data));
        return data;
      });
    });
  }

  if (mode === 'reset') {
    var tokenInput = document.getElementById('reset-token');
    var token = new URLSearchParams(window.location.hash.slice(1)).get('token');
    if (token) {
      tokenInput.value = token;
      document.getElementById('codeField').hidden = true;
      history.replaceState(null, '', location.pathname);
    }
  } else {
    fetch(API_BASE + '/api/auth/recovery-options', { cache: 'no-store' })
      .then(function (res) { return res.json(); })
      .then(function (options) { form.hidden = !options.email; })
      .catch(function () { form.hidden = true; });
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    clearError();

    if (mode === 'forgot') {
      var email = (form.querySelector('input[name="email"]').value || '').trim();
      if (!email || email.indexOf('@') < 1 || email.indexOf('.') < 0) {
        showError('Enter a valid email address.');
        return;
      }
      submitBtn.disabled = true;
      submitBtn.textContent = 'Sending…';
      post('/api/auth/forgot', { email: email })
        .then(function () {
          showResult('If this email is registered, check your inbox for a single-use link. It expires in 30 minutes.');
          submitBtn.disabled = false;
          submitBtn.textContent = 'Send reset link';
        })
        .catch(function (err) {
          showError(err.message);
          submitBtn.disabled = false;
          submitBtn.textContent = 'Send reset link';
        });
      return;
    }

    // Reset mode.
    var tokenField = form.querySelector('input[name="token"]');
    var token = tokenField.value.trim();
    var password = form.querySelector('input[name="password"]').value || '';
    var confirmInput = form.querySelector('input[name="confirm"]');
    if (!token) { showError('Enter your recovery code or reopen the email link.'); return; }
    if (password.length < 8) { showError('Password must be at least 8 characters.'); return; }
    if (confirmInput && password !== (confirmInput.value || '')) {
      showError('Passwords do not match.');
      return;
    }
    submitBtn.disabled = true;
    submitBtn.textContent = 'Updating…';
    post('/api/auth/reset', { token: token, password: password })
      .then(function () {
        submitBtn.textContent = 'Password updated ✓';
        form.reset();
        showResult('Password updated. Sign in and save a fresh recovery code.');
        setTimeout(function () { window.location.href = 'login.html'; }, 900);
      })
      .catch(function (err) {
        document.getElementById('codeField').hidden = false;
        showError(err.message);
        submitBtn.disabled = false;
        submitBtn.textContent = 'Set new password';
      });
  });
})();
