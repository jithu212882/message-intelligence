(function () {
  'use strict';

  var loginSection = document.getElementById('login-section');
  var loginForm = document.getElementById('login-form');
  var passwordInput = document.getElementById('admin-password');
  var loginError = document.getElementById('login-error');
  var logoutBtn = document.getElementById('logout-btn');

  var dashboardSection = document.getElementById('dashboard-section');
  var listView = document.getElementById('list-view');
  var detailView = document.getElementById('detail-view');
  var filterButtons = document.querySelectorAll('.btn-filter');
  var refreshStatus = document.getElementById('refresh-status');
  var listError = document.getElementById('list-error');
  var emptyList = document.getElementById('empty-list');
  var tableWrap = document.getElementById('table-wrap');
  var messagesTbody = document.getElementById('messages-tbody');

  var backBtn = document.getElementById('back-btn');
  var detailSender = document.getElementById('detail-sender');
  var detailTime = document.getElementById('detail-time');
  var detailStatus = document.getElementById('detail-status');
  var detailOriginal = document.getElementById('detail-original');
  var detailCategory = document.getElementById('detail-category');
  var detailPriority = document.getElementById('detail-priority');
  var detailSentiment = document.getElementById('detail-sentiment');
  var detailReviewHeading = document.getElementById('detail-review-heading');
  var detailReviewReason = document.getElementById('detail-review-reason');
  var detailAction = document.getElementById('detail-action');
  var detailEntitiesBox = document.getElementById('detail-entities-box');
  var detailEntitiesList = document.getElementById('detail-entities-list');
  var detailReply = document.getElementById('detail-reply');
  var copyReplyBtn = document.getElementById('copy-reply-btn');
  var markRepliedBtn = document.getElementById('mark-replied-btn');
  var detailSaveStatus = document.getElementById('detail-save-status');
  var detailError = document.getElementById('detail-error');

  var currentFilter = 'all';
  var selectedMessageId = null;
  var refreshTimer = null;
  var copyTimer = null;

  function formatTimestamp(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString([], {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit'
    });
  }

  function applyPriorityClass(el, priority) {
    el.className = 'tag';
    if (priority === 'High') {
      el.classList.add('tag-priority-high');
    } else if (priority === 'Medium') {
      el.classList.add('tag-priority-medium');
    } else {
      el.classList.add('tag-priority-low');
    }
  }

  function showLogin() {
    stopAutoRefresh();
    loginSection.hidden = false;
    dashboardSection.hidden = true;
    logoutBtn.hidden = true;
  }

  function showDashboard() {
    loginSection.hidden = true;
    dashboardSection.hidden = false;
    logoutBtn.hidden = false;
    startAutoRefresh();
    loadMessages();
  }

  function startAutoRefresh() {
    stopAutoRefresh();
    refreshTimer = window.setInterval(function () {
      if (detailView.hidden) {
        loadMessages();
      }
    }, 4000);
  }

  function stopAutoRefresh() {
    if (refreshTimer) {
      window.clearInterval(refreshTimer);
      refreshTimer = null;
    }
  }

  function loadMessages() {
    listError.hidden = true;
    fetch('/admin/messages?filter=' + encodeURIComponent(currentFilter))
      .then(function (res) {
        if (res.status === 401) {
          showLogin();
          return null;
        }
        if (!res.ok) {
          throw new Error('Unable to load messages.');
        }
        return res.json();
      })
      .then(function (data) {
        if (!data) return;
        renderList(data.messages || []);
        refreshStatus.textContent = 'Updated ' + new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      })
      .catch(function (err) {
        listError.textContent = err.message || 'Unable to load messages.';
        listError.hidden = false;
      });
  }

  function renderList(messages) {
    messagesTbody.innerHTML = '';
    if (!messages.length) {
      tableWrap.hidden = true;
      emptyList.hidden = false;
      return;
    }

    emptyList.hidden = true;
    tableWrap.hidden = false;

    for (var i = 0; i < messages.length; i++) {
      (function (msg) {
        var tr = document.createElement('tr');
        tr.className = 'inbox-row';
        tr.tabIndex = 0;

        var tdTime = document.createElement('td');
        tdTime.textContent = formatTimestamp(msg.createdAt);

        var tdSender = document.createElement('td');
        tdSender.textContent = msg.name + ' (' + msg.email + ')';

        var tdCategory = document.createElement('td');
        var catTag = document.createElement('span');
        catTag.className = 'tag';
        catTag.textContent = msg.category || 'Pending';
        tdCategory.appendChild(catTag);

        var tdPriority = document.createElement('td');
        var priTag = document.createElement('span');
        applyPriorityClass(priTag, msg.priority || 'Medium');
        priTag.textContent = msg.priority || 'Medium';
        tdPriority.appendChild(priTag);

        var tdStatus = document.createElement('td');
        var statusTag = document.createElement('span');
        if (msg.status === 'Analysis failed') {
          statusTag.className = 'tag tag-priority-high';
          statusTag.textContent = 'Analysis failed';
        } else {
          statusTag.className = 'tag';
          statusTag.textContent = msg.reviewRequired && msg.status !== 'Replied'
            ? 'Review required'
            : msg.status;
        }
        tdStatus.appendChild(statusTag);

        tr.appendChild(tdTime);
        tr.appendChild(tdSender);
        tr.appendChild(tdCategory);
        tr.appendChild(tdPriority);
        tr.appendChild(tdStatus);

        tr.addEventListener('click', function () {
          openDetail(msg.id);
        });
        tr.addEventListener('keydown', function (e) {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            openDetail(msg.id);
          }
        });

        messagesTbody.appendChild(tr);
      })(messages[i]);
    }
  }

  function openDetail(id) {
    selectedMessageId = id;
    detailError.hidden = true;
    detailSaveStatus.textContent = '';

    fetch('/admin/messages/' + encodeURIComponent(id))
      .then(function (res) {
        if (res.status === 401) {
          showLogin();
          return null;
        }
        if (!res.ok) {
          throw new Error('Unable to load message details.');
        }
        return res.json();
      })
      .then(function (data) {
        if (!data || !data.message) return;
        renderDetail(data.message);
        listView.hidden = true;
        detailView.hidden = false;
      })
      .catch(function (err) {
        listError.textContent = err.message || 'Unable to load message details.';
        listError.hidden = false;
      });
  }

  function renderDetail(msg) {
    detailSender.textContent = msg.name + ' <' + msg.email + '>';
    detailTime.textContent = formatTimestamp(msg.createdAt);
    detailStatus.textContent = msg.status;
    detailOriginal.textContent = msg.message;

    detailCategory.textContent = msg.category || 'Pending';
    detailPriority.textContent = msg.priority || 'Medium';
    applyPriorityClass(detailPriority, msg.priority || 'Medium');
    detailSentiment.textContent = msg.sentiment || 'Neutral';

    if (msg.reviewRequired) {
      detailReviewHeading.hidden = false;
      detailReviewReason.textContent = msg.reviewReason || 'Human review is required before responding.';
      detailReviewReason.hidden = false;
    } else {
      detailReviewHeading.hidden = true;
      detailReviewReason.hidden = true;
    }

    detailAction.textContent = msg.recommendedAction || 'Analysis is still in progress.';

    detailEntitiesList.innerHTML = '';
    if (msg.details && msg.details.length > 0) {
      for (var i = 0; i < msg.details.length; i++) {
        var dt = document.createElement('dt');
        dt.textContent = msg.details[i].label;
        var dd = document.createElement('dd');
        dd.textContent = msg.details[i].value;
        detailEntitiesList.appendChild(dt);
        detailEntitiesList.appendChild(dd);
      }
      detailEntitiesBox.hidden = false;
    } else {
      detailEntitiesBox.hidden = true;
    }

    detailReply.value = msg.suggestedReply || '';
    markRepliedBtn.disabled = msg.status === 'Replied';
    markRepliedBtn.textContent = msg.status === 'Replied' ? 'Replied' : 'Mark as replied';
  }

  loginForm.addEventListener('submit', function (e) {
    e.preventDefault();
    loginError.hidden = true;
    var password = passwordInput.value;

    fetch('/admin/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: password })
    })
      .then(function (res) {
        if (!res.ok) {
          throw new Error('Incorrect password.');
        }
        return res.json();
      })
      .then(function () {
        passwordInput.value = '';
        showDashboard();
      })
      .catch(function (err) {
        loginError.textContent = err.message || 'Sign in failed.';
        loginError.hidden = false;
      });
  });

  logoutBtn.addEventListener('click', function () {
    fetch('/admin/logout', { method: 'POST' }).then(function () {
      detailView.hidden = true;
      listView.hidden = false;
      showLogin();
    });
  });

  for (var i = 0; i < filterButtons.length; i++) {
    filterButtons[i].addEventListener('click', function () {
      for (var j = 0; j < filterButtons.length; j++) {
        filterButtons[j].classList.remove('is-active');
      }
      this.classList.add('is-active');
      currentFilter = this.getAttribute('data-filter');
      loadMessages();
    });
  }

  backBtn.addEventListener('click', function () {
    selectedMessageId = null;
    detailView.hidden = true;
    listView.hidden = false;
    loadMessages();
  });

  copyReplyBtn.addEventListener('click', function () {
    var text = detailReply.value;
    if (!text) return;

    function markCopied() {
      copyReplyBtn.textContent = 'Copied';
      if (copyTimer) window.clearTimeout(copyTimer);
      copyTimer = window.setTimeout(function () {
        copyReplyBtn.textContent = 'Copy reply';
        copyTimer = null;
      }, 2000);
    }

    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(text).then(markCopied).catch(function () {
        detailReply.select();
        document.execCommand('copy');
        markCopied();
      });
    } else {
      detailReply.select();
      document.execCommand('copy');
      markCopied();
    }
  });

  markRepliedBtn.addEventListener('click', function () {
    if (!selectedMessageId) return;
    detailError.hidden = true;
    markRepliedBtn.disabled = true;

    fetch('/admin/messages/' + encodeURIComponent(selectedMessageId), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        status: 'Replied',
        editedReply: detailReply.value
      })
    })
      .then(function (res) {
        if (!res.ok) {
          throw new Error('Unable to update message.');
        }
        return res.json();
      })
      .then(function (data) {
        if (data && data.message) {
          renderDetail(data.message);
          detailSaveStatus.textContent = 'Saved';
        }
      })
      .catch(function (err) {
        markRepliedBtn.disabled = false;
        detailError.textContent = err.message || 'Unable to update message.';
        detailError.hidden = false;
      });
  });

  fetch('/admin/messages?filter=all').then(function (res) {
    if (res.status === 401) {
      showLogin();
    } else if (res.ok) {
      showDashboard();
    } else {
      showLogin();
    }
  });
})();
