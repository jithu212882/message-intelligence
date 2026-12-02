(function () {
  'use strict';

  var pageContainer = document.getElementById('page-container');
  var workspaceLayout = document.getElementById('workspace-layout');
  var form = document.getElementById('contact-form');
  var nameInput = document.getElementById('sender-name');
  var emailInput = document.getElementById('sender-email');
  var messageInput = document.getElementById('message-input');
  var sendBtn = document.getElementById('send-btn');
  var sendingText = document.getElementById('sending-text');
  var errorMessage = document.getElementById('error-message');
  var sentConfirmation = document.getElementById('sent-confirmation');

  var adminPanel = document.getElementById('admin-panel');
  var filterButtons = document.querySelectorAll('.btn-filter');
  var syncGmailBtn = document.getElementById('sync-gmail-btn');
  var refreshStatus = document.getElementById('refresh-status');
  var listError = document.getElementById('list-error');
  var emptyList = document.getElementById('empty-list');
  var tableWrap = document.getElementById('table-wrap');
  var messagesTbody = document.getElementById('messages-tbody');

  var detailSection = document.getElementById('detail-section');
  var detailFailedBanner = document.getElementById('detail-failed-banner');
  var detailFailedText = document.getElementById('detail-failed-text');
  var retryBtn = document.getElementById('retry-btn');
  var detailSender = document.getElementById('detail-sender');
  var detailTime = document.getElementById('detail-time');
  var detailStatus = document.getElementById('detail-status');
  var detailOriginal = document.getElementById('detail-original');
  var detailCategory = document.getElementById('detail-category');
  var detailPriority = document.getElementById('detail-priority');
  var detailSentiment = document.getElementById('detail-sentiment');
  var detailReviewBox = document.getElementById('detail-review-box');
  var detailReviewReason = document.getElementById('detail-review-reason');
  var detailMissingList = document.getElementById('detail-missing-list');
  var detailAction = document.getElementById('detail-action');
  var actionCompleteBtn = document.getElementById('action-complete-btn');
  var detailEntitiesList = document.getElementById('detail-entities-list');
  var replyOptionsBar = document.getElementById('reply-options-bar');
  var detailReply = document.getElementById('detail-reply');
  var copyReplyBtn = document.getElementById('copy-reply-btn');
  var markRepliedBtn = document.getElementById('mark-replied-btn');
  var detailSaveStatus = document.getElementById('detail-save-status');
  var detailError = document.getElementById('detail-error');

  var isDemoMode = false;
  var currentFilter = 'all';
  var selectedMessageId = null;
  var selectedActionCompleted = false;
  var refreshTimer = null;
  var copyTimer = null;

  var FILTER_LABELS = {
    all: 'All',
    new: 'New',
    review_required: 'Review required',
    replied: 'Replied'
  };

  function setHidden(el, isHidden) {
    if (el) {
      el.hidden = Boolean(isHidden);
    }
  }

  function showError(text) {
    if (errorMessage) {
      errorMessage.textContent = text;
    }
    setHidden(errorMessage, false);
  }

  function clearError() {
    if (errorMessage) {
      errorMessage.textContent = '';
    }
    setHidden(errorMessage, true);
  }

  function setSending(isSending) {
    if (sendBtn) {
      sendBtn.disabled = isSending;
      sendBtn.textContent = isSending ? 'Analyzing…' : 'Send message';
    }
    setHidden(sendingText, !isSending);
  }

  function formatTimestamp(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString([], {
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

  function updateFilterCounts(counts) {
    if (!counts) return;
    for (var i = 0; i < filterButtons.length; i++) {
      var key = filterButtons[i].getAttribute('data-filter');
      var base = FILTER_LABELS[key] || key;
      var num = typeof counts[key] === 'number' ? counts[key] : 0;
      filterButtons[i].textContent = base + ' (' + num + ')';
    }
  }

  function loadMessages() {
    if (!isDemoMode) return Promise.resolve();
    setHidden(listError, true);

    return fetch('/admin/messages?filter=' + encodeURIComponent(currentFilter))
      .then(function (res) {
        if (!res.ok) {
          throw new Error('Unable to load messages.');
        }
        return res.json();
      })
      .then(function (data) {
        updateFilterCounts(data.counts);
        renderList(data.messages || []);
        if (refreshStatus) {
          refreshStatus.textContent = 'Updated ' + new Date().toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit'
          });
        }
      })
      .catch(function (err) {
        if (listError) {
          listError.textContent = err.message || 'Unable to load messages.';
        }
        setHidden(listError, false);
      });
  }

  function renderList(messages) {
    if (!messagesTbody) return;
    messagesTbody.innerHTML = '';
    if (!messages.length) {
      setHidden(tableWrap, true);
      setHidden(emptyList, false);
      return;
    }

    setHidden(emptyList, true);
    setHidden(tableWrap, false);

    for (var i = 0; i < messages.length; i++) {
      (function (msg) {
        var tr = document.createElement('tr');
        tr.className = 'inbox-row';
        if (selectedMessageId === msg.id) {
          tr.classList.add('is-selected');
        }
        tr.tabIndex = 0;

        var tdTime = document.createElement('td');
        tdTime.textContent = formatTimestamp(msg.createdAt);

        var tdSender = document.createElement('td');
        tdSender.textContent = msg.name + ' (' + msg.email + ')';

        var tdCategory = document.createElement('td');
        var catTag = document.createElement('span');
        catTag.className = 'tag';
        catTag.textContent = msg.category || (msg.status === 'Analysis failed' ? 'Unavailable' : 'Pending');
        tdCategory.appendChild(catTag);

        var tdPriority = document.createElement('td');
        var priTag = document.createElement('span');
        if (msg.status === 'Analysis failed') {
          priTag.className = 'tag';
          priTag.textContent = '—';
        } else {
          applyPriorityClass(priTag, msg.priority || 'Medium');
          priTag.textContent = msg.priority || 'Medium';
        }
        tdPriority.appendChild(priTag);

        var tdStatus = document.createElement('td');
        var statusWrap = document.createElement('div');
        statusWrap.className = 'status-badges';
        var statusTag = document.createElement('span');
        if (msg.status === 'Analysis failed') {
          statusTag.className = 'tag tag-priority-high';
          statusTag.textContent = 'Analysis failed';
        } else if (msg.status === 'New') {
          statusTag.className = 'tag tag-status-new';
          statusTag.textContent = 'New';
        } else {
          statusTag.className = 'tag';
          statusTag.textContent = msg.status;
        }
        statusWrap.appendChild(statusTag);

        if (msg.status === 'New' && msg.reviewRequired) {
          var revTag = document.createElement('span');
          revTag.className = 'tag';
          revTag.textContent = 'Review required';
          statusWrap.appendChild(revTag);
        }
        tdStatus.appendChild(statusWrap);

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
    setHidden(detailError, true);
    if (detailSaveStatus) {
      detailSaveStatus.textContent = '';
    }

    fetch('/admin/messages/' + encodeURIComponent(id))
      .then(function (res) {
        if (!res.ok) {
          throw new Error('Unable to load message details.');
        }
        return res.json();
      })
      .then(function (data) {
        if (!data || !data.message) return;
        renderDetail(data.message);
        setHidden(detailSection, false);
        loadMessages();
      })
      .catch(function (err) {
        if (listError) {
          listError.textContent = err.message || 'Unable to load message details.';
        }
        setHidden(listError, false);
      });
  }

  function addEntityRow(label, valueText) {
    var dt = document.createElement('dt');
    dt.textContent = label;
    var dd = document.createElement('dd');
    dd.textContent = valueText;
    detailEntitiesList.appendChild(dt);
    detailEntitiesList.appendChild(dd);
  }

  function renderReplyOptions(msg) {
    if (!replyOptionsBar) return;
    replyOptionsBar.innerHTML = '';

    var options = Array.isArray(msg.suggestedReplies) ? msg.suggestedReplies.slice(0, 4) : [];
    if (options.length === 0 && msg.suggestedReply) {
      options = [msg.suggestedReply];
    }

    function setActiveOption(activeBtn) {
      var btns = replyOptionsBar.querySelectorAll('button');
      for (var b = 0; b < btns.length; b++) {
        btns[b].classList.remove('is-active');
      }
      if (activeBtn) {
        activeBtn.classList.add('is-active');
      }
    }

    for (var i = 0; i < options.length; i++) {
      (function (idx, text) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-filter' + (idx === 0 && (!msg.suggestedReply || msg.suggestedReply === text) ? ' is-active' : '');
        btn.textContent = 'Option ' + (idx + 1);
        btn.title = text;
        btn.addEventListener('click', function () {
          setActiveOption(btn);
          if (detailReply) {
            detailReply.value = text;
            detailReply.focus();
          }
        });
        replyOptionsBar.appendChild(btn);
      })(i, options[i]);
    }

    var manualBtn = document.createElement('button');
    manualBtn.type = 'button';
    manualBtn.className = 'btn btn-filter' + (options.length === 0 ? ' is-active' : '');
    manualBtn.textContent = 'Write manually';
    manualBtn.addEventListener('click', function () {
      setActiveOption(manualBtn);
      if (detailReply) {
        detailReply.value = '';
        detailReply.focus();
      }
    });
    replyOptionsBar.appendChild(manualBtn);
  }

  function renderDetail(msg) {
    selectedActionCompleted = Boolean(msg.actionCompleted);
    detailSender.textContent = msg.name + ' <' + msg.email + '>';
    detailTime.textContent = formatTimestamp(msg.createdAt);
    detailStatus.textContent = msg.status;
    detailOriginal.textContent = msg.message;

    if (msg.status === 'Analysis failed') {
      setHidden(detailFailedBanner, false);
      if (detailFailedText) {
        detailFailedText.textContent = msg.errorMessage || 'Automatic analysis failed.';
      }
    } else {
      setHidden(detailFailedBanner, true);
      if (detailFailedText) {
        detailFailedText.textContent = '';
      }
    }

    if (detailCategory) {
      detailCategory.textContent = msg.category || (msg.status === 'Analysis failed' ? 'Unavailable' : 'Pending');
    }
    if (detailPriority) {
      if (msg.status === 'Analysis failed') {
        detailPriority.className = 'tag';
        detailPriority.textContent = '—';
      } else {
        detailPriority.textContent = msg.priority || 'Medium';
        applyPriorityClass(detailPriority, msg.priority || 'Medium');
      }
    }
    if (detailSentiment) {
      detailSentiment.textContent = msg.sentiment || 'Neutral';
    }

    if (msg.reviewRequired && msg.status !== 'Analysis failed') {
      setHidden(detailReviewBox, false);
      if (detailReviewReason) {
        detailReviewReason.textContent = msg.reviewReason || 'Human review is required before responding.';
      }
      if (detailMissingList) {
        detailMissingList.innerHTML = '';
        if (msg.missingInformation && msg.missingInformation.length > 0) {
          for (var m = 0; m < msg.missingInformation.length; m++) {
            var li = document.createElement('li');
            li.textContent = msg.missingInformation[m];
            detailMissingList.appendChild(li);
          }
          setHidden(detailMissingList, false);
        } else {
          setHidden(detailMissingList, true);
        }
      }
    } else {
      setHidden(detailReviewBox, true);
    }

    detailAction.textContent = msg.recommendedAction || (
      msg.status === 'Analysis failed'
        ? 'Retry analysis or review the message manually.'
        : 'No recommended action available.'
    );

    actionCompleteBtn.textContent = selectedActionCompleted ? 'Action completed' : 'Mark action complete';
    actionCompleteBtn.className = selectedActionCompleted
      ? 'btn btn-primary btn-compact'
      : 'btn btn-secondary btn-compact';

    // Extracted details
    detailEntitiesList.innerHTML = '';
    var entities = msg.extractedEntities || {};
    var names = entities.names || [];
    var dates = entities.dates || [];
    var actions = entities.requestedActions || [];

    addEntityRow('Mentioned names', names.length ? names.join(', ') : 'None');

    if (dates.length) {
      var dateStrings = [];
      for (var d = 0; d < dates.length; d++) {
        var item = dates[d];
        dateStrings.push(item.resolved_date ? item.raw_text + ' (' + item.resolved_date + ')' : item.raw_text);
      }
      addEntityRow('Dates & deadlines', dateStrings.join(', '));
    } else {
      addEntityRow('Dates & deadlines', 'None');
    }

    addEntityRow('Requested actions', actions.length ? actions.join('; ') : 'None');

    if (msg.details && msg.details.length > 0) {
      for (var i = 0; i < msg.details.length; i++) {
        addEntityRow(msg.details[i].label, msg.details[i].value);
      }
    }

    renderReplyOptions(msg);

    detailReply.value = msg.suggestedReply || '';
    if (msg.status === 'Replied') {
      markRepliedBtn.disabled = true;
      markRepliedBtn.textContent = 'Replied';
      detailSaveStatus.textContent = msg.repliedAt ? 'Replied ' + formatTimestamp(msg.repliedAt) : 'Replied';
    } else {
      markRepliedBtn.disabled = false;
      markRepliedBtn.textContent = 'Approve & send reply';
      detailSaveStatus.textContent = '';
    }
  }

  if (form) {
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      clearError();
      setHidden(sentConfirmation, true);

      var name = nameInput ? nameInput.value.trim() : '';
      var email = emailInput ? emailInput.value.trim() : '';
      var message = messageInput ? messageInput.value.trim() : '';

      if (!name) {
        showError('Enter your name before sending.');
        if (nameInput) nameInput.focus();
        return;
      }

      if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        showError('Enter a valid email address before sending.');
        if (emailInput) emailInput.focus();
        return;
      }

      if (!message) {
        showError('Enter a message before sending.');
        if (messageInput) messageInput.focus();
        return;
      }

      setSending(true);

      fetch('/messages', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name, email: email, message: message })
      })
        .then(function (res) {
          if (!res.ok) {
            return res.json().then(function (data) {
              throw new Error((data && data.error) || 'Unable to send message.');
            });
          }
          return res.json();
        })
        .then(function (created) {
          setSending(false);
          if (nameInput) nameInput.value = '';
          if (emailInput) emailInput.value = '';
          if (messageInput) messageInput.value = '';
          setHidden(sentConfirmation, false);
          if (isDemoMode) {
            loadMessages().then(function () {
              if (created && created.id) {
                openDetail(created.id);
              }
            });
          }
        })
        .catch(function (err) {
          setSending(false);
          showError(err.message || 'Unable to send your message. Please try again.');
        });
    });
  }

  if (syncGmailBtn) {
    syncGmailBtn.addEventListener('click', function () {
      setHidden(listError, true);
      syncGmailBtn.disabled = true;
      syncGmailBtn.textContent = 'Syncing…';
      fetch('/api/gmail/sync', { method: 'POST' })
        .then(function (res) {
          return res.json().then(function (data) {
            if (!res.ok) {
              throw new Error((data && data.error) || 'Gmail sync failed.');
            }
            return data;
          });
        })
        .then(function (data) {
          syncGmailBtn.disabled = false;
          syncGmailBtn.textContent = 'Sync Gmail';
          if (refreshStatus) {
            refreshStatus.textContent = 'Synced ' + (data.synced || 0) + ' email(s)';
          }
          loadMessages();
        })
        .catch(function (err) {
          syncGmailBtn.disabled = false;
          syncGmailBtn.textContent = 'Sync Gmail';
          if (listError) {
            listError.textContent = err.message || 'Gmail sync failed.';
          }
          setHidden(listError, false);
        });
    });
  }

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

  retryBtn.addEventListener('click', function () {
    if (!selectedMessageId) return;
    retryBtn.disabled = true;
    retryBtn.textContent = 'Retrying…';
    fetch('/admin/messages/' + encodeURIComponent(selectedMessageId) + '/retry', {
      method: 'POST'
    })
      .then(function (res) {
        if (!res.ok) throw new Error('Retry failed.');
        return res.json();
      })
      .then(function (data) {
        retryBtn.disabled = false;
        retryBtn.textContent = 'Retry analysis';
        if (data && data.message) {
          renderDetail(data.message);
          loadMessages();
        }
      })
      .catch(function () {
        retryBtn.disabled = false;
        retryBtn.textContent = 'Retry analysis';
      });
  });

  actionCompleteBtn.addEventListener('click', function () {
    if (!selectedMessageId) return;
    fetch('/admin/messages/' + encodeURIComponent(selectedMessageId), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ actionCompleted: !selectedActionCompleted })
    })
      .then(function (res) {
        if (!res.ok) throw new Error('Unable to update action status.');
        return res.json();
      })
      .then(function (data) {
        if (data && data.message) {
          renderDetail(data.message);
        }
      })
      .catch(function (err) {
        detailError.textContent = err.message || 'Unable to update action status.';
        detailError.hidden = false;
      });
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
          loadMessages();
        }
      })
      .catch(function (err) {
        markRepliedBtn.disabled = false;
        detailError.textContent = err.message || 'Unable to update message.';
        detailError.hidden = false;
      });
  });

  function enableSplitScreen() {
    isDemoMode = true;
    if (pageContainer) pageContainer.classList.add('container-wide');
    if (workspaceLayout) workspaceLayout.className = 'split-layout';
    setHidden(adminPanel, false);
    loadMessages();
    if (refreshTimer) window.clearInterval(refreshTimer);
    refreshTimer = window.setInterval(loadMessages, 4000);
  }

  fetch('/config')
    .then(function (res) {
      return res.json();
    })
    .then(function (cfg) {
      if (cfg && cfg.demoMode) {
        enableSplitScreen();
      }
    })
    .catch(function () {
      // Default to sender-only mode if config cannot be loaded
    });
})();