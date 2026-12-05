/*
 * Technical Support team chat (support upgrade, step 5). Dependency-free.
 *
 * Sends through fetch, then looks at the server's own page and appends the messages it does not have
 * yet (markup always comes from the server). `support_live.js` owns the WebSocket and hands the chat
 * events to SP.chat.onEvent / SP.chat.onTyping.
 */
(function () {
    'use strict';

    var root = document.getElementById('sp-chat');
    if (!root) { return; }

    var SP = window.SP = window.SP || {};
    var roomId = root.getAttribute('data-room-id');
    var box = root.querySelector('.sp-chat-messages');
    var form = document.getElementById('sp-chat-form');
    var body = document.getElementById('sp-chat-body');
    var pill = root.querySelector('[data-chat-new]');
    var errorLine = root.querySelector('[data-chat-error]');
    var typingLine = root.querySelector('[data-chat-typing]');
    var typingHide = null, typingSentAt = 0, busy = false;

    function lastId() {
        var nodes = box.querySelectorAll('[data-message-id]');
        return nodes.length ? Number(nodes[nodes.length - 1].getAttribute('data-message-id')) : 0;
    }

    function atBottom() { return box.scrollHeight - box.scrollTop - box.clientHeight < 80; }
    function toBottom() { box.scrollTop = box.scrollHeight; }

    function showError(text) {
        if (!errorLine) { return; }
        errorLine.textContent = text || '';
        errorLine.hidden = !text;
    }

    function fetchRoom() {
        return fetch(window.location.pathname, { credentials: 'same-origin', headers: { 'X-SP-Live': '1' } }).then(function (response) {
            return response.ok && !(response.redirected && /\/login/.test(response.url)) ? response.text() : null;
        }).then(function (html) {
            return html ? new DOMParser().parseFromString(html, 'text/html') : null;
        }).catch(function () { return null; });
    }

    // Append what is new, mark deleted messages, refresh the list of chats on the left
    function refresh() {
        return fetchRoom().then(function (doc) {
            if (!doc) { return 0; }
            var freshBox = doc.querySelector('.sp-chat-messages');
            if (!freshBox) { return 0; }
            var wasBottom = atBottom(), known = lastId(), added = 0;
            freshBox.querySelectorAll('[data-message-id]').forEach(function (node) {
                var id = Number(node.getAttribute('data-message-id'));
                var mine = box.querySelector('[data-message-id="' + id + '"]');
                if (mine) {
                    if (node.classList.contains('is-deleted') && !mine.classList.contains('is-deleted')) {
                        mine.replaceWith(document.importNode(node, true));
                    }
                } else if (id > known) {
                    var empty = box.querySelector('[data-chat-empty]');
                    if (empty) { empty.remove(); }
                    box.appendChild(document.importNode(node, true));
                    added += 1;
                }
            });
            var side = document.getElementById('sp-chat-side'), freshSide = doc.getElementById('sp-chat-side');
            if (side && freshSide && !side.contains(document.activeElement)) { side.innerHTML = freshSide.innerHTML; }
            if (added) {
                if (wasBottom) { toBottom(); } else if (pill) { pill.hidden = false; }
            }
            return added;
        });
    }

    function markRead() {
        if (document.hidden) { return; }
        fetch('/support/chat/rooms/' + roomId + '/read', {
            method: 'POST', credentials: 'same-origin', headers: { 'X-SP-Fetch': '1' }
        }).catch(function () { /* the next event or page load marks it */ });
    }

    /* ------------------------------------------------------------ sending and deleting */

    function newRequestId() {
        return (window.crypto && crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, '');
    }

    form.addEventListener('submit', function (event) {
        event.preventDefault();
        if (busy) { return; }
        var file = form.querySelector('input[type="file"]');
        if (!body.value.trim() && !(file && file.files.length)) { return; }
        busy = true;
        showError('');
        var data = new FormData(form);
        fetch(form.action, { method: 'POST', body: data, credentials: 'same-origin', headers: { 'X-SP-Fetch': '1' } })
            .then(function (response) { return response.json().catch(function () { return { ok: false, error: 'Could not send the message.' }; }); })
            .then(function (result) {
                if (!result.ok) { showError(result.error || 'Could not send the message.'); return; }
                body.value = '';
                if (file) { file.value = ''; }
                var label = form.querySelector('[data-file-label]');
                if (label) { label.textContent = ''; }
                form.querySelector('input[name="client_request_id"]').value = newRequestId();
                return refresh().then(toBottom);
            })
            .catch(function () { showError('You appear to be offline.'); })
            .then(function () { busy = false; body.focus(); });
    });

    // The box grows with the text (up to the CSS max height) and shrinks again after a send
    function grow() { body.style.height = 'auto'; body.style.height = Math.min(body.scrollHeight, 140) + 'px'; }
    body.addEventListener('input', grow);
    form.addEventListener('submit', function () { window.setTimeout(grow, 400); });
    grow();

    // Enter sends, Shift+Enter starts a new line
    body.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            if (form.requestSubmit) { form.requestSubmit(); } else { form.dispatchEvent(new Event('submit', { cancelable: true })); }
        }
    });

    box.addEventListener('submit', function (event) {
        var del = event.target.closest('[data-chat-delete]');
        if (!del) { return; }
        event.preventDefault();
        fetch(del.action, { method: 'POST', credentials: 'same-origin', headers: { 'X-SP-Fetch': '1' } })
            .then(function (response) { return response.json(); })
            .then(function (result) {
                if (result.ok) { return refresh(); }
                if (SP.toast) { SP.toast('That message could not be deleted.', 'error'); }
            })
            .catch(function () { if (SP.toast) { SP.toast('You appear to be offline.', 'error'); } });
    });

    // "is typing": at most once every three seconds while the member types
    body.addEventListener('input', function () {
        var now = Date.now();
        if (now - typingSentAt < 3000 || !SP.send) { return; }
        typingSentAt = now;
        SP.send({ type: 'typing', room_id: roomId });
    });

    if (pill) { pill.addEventListener('click', function () { toBottom(); pill.hidden = true; }); }
    box.addEventListener('scroll', function () { if (pill && atBottom()) { pill.hidden = true; } });
    document.addEventListener('visibilitychange', function () { if (!document.hidden) { refresh().then(markRead); } });

    /* ------------------------------------------------------------ live events (called by support_live.js) */

    SP.chat = {
        // True when this page showed the event itself, so the live script does not announce it again
        onEvent: function (event) {
            var data = event.data || {};
            var here = data.room_id === roomId;
            if (event.type === 'chat.read' || !here) {
                refresh();                       // the unread badges of the chats on the left
                return event.type === 'chat.read';
            }
            refresh().then(function () { if (event.type === 'chat.message' && !document.hidden) { markRead(); } });
            return event.type !== 'chat.message' || !document.hidden;
        },
        // A teammate came online or went offline: move the dots and the "last seen" lines without a reload
        onPresence: function (event) {
            var data = event.data || {};
            var id = data.user_id;
            if (!id) { return; }
            root.querySelectorAll('[data-presence-user="' + id + '"] .sp-presence').forEach(function (dot) {
                dot.classList.toggle('is-online', !!data.online);
            });
            root.querySelectorAll('[data-presence-label="' + id + '"]').forEach(function (line) { line.textContent = data.label || ''; });
            var count = root.querySelector('[data-online-count]');
            if (count) {
                var online = root.querySelectorAll('.sp-chat-side .sp-presence.is-online').length;
                count.textContent = String(online + 1);
            }
        },
        onTyping: function (event) {
            var data = event.data || {};
            if (data.room_id !== roomId || !typingLine) { return; }
            var contact = root.querySelector('[data-contact-id="' + data.user_id + '"]');
            typingLine.textContent = (contact ? contact.getAttribute('data-contact-name') : 'A teammate') + ' is typing…';
            typingLine.hidden = false;
            window.clearTimeout(typingHide);
            typingHide = window.setTimeout(function () { typingLine.hidden = true; }, 5000);
        }
    };

    toBottom();
})();
