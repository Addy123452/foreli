/* Foreli dashboard — connects to the Foreli API. */
(function () {
  'use strict';

  // Runtime API base: same-origin by default; config.js or file:// fallback.
  var API_BASE = window.FORELI_API_BASE ||
    (window.location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '');

  var browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  var PRIORITY_ORDER = { urgent: 0, high: 1, medium: 2, low: 3 };
  var STATUS_LABEL = { todo: 'todo', in_progress: 'in progress', done: 'done', cancelled: 'cancelled' };
  var STATUS_BADGE = { todo: 'todo', in_progress: 'progress', done: 'done', cancelled: 'cancelled' };

  // --- state ---
  var tasks = [];
  var stats = null;
  var predictions = [];
  var predictionAnalytics = null;
  var editingId = null;
  var loadState = 'loading'; // 'loading' | 'ready' | 'error'
  var errorMessage = '';
  var state = { view: 'overview', search: '', status: 'all', priority: 'all', sort: 'due' };

  // --- DOM ---
  function $(sel) { return document.querySelector(sel); }
  var el = {
    sidebar: $('#sidebar'), scrim: $('#scrim'), menuToggle: $('#menuToggle'),
    pageTitle: $('#pageTitle'), pageSubtitle: $('#pageSubtitle'), todayLabel: $('#todayLabel'),
    newTaskBtn: $('#newTaskBtn'),
    statGrid: $('#statGrid'), todayList: $('#todayList'), upcomingList: $('#upcomingList'),
    focusCount: $('#focusCount'), upcomingCount: $('#upcomingCount'),
    riskList: $('#riskList'), predictionsList: $('#predictionsList'),
    refreshPredictionsBtn: $('#refreshPredictionsBtn'),
    predictionAnalytics: $('#predictionAnalytics'),
    taskList: $('#taskList'), taskCount: $('#taskCount'), taskListTitle: $('#taskListTitle'),
    searchInput: $('#searchInput'), statusFilter: $('#statusFilter'),
    priorityFilter: $('#priorityFilter'), sortSelect: $('#sortSelect'),
    modal: $('#taskModal'), modalTitle: $('#modalTitle'), taskForm: $('#taskForm'),
    taskTitle: $('#taskTitle'), taskDescription: $('#taskDescription'),
    taskStatus: $('#taskStatus'), taskPriority: $('#taskPriority'),
    taskDue: $('#taskDue'), taskStart: $('#taskStart'), taskEstimate: $('#taskEstimate'), taskTags: $('#taskTags'),
    saveTaskBtn: $('#saveTaskBtn'), toast: $('#toast'),
    apiStatus: $('#apiStatus'), apiStatusText: $('#apiStatusText'),
    userEmail: $('#userEmail'), logoutBtn: $('#logoutBtn'),
    weatherCard: $('#weatherCard'), weatherCity: $('#weatherCity'),
    weatherIcon: $('#weatherIcon'), weatherTemp: $('#weatherTemp'),
    weatherDesc: $('#weatherDesc'), weatherHigh: $('#weatherHigh'),
    weatherLow: $('#weatherLow'), weatherPop: $('#weatherPop'),
    accidentCard: $('#accidentCard'), accidentLevelBadge: $('#accidentLevelBadge'),
    accidentScore: $('#accidentScore'), accidentFactors: $('#accidentFactors'),
    accidentNote: $('#accidentNote'),
  };

  // --- helpers ---
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function prefersReducedMotion() {
    return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  // Number count-up (rAF, token-guarded so re-renders cancel stale runs).
  var statAnimTokens = {};
  function animateNumber(node, key, from, to, duration) {
    var token = (statAnimTokens[key] || 0) + 1;
    statAnimTokens[key] = token;
    if (prefersReducedMotion() || from === to) { node.textContent = to; return; }
    var start = null;
    function step(ts) {
      if (statAnimTokens[key] !== token) return; // superseded by a newer render
      if (start === null) start = ts;
      var t = Math.min(1, (ts - start) / duration);
      var eased = 1 - Math.pow(1 - t, 3);
      node.textContent = Math.round(from + (to - from) * eased);
      if (t < 1) requestAnimationFrame(step);
      else node.textContent = to;
    }
    requestAnimationFrame(step);
  }

  function parseLocal(iso) {
    // Stored values are naive local ISO strings; new Date() parses them as local time.
    return iso ? new Date(iso) : null;
  }

  function startOfDay(d) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate());
  }

  function dayDiff(d) {
    return Math.round((startOfDay(d) - startOfDay(new Date())) / 86400000);
  }

  function isOverdue(task) {
    if (task.status === 'done' || task.status === 'cancelled') return false;
    if (!task.due_at) return false;
    var d = parseLocal(task.due_at);
    return d && d < new Date();
  }

  function formatDue(task) {
    if (!task.due_at) return { text: 'No due date', cls: '' };
    var d = parseLocal(task.due_at);
    if (!d) return { text: 'Invalid date', cls: '' };
    var diff = dayDiff(d);
    var time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    var monthDay = d.toLocaleDateString([], { month: 'short', day: 'numeric' });
    if (diff === 0) return { text: 'Today · ' + time, cls: 'today' };
    if (diff === 1) return { text: 'Tomorrow · ' + time, cls: '' };
    if (diff === -1) return { text: 'Yesterday · ' + time, cls: 'overdue' };
    if (diff < -1) return { text: 'Overdue · ' + monthDay, cls: 'overdue' };
    return { text: monthDay + ' · ' + time, cls: '' };
  }

  function badge(priority) {
    return '<span class="badge badge-' + esc(priority) + '">' + esc(priority) + '</span>';
  }

  function statusBadge(status) {
    return '<span class="badge badge-' + STATUS_BADGE[status] + '">' + STATUS_LABEL[status] + '</span>';
  }

  function extractError(data) {
    var d = data && data.detail;
    if (!d) return 'Request failed';
    if (typeof d === 'string') return d;
    if (Array.isArray(d)) {
      return d.map(function (e) {
        var loc = e.loc && e.loc.length ? e.loc.join('.') + ': ' : '';
        return loc + (e.msg || 'Invalid value');
      }).join('; ');
    }
    return 'Request failed';
  }

  function api(path, options) {
    options = options || {};
    options.headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
    if (browserZone) options.headers['X-Foreli-Timezone'] = browserZone;
    options.credentials = options.credentials || 'include';
    return fetch(API_BASE + path, options).then(function (res) {
      if (res.status === 204) return null;
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          if (res.status === 401) window.location.href = 'login.html';
          var err = new Error(extractError(data));
          err.status = res.status;
          throw err;
        }
        return data;
      });
    });
  }

  var toastTimer;
  function showToast(message, type) {
    el.toast.textContent = message;
    el.toast.className = 'toast show' + (type === 'error' ? ' error' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.toast.className = 'toast'; }, 3200);
  }

  // --- data loading ---
  function fetchPredictions(force) {
    var request = force ? api('/api/predictions/refresh', { method: 'POST' }) : api('/api/predictions');
    return request.then(function (items) {
      return api('/api/predictions/analytics').then(function (analytics) {
        return [items, analytics];
      });
    });
  }

  function refresh() {
    loadState = 'loading';
    errorMessage = '';
    render();
    return Promise.all([
      api('/api/tasks'),
      api('/api/stats'),
      fetchPredictions(false),
    ])
      .then(function (results) {
        tasks = results[0] || [];
        stats = results[1] || null;
        predictions = results[2][0] || [];
        predictionAnalytics = results[2][1] || null;
        loadState = 'ready';
        render();
      })
      .catch(function (err) {
        loadState = 'error';
        errorMessage = err.message;
        render();
        showToast('Could not reach Foreli backend: ' + err.message, 'error');
      });
  }

  function checkHealth() {
    api('/api/health')
      .then(function (h) {
        if (h.database !== 'connected') throw new Error('Database unavailable');
        el.apiStatus.className = 'api-status ok';
        el.apiStatusText.textContent = 'API connected';
      })
      .catch(function () {
        el.apiStatus.className = 'api-status err';
        el.apiStatusText.textContent = 'API offline';
      });
  }

  function checkAuth() {
    api('/api/auth/me')
      .then(function (user) {
        if (el.userEmail) el.userEmail.textContent = user.email;
        loadWeatherAndRisk();
      })
      .catch(function () {
        // Not authenticated — go to login.
        window.location.href = 'login.html';
      });
  }

  // --- Weather & accident risk ---

  function loadWeatherAndRisk() {
    var refreshButton = $('#retryWeather');
    refreshButton.disabled = true;
    refreshButton.textContent = 'Updating…';
    api('/api/accident-risk/')
      .then(function (r) {
        renderWeather(r.weather, r.weather_note);
        renderAccidentRisk(r);
      })
      .catch(function () {
        renderWeather(null, 'Weather and commute data could not load. Try refreshing.');
        if (el.accidentCard) el.accidentCard.hidden = true;
      }).finally(function () {
        refreshButton.disabled = false;
        refreshButton.textContent = 'Refresh weather';
      });
  }

  function renderWeather(t, note) {
    var card = el.weatherCard;
    if (!card) return;
    card.hidden = false;
    card.querySelector('.weather-display').hidden = !t;
    $('#weatherNote').hidden = !!t;
    $('#weatherNote').textContent = note || '';
    el.weatherCity.textContent = '';
    $('#weatherSource').replaceChildren();
    $('#weatherOutlook').replaceChildren();
    if (!t) return;
    var source = document.createElement('a');
    source.href = t.source === 'Open-Meteo' ? 'https://open-meteo.com/' : 'https://openweathermap.org/';
    source.textContent = 'Weather data by ' + t.source;
    source.target = '_blank';
    source.rel = 'noopener noreferrer';
    $('#weatherSource').append(source);
    var unit = t.units === 'imperial' ? '°F' : '°C';
    $('#weatherOutlook').innerHTML = (t.outlook || []).map(function (day) {
      var label = new Date(day.date + 'T12:00').toLocaleDateString(undefined, { weekday: 'short', day: 'numeric' });
      return '<article class="outlook-day"><strong>' + esc(label) + '</strong>' +
        '<span class="outlook-icon" aria-hidden="true">' + weatherIconEmoji(day.icon) + '</span>' +
        '<span>' + esc(day.description) + '</span><b>' + Math.round(day.temp_max) + '° / ' +
        Math.round(day.temp_min) + '°</b><span>' + (day.pop == null ? '—' : Number(day.pop) + '% precip.') + '</span></article>';
    }).join('');
    var icon = el.weatherIcon;
    if (icon) {
      icon.textContent = weatherIconEmoji(t.icon);
    }
    if (el.weatherCity) el.weatherCity.textContent = [t.city, t.country, t.date].filter(Boolean).join(' · ');
    if (el.weatherTemp) el.weatherTemp.textContent = t.temp_max != null ? Math.round(t.temp_max) + unit : '–°';
    if (el.weatherDesc) el.weatherDesc.textContent = t.description || '–';
    if (el.weatherHigh) el.weatherHigh.textContent = t.temp_max != null ? Math.round(t.temp_max) + '°' : '–°';
    if (el.weatherLow) el.weatherLow.textContent = t.temp_min != null ? Math.round(t.temp_min) + '°' : '–°';
    if (el.weatherPop) el.weatherPop.textContent = t.pop != null ? t.pop + '%' : '–%';
  }

  function weatherIconEmoji(code) {
    if (!code) return '◐';
    var c = code.toLowerCase();
    if (c.includes('01')) return '☀️';
    if (c.includes('02') || c.includes('03') || c.includes('04')) return '⛅';
    if (c.includes('09') || c.includes('10')) return '🌧️';
    if (c.includes('11')) return '⛈️';
    if (c.includes('13')) return '❄️';
    if (c.includes('50')) return '🌫️';
    return '◐';
  }

  function renderAccidentRisk(r) {
    var card = el.accidentCard;
    if (!card) return;
    card.hidden = false;

    var badge = el.accidentLevelBadge;
    var scoreEl = el.accidentScore;
    var factorsEl = el.accidentFactors;
    var noteEl = el.accidentNote;

    if (badge) {
      badge.textContent = r.level;
      badge.className = r.score == null ? 'risk-badge' : 'risk-badge risk-' + r.level;
    }
    if (scoreEl) scoreEl.parentElement.hidden = r.score == null;
    if (scoreEl) scoreEl.textContent = r.score != null ? r.score : '–';
    if (factorsEl) {
      factorsEl.innerHTML = (r.factors || []).map(function (f) {
        return '<li>' + esc(f) + '</li>';
      }).join('');
    }
    if (noteEl) noteEl.textContent = r.note || '';

    var link = $('#editCommute');
    if (link) link.hidden = false;
  }

  // --- render ---
  function render() {
    renderTopbar();
    if (state.view === 'overview') renderOverview();
    else if (state.view === 'tasks') renderTasks();
    else renderPredictionsView();
  }

  function renderTopbar() {
    var titles = {
      overview: ['Overview', 'Your day, at a glance.'],
      tasks: ['Tasks', 'Plan, prioritize, and stay on top of it.'],
      predictions: ['Predictions', 'Anticipate what could go wrong — and why.'],
    };
    el.pageTitle.textContent = titles[state.view][0];
    el.pageSubtitle.textContent = titles[state.view][1];
    el.todayLabel.textContent = new Date().toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' });
  }

  function renderOverview() {
    renderStats();
    renderFocusList();
    renderUpcomingList();
    renderRisk();
  }

  var statsStaggered = false;
  var lastStatValues = {};

  function renderStats() {
    var cards = [
      { key: 'due_today', label: 'Due today', icon: '◷', cls: 'today' },
      { key: 'overdue', label: 'Overdue', icon: '⚠', cls: 'overdue' },
      { key: 'completed_today', label: 'Completed today', icon: '✓', cls: 'completed' },
      { key: 'due_next7', label: 'Next 7 days', icon: '◈', cls: 'upcoming' },
    ];
    var loading = loadState === 'loading';
    var html = cards.map(function (c) {
      var value = '…';
      if (loadState === 'ready' && stats) value = stats[c.key];
      else if (loadState === 'error') value = '—';
      return '<article class="stat ' + c.cls + '">' +
        '<div class="stat-icon">' + c.icon + '</div>' +
        '<div class="stat-value' + (loading ? ' is-loading' : '') + '" data-stat="' + c.key + '">' + value + '</div>' +
        '<div class="stat-label">' + c.label + '</div>' +
        '</article>';
    }).join('');
    el.statGrid.innerHTML = html;

    if (loadState !== 'ready' || !stats) return;

    // Entrance stagger — once, on the first ready render.
    if (!statsStaggered && !prefersReducedMotion()) {
      statsStaggered = true;
      el.statGrid.classList.add('animate-stagger');
      setTimeout(function () { el.statGrid.classList.remove('animate-stagger'); }, 1400);
    }

    // Count numbers up (from 0 on first load, from previous values after that).
    cards.forEach(function (c, i) {
      var node = el.statGrid.querySelector('[data-stat="' + c.key + '"]');
      if (!node) return;
      var target = Number(stats[c.key]) || 0;
      var from = lastStatValues[c.key];
      lastStatValues[c.key] = target;
      if (from === undefined) from = 0;
      if (from === target || prefersReducedMotion()) {
        node.textContent = target;
        return;
      }
      setTimeout(function () { animateNumber(node, c.key, from, target, 600); }, 60 + i * 70);
    });
  }

  function focusTasks() {
    var now = new Date();
    return tasks.filter(function (t) {
      if (t.status === 'done' || t.status === 'cancelled') return false;
      if (!t.due_at) return false;
      var d = parseLocal(t.due_at);
      return d && (d < now || dayDiff(d) === 0);
    }).sort(byDue);
  }

  function upcomingTasks() {
    var now = new Date();
    return tasks.filter(function (t) {
      if (t.status === 'done' || t.status === 'cancelled') return false;
      if (!t.due_at) return false;
      var d = parseLocal(t.due_at);
      return d && d >= startOfDay(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1));
    }).sort(byDue);
  }

  function byDue(a, b) {
    var ad = a.due_at || '9999', bd = b.due_at || '9999';
    return ad < bd ? -1 : ad > bd ? 1 : 0;
  }

  function renderFocusList() {
    var items = focusTasks();
    el.focusCount.textContent = items.length ? items.length + ' task' + (items.length > 1 ? 's' : '') : '';
    el.todayList.innerHTML = buildList(items, { compact: true, empty: 'Nothing due right now. Enjoy the calm.', overdue: true });
  }

  function renderUpcomingList() {
    var items = upcomingTasks().slice(0, 8);
    var all = upcomingTasks();
    el.upcomingCount.textContent = all.length > 8 ? 'showing 8 of ' + all.length : '';
    el.upcomingList.innerHTML = buildList(items, { compact: true, empty: 'No upcoming tasks scheduled.' });
  }

  function renderTasks() {
    var filtered = filterTasks();
    el.taskListTitle.textContent = 'All tasks';
    el.taskCount.textContent = filtered.length ? filtered.length + ' task' + (filtered.length > 1 ? 's' : '') : '';
    el.taskList.innerHTML = buildList(filtered, { compact: false, empty: 'No tasks match your filters.' });
  }

  function buildList(items, opts) {
    if (loadState === 'loading') {
      return '<li class="placeholder"><div class="spinner"></div>Loading…</li>';
    }
    if (loadState === 'error') {
      return '<li class="placeholder error">' + esc(errorMessage) +
        '<br><span class="retry" data-action="retry">Retry</span></li>';
    }
    if (!items.length) {
      return '<li class="placeholder"><div class="ghost">' + (opts.emptyGlyph || '✧') + '</div>' + esc(opts.empty) + '</li>';
    }
    return items.map(function (t) { return taskItem(t, opts); }).join('');
  }

  function taskItem(t, opts) {
    var due = formatDue(t);
    var doneCls = t.status === 'done' ? ' done' : '';
    var tags = (t.tags || []).map(function (tag) {
      return '<span class="badge badge-tag">#' + esc(tag) + '</span>';
    }).join('');
    var actions = opts.compact ? '' :
      '<div class="task-actions">' +
      '<button class="icon-btn" data-action="edit" data-id="' + t.id + '" aria-label="Edit">✎</button>' +
      '<button class="icon-btn danger" data-action="delete" data-id="' + t.id + '" aria-label="Delete">✕</button>' +
      '</div>';
    return '<li class="task' + doneCls + '" data-id="' + t.id + '">' +
      '<button class="check" data-action="toggle" data-id="' + t.id + '" aria-label="Toggle complete">✓</button>' +
      '<div class="task-body">' +
      '<div class="task-title">' + esc(t.title) + '</div>' +
      '<div class="task-meta">' +
      (t.due_at ? '<span class="due ' + due.cls + '">◷ ' + esc(due.text) + '</span>' : '') +
      badge(t.priority) +
      statusBadge(t.status) +
      tags +
      '</div>' +
      '</div>' +
      actions +
      '</li>';
  }

  function filterTasks() {
    var q = state.search.toLowerCase();
    var list = tasks.filter(function (t) {
      if (state.status !== 'all' && t.status !== state.status) return false;
      if (state.priority !== 'all' && t.priority !== state.priority) return false;
      if (q) {
        var hay = (t.title + ' ' + (t.description || '') + ' ' + (t.tags || []).join(' ')).toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    });
    var sort = state.sort;
    list.sort(function (a, b) {
      if (sort === 'priority') {
        var p = PRIORITY_ORDER[a.priority] - PRIORITY_ORDER[b.priority];
        if (p !== 0) return p;
        return byDue(a, b);
      }
      if (sort === 'created') {
        return (b.created_at || '') < (a.created_at || '') ? -1 : 1;
      }
      return byDue(a, b);
    });
    return list;
  }

  // --- predictions ---
  var RISK_ORDER = { high: 0, medium: 1, low: 2 };
  var TYPE_LABEL = {
    overload: 'Workload overload',
    workload: 'Heavy week',
    conflict: 'Schedule conflict',
    delay: 'Delay risk',
    missed: 'Deadline pattern',
    slowdown: 'Pace change',
  };

  function riskBadge(level) {
    return '<span class="risk risk-' + esc(level) + '">' + esc(level) + '</span>';
  }

  function relativeTime(iso) {
    var d = parseLocal(iso);
    if (!d) return '';
    var s = Math.floor((new Date() - d) / 1000);
    if (s < 60) return 'just now';
    var m = Math.floor(s / 60);
    if (m < 60) return m + 'm ago';
    var h = Math.floor(m / 60);
    if (h < 24) return h + 'h ago';
    return Math.floor(h / 24) + 'd ago';
  }

  function feedbackRow(p) {
    var opts = [
      { key: 'accurate', label: '✓ Accurate' },
      { key: 'partial', label: '◐ Partial' },
      { key: 'inaccurate', label: '✕ Inaccurate' },
    ];
    var btns = opts.map(function (o) {
      var sel = p.feedback === o.key ? ' selected' : '';
      return '<button class="fb-btn' + sel + '" data-action="feedback" data-id="' + p.id + '" data-feedback="' + o.key + '">' + o.label + '</button>';
    }).join('');
    var note = p.feedback
      ? '<span class="fb-note">You rated this <b>' + esc(p.feedback) + '</b></span>'
      : '<span class="fb-note">Was this accurate?</span>';
    return '<div class="pred-feedback">' + note + '<div class="fb-actions">' + btns + '</div></div>';
  }

  // Propose a later gap only for explicit overlaps, never move a task silently.
  function conflictOption(p) {
    if (p.type !== 'conflict' || p.status !== 'active') return '';
    var now = Date.now();
    var slots = tasks.filter(function (task) {
      return task.estimated_minutes && ['todo', 'in_progress'].includes(task.status) &&
        (task.scheduled_at || task.due_at);
    }).map(function (task) {
      var duration = task.estimated_minutes * 60000;
      var start = task.scheduled_at ? +parseLocal(task.scheduled_at) : +parseLocal(task.due_at) - duration;
      return {task: task, start: start, end: start + duration, duration: duration};
    }).sort(function (a, b) { return a.start - b.start; });
    var pair = slots.filter(function (slot) {
      return slot.task.scheduled_at && p.related_task_ids.includes(slot.task.id);
    });
    if (pair.length !== 2 || pair[1].start >= pair[0].end) return '';
    pair.sort(function (a, b) {
      return PRIORITY_ORDER[b.task.priority] - PRIORITY_ORDER[a.task.priority] || b.start - a.start;
    });
    for (var slot of pair) {
      if (slot.task.status !== 'todo' || slot.start < now) continue;
      var proposed = Math.ceil(slot.start / 60000) * 60000;
      for (var other of slots) {
        if (other === slot || other.end <= proposed) continue;
        if (proposed + slot.duration <= other.start) break;
        proposed = Math.ceil(other.end / 60000) * 60000;
      }
      var finish = proposed + slot.duration;
      if (slot.task.due_at && finish > +parseLocal(slot.task.due_at)) continue;
      if (new Date(finish - 1).toDateString() !== new Date(slot.start).toDateString()) continue;
      var label = new Date(proposed).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      return '<button class="slot-action" type="button" data-action="reschedule" data-id="' +
        slot.task.id + '" data-start="' + toInputValue(new Date(proposed)) + '">Review moving ' +
        esc(slot.task.title) + ' to ' + esc(label) + ' →</button>';
    }
    return '';
  }

  function predictionItem(p, compact) {
    var typeLabel = TYPE_LABEL[p.type] || p.type;
    if (compact) {
      return '<li class="prediction compact">' +
        riskBadge(p.risk_level) +
        '<div class="pred-body"><div class="pred-title">' + esc(p.title) + '</div>' +
        '<div class="pred-sub">' + esc(typeLabel) + '</div></div></li>';
    }
    var prob = p.probability != null ? '<span class="pred-prob">~' + Math.round(p.probability * 100) + '%</span>' : '';
    var factors = (p.factors || []).map(function (f) {
      return '<span class="badge badge-tag">' + esc(f) + '</span>';
    }).join('');
    var rec = p.recommendation ? '<p class="pred-recommendation">→ ' + esc(p.recommendation) + '</p>' : '';
    var foot = [];
    if (p.horizon) foot.push('<span class="pred-meta">◷ ' + esc(p.horizon) + '</span>');
    if (p.related_task_ids && p.related_task_ids.length) foot.push('<span class="pred-meta">' + p.related_task_ids.length + ' related task(s)</span>');
    foot.push('<span class="pred-meta">created ' + relativeTime(p.created_at) + '</span>');
    return '<li class="prediction">' +
      '<div class="pred-head">' + riskBadge(p.risk_level) +
      '<span class="pred-type">' + esc(typeLabel) + '</span>' + prob + '</div>' +
      '<div class="pred-title">' + esc(p.title) + '</div>' +
      '<p class="pred-explanation">' + esc(p.explanation) + '</p>' +
      (factors ? '<div class="pred-factors">' + factors + '</div>' : '') +
      rec + conflictOption(p) +
      '<div class="pred-foot">' + foot.join('') + '</div>' +
      feedbackRow(p) +
      '</li>';
  }

  function sortPredictions(list) {
    return list.slice().sort(function (a, b) {
      return (RISK_ORDER[a.risk_level] ?? 2) - (RISK_ORDER[b.risk_level] ?? 2);
    });
  }

  function renderRisk() {
    if (loadState === 'loading') {
      el.riskList.innerHTML = '<li class="placeholder"><div class="spinner"></div>Analyzing…</li>';
      return;
    }
    if (loadState === 'error') {
      el.riskList.innerHTML = '<li class="placeholder error">' + esc(errorMessage) + '<br><span class="retry" data-action="retry">Retry</span></li>';
      return;
    }
    var top = sortPredictions(predictions).slice(0, 3);
    if (!top.length) {
      el.riskList.innerHTML = '<li class="placeholder"><div class="ghost">✧</div>No risk signals right now.</li>';
      return;
    }
    el.riskList.innerHTML = top.map(function (p) { return predictionItem(p, true); }).join('');
  }

  function liveDeadlines(a) {
    var live = a.live_deadlines;
    if (!live) return '';
    var history = a.deadline_replay.completed;
    var detail = history < 3
      ? 'Finish ' + (3 - history) + ' more tasks with a due date to start tracking new deadlines.'
      : 'New tasks with future deadlines get an estimate based on your history. The first completion determines the result.';
    if (live.accuracy != null) {
      detail = Math.round(100 * live.accuracy) + '% correctly classified as late or on time. Brier score ' +
        live.brier + ' vs ' + live.baseline_brier + ' for your historical rate. Lower is better.';
    }
    return '<section id="liveDeadlines"><div><strong>Live deadline results</strong>' +
      '<span>' + live.pending + ' pending · ' + live.evaluated + ' scored</span></div>' +
      (live.accuracy == null ? '<progress aria-label="Outcomes needed to report accuracy" value="' +
        live.evaluated + '" max="' + live.minimum_evaluation + '"></progress>' : '') +
      '<p>' + esc(detail) + (live.accuracy == null ? ' Accuracy appears after ' + live.minimum_evaluation +
      ' scored tasks.' : '') + '</p></section>';
  }

  function renderAnalytics() {
    var a = predictionAnalytics;
    if (!a) { el.predictionAnalytics.innerHTML = ''; return; }
    var avg = a.resolution && a.resolution.avg_hours != null ? a.resolution.avg_hours + 'h' : '—';
    var acc = a.feedback && a.feedback.accuracy != null ? Math.round(a.feedback.accuracy * 100) + '%' : '—';
    var byType = Object.keys(a.by_type || {}).map(function (k) {
      var t = a.by_type[k];
      var rating = t.rated ? t.accurate + '/' + t.rated + ' rated accurate' : 'unrated';
      return '<span class="badge badge-tag">' + esc(TYPE_LABEL[k] || k) + ' · ' + t.total + ' · ' + rating + '</span>';
    }).join('');
    var replay = a.deadline_replay;
    var metric = '';
    if (replay) {
      var result = replay.evaluated >= replay.minimum_evaluation
        ? Math.round(replay.accuracy * 100) + '% correct vs ' +
          Math.round(replay.baseline_accuracy * 100) + '% for the historical rate (' +
          replay.evaluated + ' outcomes). Brier score ' + replay.brier + ' vs ' + replay.baseline_brier + ' (lower is better).'
        : 'Collecting history · ' + replay.evaluated + ' of ' + replay.minimum_evaluation + ' outcomes evaluated.';
      metric = '<p class="card-hint"><strong>Deadline replay</strong> · ' + esc(result) + '</p>';
    }
    el.predictionAnalytics.innerHTML =
      '<section class="card" style="margin-bottom:16px">' +
      '<div class="card-head"><h2>Prediction analytics</h2><span class="card-hint">from stored predictions</span></div>' +
      '<div class="stat-grid">' +
      '<article class="stat today"><div class="stat-value">' + a.total + '</div><div class="stat-label">total</div></article>' +
      '<article class="stat completed"><div class="stat-value">' + a.active + '</div><div class="stat-label">active</div></article>' +
      '<article class="stat upcoming"><div class="stat-value">' + a.resolved + '</div><div class="stat-label">resolved</div></article>' +
      '<article class="stat overdue"><div class="stat-value">' + acc + '</div><div class="stat-label">rated accurate</div></article>' +
      '</div>' +
      (byType ? '<div class="pred-factors">' + byType + '</div>' : '') +
      liveDeadlines(a) + metric + '<p class="card-hint">Avg time to resolve: ' + avg + '. ' + esc(a.note) + '</p>' +
      '</section>';
  }

  function renderPredictionsView() {
    renderAnalytics();
    if (loadState === 'loading') {
      el.predictionsList.innerHTML = '<li class="placeholder"><div class="spinner"></div>Generating predictions…</li>';
      return;
    }
    if (loadState === 'error') {
      el.predictionsList.innerHTML = '<li class="placeholder error">' + esc(errorMessage) + '<br><span class="retry" data-action="retry">Retry</span></li>';
      return;
    }
    var list = sortPredictions(predictions);
    if (!list.length) {
      el.predictionsList.innerHTML = '<li class="placeholder"><div class="ghost">◈</div>No predictions right now.<br><span style="opacity:.85">Add tasks with due dates and time estimates so Foreli has real data to analyze.</span></li>';
      return;
    }
    el.predictionsList.innerHTML = list.map(function (p) { return predictionItem(p, false); }).join('');
  }

  function refreshPredictions() {
    var btn = el.refreshPredictionsBtn;
    btn.disabled = true;
    btn.textContent = '↻ Refreshing…';
    fetchPredictions(true)
      .then(function (res) {
        predictions = res[0] || [];
        predictionAnalytics = res[1] || null;
        renderPredictionsView();
        renderRisk();
        showToast('Predictions refreshed');
      })
      .catch(function (err) { showToast(err.message, 'error'); })
      .then(function () { btn.disabled = false; btn.textContent = '↻ Refresh'; });
  }

  function submitFeedback(id, choice) {
    api('/api/predictions/' + id + '/feedback', {
      method: 'POST',
      body: JSON.stringify({ feedback: choice }),
    })
      .then(function () {
        return fetchPredictions(false);
      })
      .then(function (res) {
        predictions = res[0] || [];
        predictionAnalytics = res[1] || null;
        renderPredictionsView();
        renderRisk();
        showToast('Feedback recorded');
      })
      .catch(function (err) { showToast(err.message, 'error'); });
  }

  // --- modal ---
  var closeTimer = null;

  function hideModal() {
    clearTimeout(closeTimer);
    el.modal.classList.remove('closing');
    el.modal.hidden = true;
    document.body.style.overflow = '';
  }

  function openCreate() {
    clearTimeout(closeTimer);
    editingId = null;
    el.modalTitle.textContent = 'New task';
    el.saveTaskBtn.textContent = 'Create task';
    el.taskForm.reset();
    el.taskStatus.value = 'todo';
    el.taskPriority.value = 'medium';
    el.modal.classList.remove('closing');
    el.modal.hidden = false;
    document.body.style.overflow = 'hidden';
    el.taskTitle.focus();
  }

  function openEdit(id) {
    var t = tasks.find(function (x) { return x.id === id; });
    if (!t) return;
    clearTimeout(closeTimer);
    editingId = id;
    el.modalTitle.textContent = 'Edit task';
    el.saveTaskBtn.textContent = 'Save changes';
    el.taskTitle.value = t.title || '';
    el.taskDescription.value = t.description || '';
    el.taskStatus.value = t.status || 'todo';
    el.taskPriority.value = t.priority || 'medium';
    el.taskStart.value = t.scheduled_at ? toInputValue(t.scheduled_at) : '';
    el.taskDue.value = t.due_at ? toInputValue(t.due_at) : '';
    el.taskEstimate.value = t.estimated_minutes != null ? t.estimated_minutes : '';
    el.taskTags.value = (t.tags || []).join(', ');
    el.modal.classList.remove('closing');
    el.modal.hidden = false;
    document.body.style.overflow = 'hidden';
    el.taskTitle.focus();
  }

  function closeModal() {
    if (el.modal.hidden) return;
    if (prefersReducedMotion()) { hideModal(); return; }
    clearTimeout(closeTimer);
    el.modal.classList.add('closing');
    closeTimer = setTimeout(hideModal, 180);
  }

  function toInputValue(iso) {
    var d = parseLocal(iso);
    if (!d) return '';
    function p(n) { return String(n).padStart(2, '0'); }
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + 'T' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function setSubmitBusy(busy) {
    el.saveTaskBtn.disabled = busy;
    el.saveTaskBtn.textContent = busy ? 'Saving…' : (editingId ? 'Save changes' : 'Create task');
  }

  function handleSubmit(e) {
    e.preventDefault();
    if (el.modal.hidden || el.modal.classList.contains('closing') || el.saveTaskBtn.disabled) return;
    if (!el.taskForm.reportValidity()) return;
    var title = el.taskTitle.value.trim();
    if (!title) { showToast('Please enter a title.', 'error'); el.taskTitle.focus(); return; }
    var payload = {
      title: title,
      description: el.taskDescription.value.trim() || null,
      status: el.taskStatus.value,
      priority: el.taskPriority.value,
      scheduled_at: el.taskStart.value ? el.taskStart.value + ':00' : null,
      due_at: el.taskDue.value ? el.taskDue.value + ':00' : null,
      estimated_minutes: el.taskEstimate.value ? parseInt(el.taskEstimate.value, 10) : null,
      tags: el.taskTags.value.split(',').map(function (s) { return s.trim(); }).filter(Boolean),
    };
    setSubmitBusy(true);
    var req = editingId
      ? api('/api/tasks/' + editingId, { method: 'PATCH', body: JSON.stringify(payload) })
      : api('/api/tasks', { method: 'POST', body: JSON.stringify(payload) });
    req.then(function () {
      showToast(editingId ? 'Task updated' : 'Task created');
      closeModal();
      return refresh();
    }).catch(function (err) {
      showToast(err.message, 'error');
    }).then(function () {
      setSubmitBusy(false);
    });
  }

  // --- actions ---
  function toggleTask(id) {
    api('/api/tasks/' + id + '/toggle', { method: 'POST' })
      .then(function () { return refresh(); })
      .catch(function (err) { showToast(err.message, 'error'); });
  }

  function deleteTask(id, btn) {
    if (btn.dataset.arm !== '1') {
      btn.dataset.arm = '1';
      btn.textContent = '?';
      btn.classList.add('danger-armed');
      btn.title = 'Click again to confirm delete';
      setTimeout(function () { resetDelete(btn); }, 3000);
      return;
    }
    api('/api/tasks/' + id, { method: 'DELETE' })
      .then(function () { showToast('Task deleted'); return refresh(); })
      .catch(function (err) { showToast(err.message, 'error'); });
  }

  function resetDelete(btn) {
    btn.dataset.arm = '0';
    btn.textContent = '✕';
    btn.classList.remove('danger-armed');
    btn.title = '';
  }

  function switchView(view) {
    state.view = view;
    document.querySelectorAll('.nav-item').forEach(function (n) {
      n.classList.toggle('active', n.dataset.view === view);
    });
    document.querySelectorAll('.view').forEach(function (v) {
      v.classList.toggle('active', v.id === 'view-' + view);
    });
    closeSidebar();
    render();
    swapTopbarTitle();
  }

  // Animate the topbar title only on view switches (not on data refreshes).
  function swapTopbarTitle() {
    var titles = el.pageTitle && el.pageTitle.parentElement;
    if (!titles || prefersReducedMotion()) return;
    titles.classList.remove('swap');
    void titles.offsetWidth; // restart the animation
    titles.classList.add('swap');
    setTimeout(function () { titles.classList.remove('swap'); }, 550);
  }

  // --- scroll progress (rAF, transform only) ---
  var scrollProgressEl = $('#scrollProgress');
  var scrollFrameQueued = false;
  function updateScrollProgress() {
    scrollFrameQueued = false;
    if (!scrollProgressEl) return;
    var max = document.documentElement.scrollHeight - window.innerHeight;
    var p = max > 0 ? Math.min(1, (window.scrollY || 0) / max) : 0;
    scrollProgressEl.style.transform = 'scaleX(' + p + ')';
  }
  function queueScrollFrame() {
    if (!scrollFrameQueued) {
      scrollFrameQueued = true;
      requestAnimationFrame(updateScrollProgress);
    }
  }

  function openSidebar() { el.sidebar.classList.add('open'); el.scrim.classList.add('show'); }
  function closeSidebar() { el.sidebar.classList.remove('open'); el.scrim.classList.remove('show'); }

  // --- events ---
  function bindEvents() {
    document.querySelectorAll('[data-view]').forEach(function (n) {
      n.addEventListener('click', function () { switchView(n.dataset.view); });
    });
    el.newTaskBtn.addEventListener('click', openCreate);
    el.logoutBtn.addEventListener('click', function () {
      api('/api/auth/logout', { method: 'POST' })
        .catch(function () {})
        .then(function () { window.location.href = 'index.html'; });
    });
    el.refreshPredictionsBtn.addEventListener('click', refreshPredictions);
    el.menuToggle.addEventListener('click', openSidebar);
    el.scrim.addEventListener('click', closeSidebar);
    el.taskForm.addEventListener('submit', handleSubmit);

    el.modal.querySelectorAll('[data-close]').forEach(function (b) {
      b.addEventListener('click', closeModal);
    });
    el.modal.addEventListener('click', function (e) {
      if (e.target === el.modal) closeModal();
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !el.modal.hidden) closeModal();
    });

    // Task list action delegation (overview + tasks lists).
    [el.todayList, el.upcomingList, el.taskList, el.riskList, el.predictionsList].forEach(function (list) {
      list.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-action]');
        if (!btn) return;
        var id = btn.dataset.id ? parseInt(btn.dataset.id, 10) : null;
        var action = btn.dataset.action;
        if (action === 'toggle' && id) toggleTask(id);
        else if (action === 'edit' && id) openEdit(id);
        else if (action === 'reschedule' && id) {
          openEdit(id);
          if (editingId === id) {
            el.taskStart.value = btn.dataset.start;
            el.modalTitle.textContent = 'Review suggested time';
            el.taskStart.focus();
          }
        }
        else if (action === 'delete' && id) deleteTask(id, btn);
        else if (action === 'feedback' && id) submitFeedback(id, btn.dataset.feedback);
        else if (action === 'retry') refresh();
      });
    });

    el.searchInput.addEventListener('input', function () {
      state.search = el.searchInput.value;
      renderTasks();
    });
    el.statusFilter.addEventListener('change', function () { state.status = el.statusFilter.value; renderTasks(); });
    el.priorityFilter.addEventListener('change', function () { state.priority = el.priorityFilter.value; renderTasks(); });
    el.sortSelect.addEventListener('change', function () { state.sort = el.sortSelect.value; renderTasks(); });
  }

  function bindRecovery() {
    var dialog = $('#recoveryDialog');
    var form = $('#recoveryForm');
    var pass = $('#recoveryPassword');
    var error = $('#recoveryError');
    var submit = form.querySelector('button');
    var code = $('#recoveryCode');
    var result = $('#recoveryResult');
    $('#recoveryBtn').onclick = function () {
      closeSidebar();
      dialog.showModal();
      pass.focus();
    };
    $('#savedCode').onclick = $('#closeRecovery').onclick = function () { dialog.close(); };
    function clearRecovery() {
      pass.value = '';
      code.textContent = '';
      result.hidden = error.hidden = true;
      form.hidden = false;
    }
    dialog.addEventListener('close', clearRecovery);
    window.addEventListener('pagehide', function () { dialog.close(); clearRecovery(); });
    form.onsubmit = function (event) {
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled = true;
      error.hidden = true;
      api('/api/auth/recovery-code', {
        method: 'POST', body: JSON.stringify({ password: pass.value })
      }).then(function (data) {
        if (!dialog.open) return;
        form.hidden = true;
        code.textContent = data.code;
        result.hidden = false;
        $('#savedCode').focus();
      }).catch(function (err) {
        error.textContent = err.message;
        error.hidden = false;
      }).finally(function () { submit.disabled = false; pass.value = ''; });
    };
  }

  // --- init ---
  bindRecovery();
  $('#retryWeather').addEventListener('click', loadWeatherAndRisk);
  bindEvents();
  checkAuth();
  checkHealth();
  refresh();
  window.addEventListener('scroll', queueScrollFrame, { passive: true });
  window.addEventListener('resize', queueScrollFrame, { passive: true });
  queueScrollFrame();
  // Re-check health periodically.
  setInterval(function () { if (!document.hidden) checkHealth(); }, 60000);
})();
