/* Foreli quiz — fun onboarding that collects profile data after registration. */
(function () {
  'use strict';

  var API_BASE = window.FORELI_API_BASE ||
    (window.location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '');

  var form = document.getElementById('quizForm');
  if (!form) return;

  var errorBox = document.getElementById('quizError');
  var stepText = document.getElementById('quizStepText');
  var curNum = document.getElementById('quizCur');
  var totalNum = document.getElementById('quizTotal');
  var pctText = document.getElementById('quizPct');
  var fill = document.getElementById('quizProgressFill');
  var prevBtn = document.getElementById('quizPrev');
  var nextBtn = document.getElementById('quizNext');
  var skipLink = document.getElementById('quizSkipLink');
  var titleEl = document.getElementById('quizTitle');
  var subEl = document.getElementById('quizSub');

  var questions = [
    { key: 'city', type: 'text', title: 'Which city are you in?', sub: "Optional. We share this city with the weather provider. You can include a country code, like Noida, IN." },
    { key: 'commute_mode', type: 'choice', title: 'How do you usually commute?', sub: null },
    { key: 'commute_minutes', type: 'number', title: 'How long is your one-way commute?', sub: 'Skip if you don’t commute.' },
    { key: 'work_type', type: 'choice', title: 'What’s your work style?', sub: null },
    { key: 'sleep_hours', type: 'number', title: 'How many hours do you usually sleep?', sub: "Helps us gauge your energy baseline." },
    { key: 'stress_level', type: 'choice', title: 'How stressed do you usually feel?', sub: null },
  ];

  var current = 0;
  var answers = {};

  function showError(msg) {
    errorBox.textContent = msg;
    errorBox.hidden = false;
  }
  function clearError() {
    errorBox.textContent = '';
    errorBox.hidden = true;
  }

  function renderQuestion() {
    clearError();
    var q = questions[current];
    curNum.textContent = current + 1;
    totalNum.textContent = questions.length;
    pctText.textContent = Math.round(((current + 1) / questions.length) * 100) + '%';
    fill.style.width = Math.round(((current + 1) / questions.length) * 100) + '%';
    stepText.textContent = 'Question ' + (current + 1) + ' of ' + questions.length;
    titleEl.textContent = q.title;
    subEl.textContent = q.sub || 'This helps Foreli tailor predictions to your routine.';

    // Hide all questions, show current.
    form.querySelectorAll('.quiz-question').forEach(function (el) {
      el.style.display = 'none';
    });
    var target = form.querySelector('[data-q="' + q.key + '"]');
    if (target) target.style.display = 'block';

    // Restore saved answer.
    restoreAnswer(q);

    prevBtn.style.display = current === 0 ? 'none' : 'inline-flex';
    nextBtn.textContent = current === questions.length - 1 ? 'Finish →' : 'Next →';

    updateChoiceUI(q.key);
  }

  function getChoiceEl(key) {
    return form.querySelector('[data-q="' + key + '"] .quiz-choice');
  }
  function getChoiceInputs(key) {
    return form.querySelectorAll('[data-q="' + key + '"] .quiz-choice');
  }

  function updateChoiceUI(key) {
    var saved = answers[key];
    getChoiceInputs(key).forEach(function (btn) {
      var val = btn.getAttribute('data-val');
      btn.classList.toggle('selected', String(val) === String(saved));
    });
    // Update hidden input.
    var hidden = form.querySelector('input[name="' + key + '"]');
    if (hidden) hidden.value = saved != null ? saved : '';
  }

  function restoreAnswer(q) {
    var saved = answers[q.key];
    if (q.type === 'text' || q.type === 'number') {
      var input = form.elements.namedItem(q.key);
      if (input) input.value = saved != null ? saved : '';
    } else if (q.type === 'choice') {
      updateChoiceUI(q.key);
    }
  }

  function captureAnswer(q) {
    if (q.type === 'text' || q.type === 'number') {
      var input = form.elements.namedItem(q.key);
      var v = input ? input.value.trim() : '';
      answers[q.key] = v === '' ? null : (q.type === 'number' ? parseFloat(v) : v);
    } else if (q.type === 'choice') {
      answers[q.key] = answers[q.key] != null ? answers[q.key] : null;
    }
  }

  // Choice click handling.
  form.addEventListener('click', function (e) {
    var btn = e.target.closest('.quiz-choice');
    if (!btn) return;
    var key = btn.closest('[data-q]').getAttribute('data-q');
    var val = btn.getAttribute('data-val');
    answers[key] = val;
    updateChoiceUI(key);
  });

  prevBtn.addEventListener('click', function () {
    captureAnswer(questions[current]);
    current--;
    renderQuestion();
  });

  nextBtn.addEventListener('click', function () {
    var input = form.elements.namedItem(questions[current].key);
    if (input && !input.reportValidity()) return;
    captureAnswer(questions[current]);
    if (current < questions.length - 1) {
      current++;
      renderQuestion();
    } else {
      submitQuiz();
    }
  });

  skipLink.addEventListener('click', function (e) {
    e.preventDefault();
    window.location.href = 'dashboard.html';
  });

  function submitQuiz() {
    var payload = {};
    Object.keys(answers).forEach(function (k) {
      payload[k] = answers[k] === '' ? null : answers[k];
    });

    if (payload.commute_mode === 'none') payload.commute_minutes = null;
    var btn = nextBtn;
    btn.disabled = true;
    btn.textContent = 'Saving…';

    fetch(API_BASE + '/api/auth/profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(payload),
    })
      .then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          if (!res.ok) throw new Error(data.detail || 'Failed to save profile.');
          return data;
        });
      })
      .then(function () {
        window.location.href = 'dashboard.html';
      })
      .catch(function (err) {
        showError(err.message);
        btn.disabled = false;
        btn.textContent = current === questions.length - 1 ? 'Finish →' : 'Next →';
      });
  }

  nextBtn.disabled = true;
  fetch(API_BASE + '/api/auth/profile', { credentials: 'include' })
    .then(function (res) {
      if (res.status === 401) {
        window.location.href = 'login.html';
        return null;
      }
      if (res.status === 404) return {};
      if (!res.ok) throw new Error('Could not load your profile. Reload to try again.');
      return res.json();
    })
    .then(function (profile) {
      if (!profile) return;
      questions.forEach(function (question) {
        if (profile[question.key] != null) answers[question.key] = profile[question.key];
      });
      nextBtn.disabled = false;
      renderQuestion();
    })
    .catch(function (err) { showError(err.message); });
})();
